"""固定测量值，核对自动调优调度、结论和记录边界。"""

import json
import os
from threading import Event
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from core.autotune import engine, tools
from core.autotune.runtime import TrialError
from core.autotune.search import DEFAULTS, axis_candidates, changes, paired, performance


@pytest.fixture
def task(tmp_path, monkeypatch):
    for name in os.environ:
        if name.upper().startswith("LLAMA_ARG_"):
            monkeypatch.delenv(name)
    model = SimpleNamespace(block_count=32, expert_count=0, architecture="demo", quant_type="Q4", file_size=123)
    monkeypatch.setattr(engine, "_parse_gguf", lambda _: model)
    monkeypatch.setattr(engine, "engine_version", lambda _: "build")
    monkeypatch.setattr(engine, "devices", lambda: [])
    monkeypatch.setattr(engine.psutil, "cpu_count", lambda logical=True: 16 if logical else 8)
    monkeypatch.setattr(engine.psutil, "virtual_memory", lambda: SimpleNamespace(available=16 * 2**30))
    path = tmp_path / "model.gguf"
    path.touch()
    base = dict(model_path=str(path), server_path=str(path), context_size=4096,
                parallel=1, n_gpu_layers="auto", api_key="private-api-key", temp=0.55)
    opts = dict(scenario="long", budget="quick", locks=["n_gpu_layers", "flash_attn"], text="私人材料")
    task = engine.Tuning(base, opts, tmp_path, Event(), Event(), lambda d: None, use_tools=False)
    task.calls = []
    task.models = []
    task.factor = 0.7
    task.oom = False

    class Server:
        load_s = 3.0
        per_lane_context = 4096
        url = "http://127.0.0.1:1111"
        api_key = "transient"

        def __init__(self, config, cancel):
            self.config = config
            self.better = config.get("ubatch_size") == 256
            task.models.append(performance(config))
            assert config["temp"] == base["temp"]

        def __enter__(self):
            self.effective = getattr(task, "evidence", lambda cfg: {})(self.config)
            if task.oom and not changes(base, self.config):
                raise TrialError("oom", "内存不足")
            return self

        def __exit__(self, *_):
            pass

        def measure(self, scenario, sample, **opts):
            task.calls.append((sample, opts))
            if opts.get("capacity"):
                return {"verified_tokens_per_lane": opts["capacity"] - 2}
            if hasattr(task, "response"):
                return task.response(self.config, sample)
            t = task.factor if self.better else 1
            return dict(first_ms=t * 10, elapsed_ms=t * 1000, tps=100 / t, prompt_n=100, generated_n=128)

    monkeypatch.setattr(engine, "TrialServer", Server)
    return task


@pytest.fixture
def run(task, monkeypatch):
    # 调度用例只读内存记录。下方的文件测试直接使用 task，保留逐次落盘和脱敏检查。
    monkeypatch.setattr(engine.RunLog, "save", lambda self: None)
    return task


def test_显存恢复逐卡检查而非只看最小值(run, monkeypatch):
    run.gpus = [dict(uuid="A", free_mib=1024), dict(uuid="B", free_mib=8192)]
    run.identified = {"hardware": engine.hardware(run.gpus)}
    run.free = engine.free_memory(run.gpus)
    busy = [run.gpus[0], dict(uuid="B", free_mib=6144)]
    readings = MagicMock(side_effect=[busy, run.gpus])
    monkeypatch.setattr(engine, "devices", readings)
    monkeypatch.setattr(run.cancel, "wait", lambda _: False)
    run._recover()
    assert readings.call_count == 2


def test_独立样本倒序和无敏感内容的记录(task):
    task.base["act_type"] = "bf16"
    result = task.run()
    assert result["status"] == "improved"
    assert result["gain"] == pytest.approx(0.3)
    assert result["changes"] == {"ubatch_size": [512, 256]}
    assert [p["ubatch_size"] for p in task.models[-4:]] == [512, 256, 256, 512]
    assert result["tried"] == 4
    raw = task.history.path.read_text(encoding="utf8")
    assert all(x not in raw for x in ("private-api-key", "私人材料", "--api-key", "transient"))
    history = json.loads(raw)
    assert history["status"] == "improved"
    assert history["settings"]["baseline"]["act_type"] == "bf16"
    resumed = engine.RunLog(task.folder, history["environment"], history["settings"])
    assert resumed.costs["server"] == history["costs"]["server"]
    assert resumed.hints["ubatch_size"] > 0
    history["settings"]["baseline"]["act_type"] = "f32"
    other = engine.RunLog(task.folder, history["environment"], history["settings"])
    assert not other.hints and not other.costs
    assert len([1 for _, kw in task.calls if kw.get("capacity") == 4096]) == 7
    assert all(s >= 6000 for s, kw in task.calls if kw.get("text"))
    assert [[r["sample"] for r in trial["rows"]] for trial in history["trials"][-4:]] == [
        [100, 101, 102], [100, 101, 102], [200, 201, 202], [200, 201, 202],
    ]


