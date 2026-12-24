"""逐项生成候选。每次比较只改父配置的一个值，最终收益独立配对。"""

from statistics import mean, median, stdev

import psutil

from core.process_manager import ProcessSupervisor

# 每项的不同取值上限，以及整轮可共享的额外配置数。
BUDGETS = {"quick": (1, 0), "standard": (3, 2), "deep": (5, 4)}
PRIMARY = {"chat": "first_ms", "long": "elapsed_ms", "generate": "tps", "parallel": "tps"}
LABELS = {
    "n_gpu_layers": "GPU 卸载层数", "context_size": "上下文长度", "parallel": "并发槽位",
    "flash_attn": "Flash Attention", "cache_type_k": "K 缓存精度", "cache_type_v": "V 缓存精度",
    "no_kv_offload": "KV 缓存放置", "kv_unified": "统一 KV 池",
    "n_cpu_moe": "CPU 专家层数", "moe_cache_mib": "MoE 缓存大小", "moe_cache_cpu_share": "CPU 专家分担比例",
    "threads": "生成线程数", "poll": "轮询级别", "batch_size": "逻辑批量",
    "ubatch_size": "物理批量", "threads_batch": "提示线程数",
    "cache_prompt": "提示缓存", "cache_ram": "内存缓存", "load_mode": "加载模式",
    "spec_type": "投机解码方法", "spec_draft_model": "草稿模型",
    "spec_draft_n_max": "最大草稿长度", "spec_draft_n_min": "最小草稿长度",
    "spec_draft_p_min": "草稿接受阈值",
}
DEFAULT_PARAMETERS = ("n_gpu_layers", "flash_attn", "cache_type_k", "cache_type_v", "threads")
DEFAULTS = {
    "n_gpu_layers": "auto", "context_size": 4096, "parallel": 1, "flash_attn": "auto",
    "cache_type_k": "f16", "cache_type_v": "f16", "no_kv_offload": None, "kv_unified": None,
    "n_cpu_moe": 0, "moe_cache_mib": None, "moe_cache_cpu_share": None,
    "threads": -1, "threads_batch": -1, "poll": 50, "batch_size": 2048, "ubatch_size": 512,
    "cache_prompt": None, "cache_ram": None, "load_mode": "auto", "spec_type": "none",
    "spec_draft_model": None, "spec_draft_n_max": 3, "spec_draft_n_min": 0, "spec_draft_p_min": 0.0,
}
MOE = ("n_cpu_moe", "moe_cache_mib", "moe_cache_cpu_share")
KV_TYPES = ("cache_type_k", "cache_type_v")
FLOAT_CACHE = ("f16", "f32", "bf16")


def display_value(key, value):
    """把命令行的负向开关和默认值转换为面板可核对的取值。"""
    if value is None or value == "":
        return "引擎默认"
    if key == "no_kv_offload":
        return "CPU" if value else "GPU"
    if isinstance(value, bool):
        return "开启" if value else "关闭"
    if value == "auto" or key in ("threads", "threads_batch") and value == -1:
        return "自动"
    if key == "cache_ram" and value == -1:
        return "不限"
    if key in ("cache_ram", "moe_cache_mib"):
        return f"{value} MiB"
    if key == "spec_type" and value == "none":
        return "关闭"
    return str(value)


def performance(params):
    values = {k: params.get(k, v) for k, v in DEFAULTS.items()}
    if "spec_type" not in params and values["spec_draft_model"]:
        values["spec_type"] = "auto"
    return values


def changes(base, candidate):
    old = performance(base)
    return {k: [old[k], v] for k, v in performance(candidate).items() if v != old[k]}


def modified(base, patch):
    result = {**base, **patch}
    for key in ("kv_unified", "cache_prompt", "no_kv_offload", "cache_ram", "moe_cache_mib", "moe_cache_cpu_share"):
        if key in patch and patch[key] is None:
            result.pop(key, None)
    if patch.get("spec_type") == "auto":
        result.pop("spec_type")
    return result


def selected(settings):
    keys = settings.get("parameters")
    if keys is None:
        keys = {"long": ("ubatch_size", "batch_size", "threads_batch", "threads"),
                "chat": ("cache_prompt", "ubatch_size", "threads_batch", "threads"),
                "parallel": ("parallel", "kv_unified", "batch_size", "ubatch_size")}.get(
                    settings["scenario"], DEFAULT_PARAMETERS)
    keys = list(dict.fromkeys(keys))
    if not keys or any(k not in LABELS for k in keys):
        raise ValueError("请选择有效的调优参数。")
    if settings.get("mode") == "single" and len(keys) != 1:
        raise ValueError("只调一项时必须选择一个参数。")
    return keys


def placement(params, effective, model):
    actual = effective.get("offloaded")
    total = effective.get("total_layers") or model.block_count + 1
    if isinstance(actual, int):
        return "full" if actual >= total else "partial"
    requested = params.get("n_gpu_layers", "auto")
    if isinstance(requested, int) and 0 <= requested < model.block_count:
        return "partial"
    return "unknown"


