"""核对本机能力探测、兼容证据和草稿选择边界。"""

import struct
from threading import Event

import pytest

from core.autotune import speculative
from core.model_library import ModelInfo


_HELP = """  --model-draft FNAME                 use a draft model
  --spec-type none,draft-simple,draft-mtp,draft-dflash,draft-dflash2,ngram-simple
                                       types of speculative decoding (default: none)
  --other                              unrelated draft-dspark example
"""


def _string(value):
    data = value.encode()
    return struct.pack("<Q", len(data)) + data


def _gguf(path, fields):
    chunks = [struct.pack("<4sIQQ", b"GGUF", 3, 0, len(fields))]
    for key, value in fields.items():
        chunks.append(_string(key))
        if isinstance(value, str):
            chunks.extend((struct.pack("<I", 8), _string(value)))
        elif isinstance(value, list):
            chunks.append(struct.pack("<IIQ", 9, 8, len(value)))
            chunks.extend(_string(token) for token in value)
        else:
            chunks.append(struct.pack("<II", 4, value))
    path.write_bytes(b"".join(chunks))
    return path


def _model(path, arch="muse-glimmer", name="Muse-Glimmer-1.5-30B-Coder393-EfficientThink", **extra):
    return _gguf(path, {
        "general.architecture": arch, "general.name": name, f"{arch}.embedding_length": 6656,
        "tokenizer.ggml.model": "gpt2", "tokenizer.ggml.pre": "llama4",
        "tokenizer.ggml.tokens": ["一", "二"], **extra,
    })


def _draft(path, **extra):
    return _model(path, "dflash", "Muse-Glimmer-1.5-30B-DFlash2-Assistant", **{
        "general.base_model.0.name": "Muse Glimmer 1.5 30B",
        "dflash.selector_rank": 256, "dflash.selector_top_k": 16, **extra,
    })


@pytest.fixture
def discover(tmp_path, monkeypatch):
    def output(args):
        assert args == ["llama-server.exe", "--help"]
        return _HELP

    monkeypatch.setattr(speculative, "_output", output)
    target = _model(tmp_path / "target.gguf")
    notes = []

    def run(*, draft=None, dirs=(), cancel=None):
        params = {"server_path": "llama-server.exe"}
        if draft is not None:
            params["spec_draft_model"] = str(draft)
        model = ModelInfo(str(target), target.stem, target.stat().st_size)
        return speculative.discovery(params, {"model_dirs": dirs}, model, cancel or Event(), notes.append)

    return run, target, notes


def test_以配套声明和结构证据识别重命名的草稿(discover):
    run, target, notes = discover
    draft = _draft(target.with_name("anything.gguf"))
    assert run() == {"none": "", "ngram-simple": "", "draft-dflash2": str(draft)}
    assert not notes


@pytest.mark.parametrize("field,value", [
    ("general.base_model.0.name", "Muse Glimmer 1.6 30B"),
    ("dflash.embedding_length", 4096),
    ("tokenizer.ggml.pre", "qwen2"),
    ("tokenizer.ggml.tokens", ["一"]),
])
def test_名称相似也须核实配套元数据(discover, field, value):
    run, target, _ = discover
    _draft(target.with_name("Muse-Glimmer-1.5-30B-Assistant.gguf"), **{field: value})
    assert run() == {"none": "", "ngram-simple": ""}


def test_从已登记目录发现多个匹配时提示手动选择(discover):
    run, target, notes = discover
    library = target.parent / "library" / "sub"
    library.mkdir(parents=True)
    draft = _draft(library / "first.gguf")
    _draft(target.with_name("second.gguf"))
    assert run(dirs=[library.parent, target.parent / "missing"]) == {"none": "", "ngram-simple": ""}
    assert len(notes) == 1
    assert "请在启动面板选择文件" in notes[0]
    assert run(draft=draft)["draft-dflash2"] == str(draft)


def test_缺少预测头不能仅凭主模型名选择_MTP(discover):
    run, target, _ = discover
    _model(target, name="Model-with-MTP")
    assert "draft-mtp" not in run()
    _model(target, **{"muse-glimmer.nextn_predict_layers": 1})
    assert run()["draft-mtp"] == ""


def test_显式选择普通草稿并支持取消(discover):
    run, target, _ = discover
    draft = _model(target.with_name("small.gguf"), "llama", "Small draft")
    assert "draft-simple" not in run()
    assert run(draft=draft)["draft-simple"] == str(draft)
    cancel = Event()
    cancel.set()
    assert run(draft=draft, cancel=cancel) == {}


def test_忽略非首卷与不完整分卷(discover):
    run, target, _ = discover
    _draft(target.with_name("draft-00002-of-00002.gguf"))
    _draft(target.with_name("missing-00001-of-00002.gguf"))
    assert "draft-dflash2" not in run()
