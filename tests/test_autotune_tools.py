"""官方工具的参数、输出、降级及隔离测试。"""

from contextlib import ExitStack
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import socket
import sys
from threading import Event, Thread
from types import SimpleNamespace

import psutil
import pytest

from core.autotune import tools as tool_runner
from core.autotune.tools import Tools, _OPTIONS, _Run
from core.autotune.vendor import server_bench


def _make_tools(tmp_path, monkeypatch, *, parallel=1, moe=False, missing=(), mismatched=()):
    server = tmp_path / "llama-server.exe"
    model = tmp_path / "测例.gguf"
    model.touch()
    for name in ("llama-server", *_OPTIONS):
        if name not in missing:
            (tmp_path / (name + ".exe")).touch()
    params = {
        "model_path": str(model), "server_path": str(server), "context_size": 2048, "batch_size": 2048,
        "ubatch_size": 512, "parallel": parallel, "n_gpu_layers": 23, "min_free_mib": 1024,
        "moe_experts": 8 if moe else 0, "n_cpu_moe": 4 if moe else 0, "api_key": "日常服务密钥",
    }

    def probe(self, label, argv, timeout, **kwargs):
        name = Path(argv[0]).stem
        if label.endswith("--version"):
            return _Run(code=0, errors=("version: 1.2.0-dev (build 13367, commit 12345678)" if name in mismatched
                                        else "version: 1.2.0-dev (build 13368, commit 7b923e60a)"))
        suffix = "--no-plots --max-mib"
        common = "-fit --no-mmproj --moe-cache-mib --moe-cache-cpu-share --fit-print --log-jsonl -ncmoe -np -ngl"
        if name == "llama-server":
            suffix += " " + " ".join(_OPTIONS["llama-fit-params"])
        return _Run(code=0, output=" ".join(_OPTIONS.get(name, ())) + f" {suffix} jsonl {common}")

    logs = []
    with monkeypatch.context() as setup:
        setup.setattr(Tools, "_run", probe)
        instance = Tools(params, Event(), tmp_path / "data", logs.append)
    return instance, params, logs


def _lines(*rows):
    return "\n".join(json.dumps(row) for row in rows)


def test_missing_and_mismatched_tools(tmp_path, monkeypatch):
    tools, params, logs = _make_tools(tmp_path, monkeypatch, missing=("llama-fit-params",),
                                      mismatched=("llama-bench",))
    assert tools.info["server"]["build"] == 13368
    assert not tools.info["tools"]["llama-fit-params"]["available"]
    assert not tools.info["tools"]["llama-bench"]["available"]
    assert tools.info["tools"]["llama-batched-bench"]["available"]
    assert tools.fit() is None
    assert tools.screen([params, dict(params, ubatch_size=256)], "chat") == {}
    assert tools.moe_cost() is None
    assert any("构建或参数不兼容" in log for log in logs)


@pytest.mark.parametrize(("answer", "expected"), [
    ("-c 2048 -ngl 18\n", 18), ("-c 2048 -ngl 0\n", 0),
    ("-c 2048 -ngl 18 -ot \"a=CPU\"\n", None),
    ("-c 1024 -ngl 18\n", None),
])
def test_fit_requires_reproducible_parameters(tmp_path, monkeypatch, answer, expected):
    tools, params, _ = _make_tools(tmp_path, monkeypatch)

    def run(label, argv, timeout):
        assert argv[argv.index("-c") + 1] == str(params["context_size"])
        assert argv[argv.index("-fitt") + 1] == str(params["min_free_mib"])
        assert argv[argv.index("-ctk") + 1] == argv[argv.index("-ctv") + 1] == "f16"
        assert params["api_key"] not in argv
        return _Run(code=0, output=answer, errors="separate logs")

    monkeypatch.setattr(tools, "_run", run)
    assert tools.fit() == expected


def test_bench_groups_real_combinations_and_preserves_partial_rows(tmp_path, monkeypatch):
    tools, params, logs = _make_tools(tmp_path, monkeypatch)
    configs = [dict(params, ubatch_size=size) for size in (256, 1024, 128, 512)]
    configs += [dict(params, threads=4, threads_batch=2), dict(params, n_gpu_layers=1)]

    def run(label, argv, timeout):
        assert label == "llama-bench" and argv[argv.index("-pg") + 1] == "1920,128"
        assert argv[argv.index("-b") + 1] == "2048"
        assert set(argv[argv.index("-ub") + 1].split(",")) == {"128", "256", "512", "1024"}
        assert argv[argv.index("-o") + 1] == "jsonl" and "-fitt" not in argv
        row = {"n_prompt": 1920, "n_gen": 128, "n_depth": 0, "n_batch": 2048,
               "n_ubatch": 512, "n_threads": 8, "flash_attn": -1, "avg_ts": 42}
        return _Run(code=1, output=_lines(row, dict(row, avg_ts=100), dict(row, n_depth=5, n_ubatch=256)) + "\n{")

    monkeypatch.setattr(tools, "_run", run)
    assert tools.screen(configs, "long") == {3: 42.0}
    assert any("1/4" in log for log in logs)