def test_微小波动保留原值(run):
    run.factor = 0.98
    assert run.run()["status"] == "keep"


def test_基线失败只有可用性结论(run):
    run.oom = True
    result = run.run()
    assert result["status"] == "viable"
    assert result["gain"] is None
    assert result["baseline"] == {}


def test_硬性限制和未知显存(run):
    run.latency = 30
    assert run.run()["status"] == "none"
    run.reserve = 200
    assert run.run()["status"] == "unverified"


def test_取消不会继续加载(run):
    def progress(info):
        if info["tried"] > 0:
            run.cancel.set()
    run.progress = progress
    assert run.run()["status"] == "cancelled"
    assert len(run.models) <= 2


def test_提前结束仍要完整复测(run):
    def progress(info):
        if info["tried"] > 0:
            run.finish.set()
    run.progress = progress
    result = run.run()
    assert result["status"] == "improved" and result["tried"] == 1
    assert len(run.models) == 6


def _screen_with_tools(run, monkeypatch, parameter, scores, moe_cost=None):
    run.use_tools = True
    helper = MagicMock(info={})
    helper.moe_cost.return_value = moe_cost
    helper.screen_groups.return_value = [[0, 1, 2]]
    helper.screen.return_value = scores
    monkeypatch.setattr(tools, "Tools", lambda *_: helper)
    run.parameters = [parameter]
    run.per_axis = run.limit = 3
    measure = run._measure

    def measured(*args, **kwargs):
        result = measure(*args, **kwargs)
        # 用固定的服务成本触发工具筛选，避免依赖测试机器的运行速度。
        run.history.costs["server"] = 40
        return result

    run._measure = measured
    return run.run(), helper


def test_工具批量筛选不重复计费且不得用工具分数推荐(run, monkeypatch):
    result, helper = _screen_with_tools(run, monkeypatch, "threads", {0: 1, 1: 999999, 2: 2}, moe_cost=6)
    helper.moe.assert_not_called()
    helper.screen.assert_called_once()
    assert result["tried"] == 3
    assert len(run.models) == 3
    assert result["status"] == "keep"
    assert "仅辅助工具" in result["details"]


def test_参数锁定与物理批量限制():
    model = SimpleNamespace(block_count=12, expert_count=8, file_size=100)
    base = dict(model_path="demo", n_gpu_layers=3, cache_type_v="q8_0", batch_size=256, ubatch_size=128)
    options = dict(scenario="generate", locks=["batch_size", "n_gpu_layers"])
    options.update(lanes=1, capacity=4096)
    items = [item for k in DEFAULTS for item in axis_candidates(k, base, options, model, fit=4)]
    assert items and all(x["n_gpu_layers"] == 3 and x["batch_size"] == 256 for x in items)
    assert all(x.get("ubatch_size") <= 256 and x.get("flash_attn") != "off" for x in items)
    assert all(len(changes(base, item)) == 1 for item in items)
    assert any(x.get("n_cpu_moe") for x in items)
    assert all(not axis_candidates(key, base, dict(options, locks=list(DEFAULTS)), model) for key in DEFAULTS)


def test_两轮同向且次要时间恶化时提示代价():
    def rows(time, speed):
        return [dict(sample=i, first_ms=time, tps=speed, elapsed_ms=100) for i in range(3)]
    reference = [rows(100, 20)] * 2
    improved = rows(150, 30)
    assert paired("generate", reference, [improved] * 2, 0)["status"] == "tradeoff"
    assert paired("generate", reference, [improved, rows(100, 19)], 0)["status"] == "keep"
    assert paired("generate", reference, [rows(100, 21)] * 2, 0.04)["status"] == "keep"
    with pytest.raises(ValueError):
        paired("chat", reference, [improved, []], 0)
    improved[0]["requested_prompt_n"] = 4096
    with pytest.raises(ValueError, match="输入长度"):
        paired("long", reference, [improved] * 2, 0)