def priority(config, effective, model, settings, feasible):
    """放置变化后重新排队。强制要求、依赖先于历史中的耗时和收益。"""
    order = []
    if config.get("context_size", 4096) < settings["capacity"] * settings["lanes"]:
        order.append("context_size")
    if config.get("parallel", 1) < settings["lanes"]:
        order.append("parallel")
    state = placement(config, effective, model)
    if not feasible or state == "partial":
        order.extend(("n_gpu_layers", "parallel", "context_size", "flash_attn",
                      *KV_TYPES, "no_kv_offload", *MOE, "threads"))
    if settings["lanes"] > 1:
        order.extend(("parallel", "context_size", "kv_unified"))
    if settings["scenario"] == "chat":
        order.extend(("cache_prompt", "cache_ram"))
    if settings["scenario"] == "long":
        order.extend(("ubatch_size", "batch_size", "threads_batch"))
    if state == "unknown":
        order.append("n_gpu_layers")
    order.extend(("flash_attn", *KV_TYPES, "spec_type", "spec_draft_model",
                  "spec_draft_n_max", "spec_draft_n_min", "spec_draft_p_min"))
    order.extend(LABELS)
    return list(dict.fromkeys(order))


def skip_reason(key, config, settings, model):
    p = performance(config)
    if key in settings.get("locks", ()):
        return "已锁定"
    if key in KV_TYPES and settings.get("kv_precision", "keep") == "keep":
        return "保持缓存精度，允许 Q8 或进一步压缩后可测"
    if key in MOE and not model.expert_count:
        return "模型没有 MoE 专家"
    if key.startswith("moe_cache_") and config.get("moe_cache_fit"):
        return "自动专家缓存已接管缓存分配"
    if key == "moe_cache_cpu_share" and not p["moe_cache_mib"]:
        return "需先启用 MoE 缓存"
    if key == "spec_draft_model" and not p["spec_type"].startswith("draft-"):
        return "当前方法未使用外部草稿"
    if key.startswith("spec_draft_") and key != "spec_draft_model":
        if not p["spec_type"].startswith("draft-"):
            return "当前方法不使用草稿长度或接受阈值"
        if key == "spec_draft_p_min" and p["spec_type"] not in ("draft-simple", "draft-mtp", "draft-dflash", "draft-dflash2"):
            return "此方法未确认使用该概率阈值"
    if key == "cache_ram" and p["cache_prompt"] is False:
        return "关闭提示缓存时无法验证会话恢复"
    if key == "cache_ram" and config.get("cache_disk"):
        return "磁盘缓存依赖 RAM 缓存，无法独立比较"
    return ""


def legal(key, config, settings):
    p = performance(config)
    if p["ubatch_size"] > p["batch_size"]:
        return False
    if p["cache_type_v"].startswith(("q", "iq")) and p["flash_attn"] in ("off", False):
        return False
    if p["spec_draft_n_min"] > p["spec_draft_n_max"]:
        return False
    if key == "parallel" and p["parallel"] < settings["lanes"]:
        return False
    if key in ("parallel", "context_size"):
        required = settings["lanes"] if p["kv_unified"] is True else p["parallel"]
        if p["context_size"] < settings["capacity"] * required:
            return False
    if key == "kv_unified" and config.get("kv_unified_preempt") is not None:
        return False
    return True