def test_预筛只使用支持指定激活精度的工具并按精度分组(tmp_path, monkeypatch):
    tools, params, _ = _make_tools(tmp_path, monkeypatch)
    configs = [dict(params, act_type=value, ubatch_size=size)
               for value in ("bf16", "f32") for size in (128, 256)]
    assert tools.screen_groups(configs, "chat") == []
    assert tools.fit(configs[0]) is None
    tools.options["llama-bench"].add("--act-type")
    assert tools.screen_groups(configs, "chat") == [[0, 1], [2, 3]]
    args, _ = tools._bench_args(configs[:2], "chat")
    assert args[args.index("--act-type") + 1] == "bf16"
    args = tool_runner._common_args(configs[2])
    assert args[args.index("--act-type") + 1] == "f32"
    assert "--act-type" not in tool_runner._common_args(dict(params, act_type="auto"))


def test_bench_does_not_expand_diagonal_pairs(tmp_path, monkeypatch):
    tools, params, _ = _make_tools(tmp_path, monkeypatch)
    configs = [dict(params, batch_size=512, ubatch_size=128),
               dict(params, batch_size=1024, ubatch_size=256)]
    assert tools.screen_groups(configs, "chat") == []
    configs.append(dict(params, batch_size=512, ubatch_size=256))
    groups = tools.screen_groups(configs, "chat")
    assert len(groups) == 1 and len(groups[0]) == 2


def test_batched_requires_both_loads_and_scores_generated_throughput(tmp_path, monkeypatch):
    tools, params, _ = _make_tools(tmp_path, monkeypatch, parallel=4)
    rows = [
        {"pp": 128, "tg": 64, "pl": 4, "n_kv": 768, "n_kv_max": 2048, "is_pp_shared": 0, "t": 2},
        {"pp": 448, "tg": 64, "pl": 4, "n_kv": 2048, "n_kv_max": 2048, "is_pp_shared": 0, "t": 3},
    ]

    def run(label, argv, timeout):
        assert argv[argv.index("-npp") + 1] == "128,448"
        assert argv[argv.index("-npl") + 1] == "4"
        assert argv[argv.index("--output-format") + 1] == "jsonl" and "-pps" not in argv
        return _Run(code=1, output=_lines(*rows), errors=_lines(dict(rows[0], t=1)))

    monkeypatch.setattr(tools, "_run", run)
    assert tools.screen([params], "parallel") == {0: 102.4}
    rows.pop()
    assert tools.screen([params], "parallel") == {}


def test_pressure_uses_only_loopback_and_ephemeral_key(tmp_path, monkeypatch):
    tools, params, _ = _make_tools(tmp_path, monkeypatch, parallel=4)
    monkeypatch.setenv("LLAMA_API_KEY", params["api_key"])
    monkeypatch.setenv("LLAMA_ARG_API_KEY_FILE", "日常服务密钥路径")
    assert not tools.can_pressure("http://127.0.0.1:8090@remote.test")
    assert not tools.can_pressure("http://remote.test:8090")
    assert not tools.can_pressure("http://127.0.0.1:8090/v1")

    def run(label, argv, timeout, *, env):
        assert label == "server-bench.py" and "http://127.0.0.1:8090" in argv
        assert argv[argv.index("--prompt_source") + 1] == "rng-256-256"
        assert env["LLAMA_ARG_N_PARALLEL"] == "4" and env["LLM_LAUNCHER_BENCH_KEY"] == "临时密钥"
        assert "临时密钥" not in argv and params["api_key"] not in env.values()
        assert argv[argv.index("--n_predict") + 1] == "32"
        return _Run(code=0, output=_lines({"requests": 16, "parallel": 4, "prompt_tokens": 4096,
                                          "generated_tokens": 512, "duration": 2, "tokens_per_second": 256}))

    monkeypatch.setattr(tools, "_run", run)
    assert tools.pressure("http://127.0.0.1:8090", api_key="临时密钥") == 256