def test_环境覆写影响正式命令时禁止生成推荐(run, monkeypatch):
    monkeypatch.setenv("LLAMA_ARG_N_GPU_LAYERS", "0")
    result = run.run()
    assert result["status"] == "unverified"
    assert "LLAMA_ARG_N_GPU_LAYERS" in result["message"]
    assert not run.models


def test_部分结果缺失走服务且不超预算(run, monkeypatch):
    result, helper = _screen_with_tools(run, monkeypatch, "ubatch_size", {1: 20, 2: 10})
    assert result["status"] == "improved"
    helper.screen.assert_called_once()
    assert result["tried"] == 3
    assert len(run.models) == 8
    assert run.models[1]["ubatch_size"] == 256


def test_校准波动过大需要补测且不允许应用(run, monkeypatch):
    request = run._request
    values = iter([400, 1700, 2000])
    def jitter(server, sample, text=""):
        row = request(server, sample, text)
        if sample == 8000:
            row["elapsed_ms"] = next(values)
        return row
    monkeypatch.setattr(run, "_request", jitter)
    result = run.run()
    assert result["status"] == "unverified"
    assert run.calibration == [400, 1700, 2000]
    assert not result.get("changes")


def test_硬性时延限制强制服务筛选(run):
    run.tools = MagicMock()
    run.latency = 1500
    run.task_s = 3
    assert run._screen([run.base]) == {}
    run.tools.screen_groups.assert_not_called()


def _configure(run, keys, *, base=None, **settings):
    opts = dict(run.settings, parameters=keys, mode="single" if len(keys) == 1 else "sequential",
                locks=[], kv_precision="q8", scenario="generate", text="")
    opts.update(settings)
    run.__init__({**run.base, **(base or {})}, opts, run.folder, Event(), Event(), run.progress, use_tools=False)


def _response(speed, **metrics):
    return dict(first_ms=20, elapsed_ms=1000 / speed, tps=speed, requested_prompt_n=128, generated_n=64,
                lanes=1, **metrics)


def test_依次调优沿用胜者且每次只有一项变化(run):
    _configure(run, ["cache_type_k", "cache_type_v", "n_gpu_layers"],
               base=dict(n_gpu_layers=28), budget="quick")
    run.evidence = lambda cfg: {"flash_attn": True}
    def respond(config, sample):
        p = performance(config)
        return _response(100 + 20 * (p["n_gpu_layers"] == "auto") + 10 * (p["cache_type_k"] == "q8_0")
                         + 5 * (p["cache_type_v"] == "q8_0"))
    run.response = respond
    result = run.run()
    assert result["status"] == "improved" and result["tried"] == 3
    assert set(result["changes"]) == {"n_gpu_layers", "cache_type_k", "cache_type_v"}
    assert result["quality_warning"]
    rows = [trial for trial in run.history.data["trials"] if "delta" in trial]
    assert [list(t["delta"]) for t in rows] == [["n_gpu_layers"], ["cache_type_k"], ["cache_type_v"]]
    assert rows[-1]["parent"]["cache_type_k"] == "q8_0"


def test_单项不隐式启用依赖或降低精度(run):
    _configure(run, ["cache_type_v"], base=dict(flash_attn="off"), budget="deep")
    result = run.run()
    assert result["status"] == "keep" and result["tried"] == 0
    assert "Flash Attention" in result["details"]
    _configure(run, ["cache_type_k"], kv_precision="keep")
    assert run.run()["tried"] == 0


def test_慢一步解锁量化V但不能递归分支(run):
    _configure(run, ["flash_attn", "cache_type_v"], base=dict(flash_attn="off"), budget="standard")
    run.evidence = lambda cfg: {"flash_attn": cfg.get("flash_attn") == "on"}
    def respond(config, sample):
        if config.get("cache_type_v") == "q8_0":
            return _response(118)
        return _response(93 if config["flash_attn"] == "on" else 91 if config["flash_attn"] == "auto" else 100)
    run.response = respond
    result = run.run()
    assert result["status"] == "improved" and result["gain"] == pytest.approx(0.18)
    assert sum(t["stage"] == "条件回访" for t in run.history.data["trials"]) == 1


def test_两项同时不满足可以逐步找起点(run):
    _configure(run, ["parallel", "context_size"], base=dict(context_size=2048), capacity=4096, lanes=2)
    result = run.run()
    assert result["status"] == "viable"
    assert result["changes"] == {"parallel": [1, 2], "context_size": [2048, 8192]}
    assert all(p["parallel"] == 2 and p["context_size"] == 8192 for p in run.models)