def ordered_values(key, config, settings, model, *, fit=None, moe=None, methods=(), drafts=()):
    """候选按本项的试探顺序排列，数值参数从邻近处沿改善方向扩展。"""
    p = performance(config)
    value = p[key]
    layers = model.block_count
    if key == "context_size":
        slots = settings["lanes"] if p["kv_unified"] is True else max(settings["lanes"], p["parallel"])
        need = settings["capacity"] * slots
        allowed = sorted(n for n in settings.get("context_options", (2048, 4096, 8192, 16384, 32768)) if n >= need)
        return allowed[:1] + sorted(allowed, key=lambda n: abs(n - value))
    if key == "parallel":
        return list(settings.get("parallel_options", (1, 2, 4, 8)))
    if key == "n_gpu_layers":
        if not layers:
            return ["auto"]
        edge = fit if isinstance(fit, int) and 0 <= fit <= layers else layers
        nearby = [value + 1, value - 1] if isinstance(value, int) else []
        values = [edge, "auto", *nearby, edge - 1, edge + 1, layers, layers // 2, 0]
        if fit is None and value != "auto":
            values.insert(0, "auto")
        return [n for n in values if n == "auto" or 0 <= n <= layers]
    if key == "flash_attn":
        return ["on", "auto", "off"]
    if key in KV_TYPES:
        types = ["q8_0", "q5_0", "q4_0"] if settings.get("kv_precision") == "low" else ["q8_0"]
        if value not in FLOAT_CACHE:
            types.append("f16")
        return types
    if key == "kv_unified":
        return [True, False, None]
    if key in ("no_kv_offload", "cache_prompt"):
        return [False, True] if key == "cache_prompt" else [True, False]
    if key in ("batch_size", "ubatch_size"):
        return [max(1, value // 2), min(65536, value * 2), max(1, value // 4),
                min(65536, value * 4), 256, 512, 1024, 2048, 4096, 128]
    if key in ("threads", "threads_batch"):
        logical = min(256, psutil.cpu_count() or 4)
        physical = min(256, psutil.cpu_count(logical=False) or logical)
        return [physical, max(1, physical // 2), logical, -1]
    if key == "poll":
        return [0, 50, 100, 25, 75]
    if key == "cache_ram":
        free = psutil.virtual_memory().available // 2**20
        return [0, *(n for n in (512, 2048) if n <= free // 2), None]
    if key == "load_mode":
        modes = ["auto", "mmap", "none", "dio"]
        if model.file_size < psutil.virtual_memory().available // 2:
            modes.extend(("mlock", "mmap+mlock"))
        return modes
    if key == "n_cpu_moe":
        return [max(1, layers // 8), layers // 2, 0, layers] if layers else []
    if key == "moe_cache_mib":
        return [*([moe[key]] if moe and key in moe else []), 512, 1024, 2048, 0, None]
    if key == "moe_cache_cpu_share":
        return [*([moe[key]] if moe and key in moe else []), 0.25, 0.5, 0.75, 0.0, 1.0]
    if key == "spec_type":
        return list(methods)
    if key == "spec_draft_model":
        return list(drafts)
    if key == "spec_draft_n_max":
        return [max(1, value // 2), min(64, value * 2), 3, 8, 16]
    if key == "spec_draft_n_min":
        return [1, 0, 2, 3]
    if key == "spec_draft_p_min":
        return [0.25, 0.5, 0.75, 0.0]
    return []


def axis_candidates(key, parent, settings, model, **hints):
    if skip_reason(key, parent, settings, model):
        return []
    seen = {tuple(ProcessSupervisor._build_command(parent))}
    result = []
    for value in ordered_values(key, parent, settings, model, **hints):
        candidate = modified(parent, {key: value})
        if set(changes(parent, candidate)) != {key} or not legal(key, candidate, settings):
            continue
        command = tuple(ProcessSupervisor._build_command(candidate))
        if command not in seen:
            result.append(candidate)
            seen.add(command)
    return result


def summarize(rows):
    if not rows:
        return {}
    metrics = {}
    for key in ("elapsed_ms", "first_ms", "reasoning_first_ms", "tps", "total_tps", "slowest_tps", "free_mib",
                "acceptance", "draft_n", "draft_n_accepted", "cold_first_ms", "revisit_first_ms", "ram_restores"):
        values = [r[key] for r in rows if r.get(key) is not None]
        if values:
            metrics[key] = min(values) if key == "free_mib" else median(values)
    return metrics


def variation(values):
    return stdev(values) / mean(values) if len(values) >= 2 else 0.0


def paired_gain(scenario, old, new):
    if old["sample"] != new["sample"]:
        raise ValueError("复测样本未配对")
    same = ["requested_prompt_n", "lanes"]
    if scenario != "chat":
        same.append("generated_n")
    if any(old.get(key) != new.get(key) for key in same):
        raise ValueError("复测请求的输入长度、固定输出数量或并发规模不一致")
    metric = PRIMARY[scenario]
    ratio = new[metric] / old[metric]
    return ratio - 1 if metric == "tps" else 1 - ratio


def paired(scenario, baseline, candidate, cv):
    """仅比较同轮同样本。分别保留两轮结果，防止一次偶然快跑主导结论。"""
    metric = PRIMARY[scenario]
    gains = []
    rounds = []
    for reference, measured in zip(baseline, candidate, strict=True):
        if len(reference) < 3 or len(reference) != len(measured):
            raise ValueError("复测样本数不足")
        series = [paired_gain(scenario, old, new) for old, new in zip(reference, measured)]
        rounds.append(median(series))
        gains.extend(series)
    gain = median(gains)
    result = {"gain": gain, "rounds": rounds, "threshold": max(0.03, 2 * cv), "costs": []}
    if len(rounds) != 2 or min(rounds) <= 0 or gain <= result["threshold"]:
        result["status"] = "keep"
        return result
    before = summarize(baseline[0] + baseline[1])
    after = summarize(candidate[0] + candidate[1])
    for key, label in (("first_ms", "首段等待"), ("elapsed_ms", "完成时间"), ("tps", "生成速度")):
        if key == metric or not before.get(key) or not after.get(key):
            continue
        ratio = after[key] / before[key]
        loss = 1 - ratio if key == "tps" else ratio - 1
        if loss > 0.10:
            result["costs"].append(f"{label}变差 {loss:.1%}")
    result["status"] = "tradeoff" if result["costs"] else "improved"
    return result