def test_moe_calibration_is_bounded_and_reused(tmp_path, monkeypatch):
    tools, params, _ = _make_tools(tmp_path, monkeypatch, moe=True)
    assert tools.moe_cost() == 6
    recorded_budgets = []

    def run(label, argv, timeout, *, tree=False):
        if label == "llama-fit-params --fit-print":
            assert "--log-jsonl" in argv
            return _Run(code=0, output=_lines({"type": "fit_memory_breakdown", "data": {"unit": "MiB",
                              "rows": [{"kind": "device", "free": 8192, "self": 6144}]}}))
        assert tree and params["api_key"] not in argv
        assert argv[argv.index("--max-mib") + 1] == "1024"
        assert argv[argv.index("--reserve-mib") + 1] == "1024"
        budget = int(argv[argv.index("--max-calibrations") + 1])
        recorded_budgets.append(budget)
        output = Path(argv[argv.index("--out") + 1])
        assert output.is_relative_to(tmp_path / "data" / "moe-calibration")
        if budget:
            output.mkdir()
            for index in range(budget):
                for ext in (".json", ".trace", ".log"):
                    (output / f"run-{index}{ext}").touch()
        return _Run(code=0, output=_lines({"moe_cache_mib": 512, "moe_cache_cpu_share": 0.5,
                                         "fit_error": 0.03, "predicted_tps": 42.0}))

    monkeypatch.setattr(tools, "_run", run)
    assert tools.moe() == {"moe_cache_mib": 512, "moe_cache_cpu_share": 0.5}
    assert tools.moe_cost() == 0
    assert tools.moe()["moe_cache_mib"] == 512
    assert recorded_budgets == [6, 0]
    assert tools.info["moe_calibration_reused"]
    params["cache_type_v"] = "q8_0"
    assert tools.moe_cost() == 6


@pytest.mark.parametrize("cancelled", (False, True), ids=("timeout", "cancel"))
def test_interrupted_tool_reaps_tree_and_cleans_workdir(tmp_path, monkeypatch, cancelled):
    tools, _, _ = _make_tools(tmp_path, monkeypatch)
    now = 0.0
    stopped = Event()

    def advance(seconds):
        nonlocal now
        now += seconds
        if cancelled:
            tools.cancel.set()

    def wait(timeout):
        assert stopped.is_set()
        return -1

    process = SimpleNamespace(pid=123, poll=lambda: None, wait=wait)

    def spawn(_argv, *, stdout, stderr, **_kwargs):
        stdout.write(b'{"score": 42}\n')
        stderr.write(b"progress\n")
        return process

    monkeypatch.setattr(tool_runner, "time", SimpleNamespace(monotonic=lambda: now))
    monkeypatch.setattr(tools.cancel, "wait", advance)
    monkeypatch.setattr(tool_runner.subprocess, "Popen", spawn)
    if tool_runner.os.name == "nt":
        monkeypatch.setattr(tool_runner, "_windows_job", lambda proc: stopped.set)
    else:
        def kill_group(pid, _signal):
            assert pid == process.pid
            stopped.set()
        monkeypatch.setattr(tool_runner.os, "killpg", kill_group)

    if cancelled:
        with pytest.raises(InterruptedError):
            tools._run("模拟辅助工具", ["simulated-tool"], 0.2, tree=True)
    else:
        result = tools._run("模拟辅助工具", ["simulated-tool"], 0.2, tree=True)
        assert result.timeout is True
        assert result.output == '{"score": 42}\n'
        assert result.errors == "progress\n"
    assert stopped.is_set()
    assert not list(tools.data_dir.iterdir())