def test_主动锁定自动卸载时拒绝引擎改变生效层数(run):
    _configure(run, ["cache_type_k"], locks=["n_gpu_layers"])
    run.evidence = lambda cfg: {"offloaded": 23 if "cache_type_k" in cfg else 22}
    run.response = lambda cfg, sample: _response(120 if "cache_type_k" in cfg else 100)
    result = run.run()
    assert result["status"] == "keep" and "已锁定的GPU" in result["details"]


def test_初筛快但复测两对落后即可判负(run):
    _configure(run, ["ubatch_size"])
    run.response = lambda cfg, sample: _response(
        (90 if sample >= 100 else 120) if cfg.get("ubatch_size") == 256 else 100)
    result = run.run()
    assert result["status"] == "keep" and result["early_stop"]
    assert not result.get("changes") and not result.get("gain")
    assert len(run.history.data["trials"][-1]["rows"]) == 2
    assert not any(t["round"] == 2 for t in run.history.data["trials"])


def test_计时超限不产生可应用推荐(run, monkeypatch):
    _configure(run, ["ubatch_size"], time_limit_s=1000)
    original = run._verify
    def late(*args):
        result = original(*args)
        run.started -= 1001
        return result
    monkeypatch.setattr(run, "_verify", late)
    result = run.run()
    assert result["status"] == "unverified" and not result.get("changes")


def test_仅明确的显存不足会缩小层数范围(run, monkeypatch):
    _configure(run, ["n_gpu_layers"], base=dict(n_gpu_layers=30), budget="standard")
    measure = run._measure
    def low_memory(config, *args, **kwargs):
        n = config.get("n_gpu_layers")
        if n == "auto" or n > 25:
            return dict(status="reserve", rows=[], effective={"offloaded": 30}, free_mib=500)
        return measure(config, *args, **kwargs)
    monkeypatch.setattr(run, "_measure", low_memory)
    result = run.run()
    assert result["status"] == "viable" and result["changes"]["n_gpu_layers"][1] <= 25


def test_配套文件只在允许时预备并验证投机统计(run, monkeypatch):
    from core.autotune import speculative
    draft = run.folder / "assistant.gguf"
    draft.touch()
    monkeypatch.setattr(speculative, "discovery", lambda *args: {"draft-dflash2": str(draft)})
    run.response = lambda cfg, sample: _response(120, draft_n=6, draft_n_accepted=3, acceptance=0.5) \
        if cfg.get("spec_type") == "draft-dflash2" else _response(100)
    run.evidence = lambda cfg: {"spec_type": cfg.get("spec_type", "none")}
    _configure(run, ["spec_type"])
    assert run.run()["tried"] == 0
    _configure(run, ["spec_type", "spec_draft_model"])
    result = run.run()
    assert result["status"] == "improved" and result["winner"]["acceptance"] == 0.5
    assert result["changes"]["spec_draft_model"] == [None, str(draft)]
    assert run.identified_target["files"] != run.identified["files"]
    assert all(len(t["delta"]) == 1 for t in run.history.data["trials"] if "delta" in t)


def test_方法名存在但无草稿提议不可宣称提速(run, monkeypatch):
    from core.autotune import speculative
    monkeypatch.setattr(speculative, "discovery", lambda *args: {"ngram-simple": ""})
    _configure(run, ["spec_type"])
    run.evidence = lambda cfg: {"spec_type": cfg.get("spec_type", "none")}
    run.response = lambda cfg, sample: _response(120 if cfg.get("spec_type") else 100)
    result = run.run()
    assert result["status"] == "keep" and "未观测到草稿提议" in result["details"]

def test_只在两次节省能跨过加层门槛时回访(run, monkeypatch):
    _configure(run, ["n_gpu_layers", "cache_type_k", "cache_type_v"],
               base=dict(n_gpu_layers=20, flash_attn="on"), budget="standard")
    run.use_tools = True
    helper = MagicMock(info={})
    helper.fit.return_value = 21
    helper.screen_groups.return_value = []
    monkeypatch.setattr(tools, "Tools", lambda *_: helper)
    def freed(config):
        return sum(90 for k in ("cache_type_k", "cache_type_v") if config.get(k) == "q8_0")
    def estimate(config):
        return 10000 + (config["n_gpu_layers"] - 20) * 160 - freed(config)
    helper.memory_estimate.side_effect = estimate
    measure = run._measure
    def measured(config, *args, **kwargs):
        n = config["n_gpu_layers"]
        if n == "auto" or n > 20 and freed(config) < 180:
            return dict(status="reserve", rows=[], free_mib=300)
        result = measure(config, *args, **kwargs)
        result["free_mib"] = 540 + freed(config) - (n - 20) * 160
        run.reserve = 512
        run.gpus = [dict(uuid="card")]
        return result
    def mock_memory(sampler, trial):
        trial.update(free_mib=540)
    monkeypatch.setattr(run, "_measure", measured)
    monkeypatch.setattr(run, "_memory", mock_memory)
    run.response = lambda cfg, sample: _response(119 if cfg["n_gpu_layers"] == 21 else 100 - freed(cfg) / 30)
    run.evidence = lambda cfg: {"flash_attn": True, "offloaded": cfg["n_gpu_layers"], "total_layers": 33}
    result = run.run()
    assert result["status"] == "improved"
    assert result["changes"]["n_gpu_layers"] == [20, 21]
    assert len([t for t in run.history.data["trials"] if t["stage"] == "条件回访"]) == 2


