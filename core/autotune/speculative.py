"""根据本机引擎选项和 GGUF 头部证据筛选投机解码方法。"""

import os
import re
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from threading import Event

from core.autotune.records import _output, files
from core.model_library import ModelInfo, iter_gguf_fields


_FILELESS = ("none", "ngram-simple", "ngram-map-k", "ngram-map-k4v", "ngram-mod", "ngram-cache")
_EXTERNAL = ("draft-simple", "draft-eagle3", "draft-dflash", "draft-dflash2", "draft-dspark", "draft-lilicorr")
_SPECIAL = {"eagle3", "eagle-3", "dflash", "dflash2", "dspark", "lilicorr"}
_TOKENIZER = ("tokenizer.ggml.model", "tokenizer.ggml.pre", "tokenizer.ggml.tokens")
_SHARD = re.compile(r".+-(\d{5})-of-\d{5}\.gguf$", re.I)


def _methods(help_text):
    available = re.search(
        r"^[ \t]*(?:-\w+[ \t]*,[ \t]*)?--spec-type(?=[\s=])([^\n]*)"
        r"((?:\n[ \t]+(?![ \t-])[^\n]+)*)",
        help_text, re.M,
    )
    if not available:
        return set()
    names = set(re.findall(r"[a-z0-9]+(?:-[a-z0-9]+)*", " ".join(available.groups()).lower()))
    return names.intersection((*_FILELESS, *_EXTERNAL, "draft-mtp"))


def _model_fields(path, cancel, *, dflash_only=False):
    def include(key):
        return key in ("general.architecture", "general.name", *_TOKENIZER) or (
            key.startswith("general.base_model.") and key.endswith(".name")
        ) or key.endswith((
            ".embedding_length", ".target_embedding_length", ".nextn_predict_layers",
            ".mtp.block_count", ".mtp.layer_count", ".selector_rank", ".selector_top_k",
        ))

    fields = {}
    with closing(iter_gguf_fields(path, include)) as entries:
        for key, value in entries:
            if cancel.is_set():
                return {}
            if dflash_only and key == "general.architecture" and value not in ("dflash", "dflash2"):
                return {}
            fields[key] = value
    return fields


def _parts(name):
    return tuple(re.findall(r"[^\W_]+", name.casefold())) if isinstance(name, str) else ()


def _same_vocab(target, draft):
    count = target.get(_TOKENIZER[2])
    return isinstance(count, int) and count > 0 and count == draft.get(_TOKENIZER[2]) and all(
        target.get(key) and target[key] == draft.get(key) for key in _TOKENIZER[:2]
    )


def _declared_target(target, draft):
    target_name = _parts(target.get("general.name"))
    draft_name = _parts(draft.get("general.name"))
    for key, value in draft.items():
        if key.startswith("general.base_model.") and key.endswith(".name"):
            base_name = _parts(value)
            # 发行名称按完整词匹配，避免把相邻代际或参数规模当成同一模型。
            if len(base_name) >= 3 and target_name[:len(base_name)] == base_name:
                if not draft_name or draft_name[:len(base_name)] == base_name:
                    return True
    return False


def _compatible(target, draft, *, explicit):
    architecture = draft.get("general.architecture")
    if not architecture or not _same_vocab(target, draft):
        return ""
    if architecture not in _SPECIAL:
        # 常规小草稿可能没有声明父模型。只使用用户已选、分词器信息相符的模型。
        return "draft-simple" if explicit else ""
    if not _declared_target(target, draft):
        return ""
    if architecture in ("dflash", "dflash2"):
        target_width = target.get(f"{target.get('general.architecture')}.embedding_length")
        draft_width = draft.get(f"{architecture}.target_embedding_length") or draft.get(f"{architecture}.embedding_length")
        if not isinstance(target_width, int) or target_width <= 0 or target_width != draft_width:
            return ""
        has_selector = all(
            type(draft.get(f"{architecture}.{key}")) is int and draft[f"{architecture}.{key}"] > 0
            for key in ("selector_rank", "selector_top_k")
        )
        return "draft-dflash2" if architecture == "dflash2" or has_selector else "draft-dflash"
    if explicit:
        return f"draft-{'eagle3' if architecture == 'eagle-3' else architecture}"
    return ""


def _local_draft(path, target):
    try:
        path = Path(path).resolve(strict=True)
        if path == target or path.suffix.lower() != ".gguf" or not path.is_file():
            return None
        shard = _SHARD.fullmatch(path.name)
        if shard and shard[1] != "00001":
            return None
        return path
    except (OSError, ValueError, RuntimeError):
        return None


def _find_files(target, directories, cancel):
    try:
        yield from target.parent.iterdir()
    except OSError:
        pass
    for directory in directories:
        for root, children, names in os.walk(directory):
            if cancel.is_set():
                return
            children.sort()
            yield from (Path(root) / name for name in sorted(names) if name.lower().endswith(".gguf"))


def discovery(params: dict, settings: dict, model: ModelInfo, cancel: Event,
              note: Callable[[str], None]) -> dict[str, str]:
    """只返回引擎声明支持且有配套证据的方法，空路径表示无需外部权重。"""
    if cancel.is_set() or not params.get("server_path"):
        return {}
    supported = _methods(_output([params["server_path"], "--help"]))
    methods = {key: "" for key in _FILELESS if key in supported}
    if cancel.is_set():
        return {}
    if not supported.intersection((*_EXTERNAL, "draft-mtp")):
        if not supported:
            note("引擎帮助未列出支持的投机解码方法。")
        return methods
    target = Path(model.path).resolve()
    target_fields = _model_fields(target, cancel)
    if cancel.is_set():
        return {}
    if "draft-mtp" in supported and target_fields:
        arch = target_fields.get("general.architecture", "")
        keys = (f"{arch}.nextn_predict_layers", f"{arch}.mtp.block_count", f"{arch}.mtp.layer_count")
        if any(type(target_fields.get(key)) is int and target_fields[key] > 0 for key in keys):
            methods["draft-mtp"] = ""

    explicit = params.get("spec_draft_model")
    auto = supported.intersection(("draft-dflash", "draft-dflash2"))
    if not target_fields or not ((explicit and supported.intersection(_EXTERNAL)) or auto):
        return methods
    directories = settings.get("model_dirs") or ()
    if isinstance(directories, (str, os.PathLike)):
        directories = (directories,)
    paths = (explicit,) if explicit else _find_files(target, directories, cancel)
    found = {}
    seen = set()
    for candidate in paths:
        if cancel.is_set():
            return {}
        path = _local_draft(candidate, target)
        if path is None or path in seen:
            continue
        seen.add(path)
        header = _model_fields(path, cancel, dflash_only=not explicit)
        method = _compatible(target_fields, header, explicit=bool(explicit))
        if method in supported:
            try:
                files({"spec_draft_model": path})
            except (OSError, ValueError):
                continue
            found.setdefault(method, []).append(path)
    if cancel.is_set():
        return {}
    if explicit and not found:
        note("已选草稿缺少可核实的配套证据或引擎不支持其方法，请核对草稿文件。")
    for method, matches in found.items():
        if len(matches) == 1:
            methods[method] = str(matches[0])
        else:
            names = "、".join(path.name for path in matches)
            note(f"{method} 有 {len(matches)} 个配套草稿，请在启动面板选择文件：{names}")
    return methods