@pytest.mark.integration
@pytest.mark.skipif(sys.platform != "win32", reason="验证 Windows Job 回收实际派生进程")
def test_windows_cancels_tool_and_reaps_its_child(tmp_path, monkeypatch):
    tools, _, _ = _make_tools(tmp_path, monkeypatch)
    source = r"""
import socket
import subprocess
import sys

with socket.create_connection(("127.0.0.1", int(sys.argv[1])), timeout=15) as ready:
    if ready.recv(1) == b"+":
        child = subprocess.Popen([sys.executable, "-c", "from threading import Event; Event().wait(15)"])
        ready.sendall(f"{child.pid}\n".encode())
        ready.recv(1)
"""
    with ExitStack() as stack:
        listener = stack.enter_context(socket.create_server(("127.0.0.1", 0)))
        listener.settimeout(5)
        child = None

        def cancel_after_spawn(_seconds):
            nonlocal child
            connection, _ = listener.accept()
            stack.enter_context(connection)
            connection.settimeout(5)
            # 进入等待回调时，辅助进程已经加入 Job，再让它创建子进程。
            connection.sendall(b"+")
            with connection.makefile("rb") as ready:
                pid = int(ready.readline())
            # 只回收测试自己派生的进程。
            child = next(proc for proc in psutil.Process().children(recursive=True) if proc.pid == pid)
            tools.cancel.set()

        monkeypatch.setattr(tools.cancel, "wait", cancel_after_spawn)
        # 直接把解释器加入 Job，避免虚拟环境启动器先行派生真正的解释器。
        argv = [sys._base_executable, "-c", source, str(listener.getsockname()[1])]
        try:
            with pytest.raises(InterruptedError):
                tools._run("模拟辅助工具", argv, 15, tree=True)
            assert child is not None
            child.wait(timeout=5)
        finally:
            if child is not None and child.is_running():
                child.kill()
    assert not list(tools.data_dir.iterdir())


@pytest.mark.integration
def test_vendor_bench_uses_seeded_inputs_and_server_usage(monkeypatch, capsys):
    received = []

    class Server(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            received.append((self.path, self.headers["Authorization"], body))
            frames = [
                {"choices": [{"text": "首段"}]},
                {"choices": [{"text": ""}], "usage": {"prompt_tokens": 4, "completion_tokens": 3}},
            ]
            response = "".join(f"data: {json.dumps(frame)}\n\n" for frame in frames) + "data: [DONE]\n\n"
            self.send_response(200)
            self.end_headers()
            self.wfile.write(response.encode())

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Server) as http:
        thread = Thread(target=http.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        thread.start()
        monkeypatch.setenv("LLAMA_ARG_N_PARALLEL", "2")
        monkeypatch.setenv("LLM_LAUNCHER_BENCH_KEY", "temporary")
        try:
            server_bench.main(["--path_server", f"http://127.0.0.1:{http.server_port}", "--prompt_source", "rng-4-4",
                               "--n_prompts", "2", "--n_predict", "3", "--n_predict_min", "3",
                               "--seed_offset", "137", "--launcher-jsonl"])
        finally:
            http.shutdown()
            thread.join()
    row = json.loads(capsys.readouterr().out)
    assert row["requests"] == 2 and row["prompt_tokens"] == 8 and row["generated_tokens"] == 6
    assert row["tokens_per_second"] == pytest.approx(6 / row["duration"])
    data = sorted(received, key=lambda item: item[2]["seed"])
    assert [body["seed"] for _, _, body in data] == [413, 3413]
    assert all(path == "/v1/completions" and auth == "Bearer temporary" for path, auth, _ in data)
    assert all(body["max_tokens"] == 3 and not body["cache_prompt"] for _, _, body in data)

def test_同一层数估算读取设备自身开销而非整卡余量(tmp_path, monkeypatch):
    helper, params, _ = _make_tools(tmp_path, monkeypatch)
    rows = [{"kind": "device", "free": 15000, "self": 12210}]
    def run(label, argv, timeout):
        assert argv[argv.index("-ngl") + 1] == "23"
        assert argv[argv.index("-fit") + 1] == "off"
        return _Run(code=0, errors=_lines({"data": {"rows": rows}}))
    monkeypatch.setattr(helper, "_run", run)
    assert helper.memory_estimate(params) == 12210
    rows.append(dict(rows[0]))
    assert helper.memory_estimate(params) is None


def test_合并筛选遵守服务已固定的输入输出长度(tmp_path, monkeypatch):
    helper, params, _ = _make_tools(tmp_path, monkeypatch)
    helper.params["bench_load"] = (640, 96)
    commands = []

    def run(label, argv, timeout):
        commands.append(argv)
        return _Run(code=1)

    monkeypatch.setattr(helper, "_run", run)
    configs = [params, dict(params, ubatch_size=256)]
    for scenario, candidates, expected in (
        ("generate", configs, {"-p": "0", "-n": "96", "-d": "640"}),
        ("long", configs, {"-pg": "640,96"}),
        ("parallel", [dict(params, parallel=2)], {"-npp": "640", "-ntg": "96", "-npl": "2"}),
    ):
        commands.clear()
        helper.screen(candidates, scenario)
        assert len(commands) == 1
        argv = commands[0]
        assert {flag: argv[argv.index(flag) + 1] for flag in expected} == expected