def test_并发辅助测量仅在长输出能摊平成本时调用(run):
    _configure(run, ["threads"], base=dict(parallel=4), lanes=4, capacity=1024, scenario="parallel")
    run.tools = MagicMock()
    run.tools.can_pressure.return_value = True
    run.tools.pressure.return_value = 322.0
    run.history = SimpleNamespace(costs={})
    server = SimpleNamespace(url="http://127.0.0.1:12345", api_key="session-key")
    trial = {"rows": [{"elapsed_ms": 10000, "generated_n": 4 * 32}]}
    run._pressure_probe(server, trial, run.base)
    run.tools.pressure.assert_not_called()
    trial["rows"][0]["generated_n"] = 4 * 512
    run._pressure_probe(server, trial, run.base)
    run.tools.pressure.assert_called_once_with(server.url, api_key=server.api_key)
    assert trial["pressure_tps"] == 322.0


def test_缓存等可选参数的缺省与显式值区分():
    from core.autotune.search import modified
    for key in ("kv_unified", "cache_prompt", "no_kv_offload", "cache_ram"):
        enabled = modified({}, {key: True if key != "cache_ram" else 0})
        assert changes({}, enabled) == {key: [None, enabled[key]]}
        assert key not in modified(enabled, {key: None})


def test_两个缓存值没有改变命中时不归因于缓存(run):
    _configure(run, ["cache_ram"], base=dict(cache_ram=0))
    run.response = lambda cfg, sample: _response(150 if cfg.get("cache_ram") else 100,
                                               revisit_cache_n=0, ram_restores=0)
    result = run.run()
    assert result["status"] == "keep"
    assert "未观察到缓存命中" in result["details"]


@pytest.mark.parametrize(("start", "reverse"), [("010", False), ("001", False), ("111", True)])
def test_逐项调度回放典型起点(run, monkeypatch, start, reverse):
    """复用开发验收数据的两档搜索空间。复测使用模拟值，仅检验取点顺序。"""
    from core.autotune import coordinate
    axes = ("n_gpu_layers", "cache_type_k", "cache_type_v")
    values = (("auto", 50), ("f16", "q8_0"), ("f16", "q8_0"))
    speeds = {"000": 26.619, "001": 25.724, "011": 26.725, "010": 28.266,
              "110": 18.569, "111": 17.547, "101": 17.389, "100": 17.357}

    def bits(config):
        return "".join(str(pair.index(config[key])) for key, pair in zip(axes, values))

    def choices(key, parent, *args, **kwargs):
        pair = values[axes.index(key)]
        return [{**parent, key: pair[1 - pair.index(parent[key])]}]

    monkeypatch.setattr(coordinate, "axis_candidates", choices)
    run.evidence = lambda cfg: dict(flash_attn=True, total_layers=53,
                                    offloaded=53 if cfg["n_gpu_layers"] == "auto" else 50)
    run.response = lambda cfg, sample: _response(speeds[bits(cfg)])
    base = {key: pair[int(digit)] for key, pair, digit in zip(axes, values, start)}
    _configure(run, list(axes[::-1] if reverse else axes), base=base)
    result = run.run()

    assert result["status"] == ("keep" if start == "010" else "improved")
    assert result["tried"] == len(axes)
    if start[0] == "1":
        trials = [trial for trial in run.history.data["trials"] if trial["stage"] == "搜索参数"]
        assert list(trials[0]["delta"]) == ["n_gpu_layers"]
    endpoint = {**base, **{key: pair[1] for key, pair in result.get("changes", {}).items()}}
    assert bits(endpoint) == "010"
