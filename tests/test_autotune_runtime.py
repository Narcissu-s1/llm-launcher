import io
import json
import threading
from types import SimpleNamespace

import pytest
import requests

from core.autotune import runtime
from core.autotune.runtime import TrialError, TrialServer


@pytest.fixture
def params(tmp_path, monkeypatch):
    monkeypatch.setattr(runtime, "_loopback_port", lambda: 45672)
    model = tmp_path / "测试模型.gguf"
    engine = tmp_path / "llama-server.exe"
    model.touch()
    engine.touch()
    return {
        "server_path": str(engine), "model_path": str(model), "context_size": 4096,
        "parallel": 2, "host": "0.0.0.0", "port": 8080, "tools": True,
        "api_key": "日常密钥", "cache_disk": str(tmp_path / "日常缓存"),
    }


class FakeProcess:
    pid = 321

    def __init__(self, log="", exited=False):
        self.stdout = io.StringIO(log)
        self.returncode = 1 if exited else None

    def poll(self):
        return self.returncode

    def terminate(self):
        self.returncode = -1

    def wait(self, timeout):
        return self.returncode


class FakeResponse:
    def __init__(self, *, payload=None, frames=(), status_code=200):
        self.status_code = status_code
        self.payload = payload
        self.frames = frames

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def json(self):
        return self.payload

    def iter_lines(self, chunk_size):
        for frame in self.frames:
            yield frame if isinstance(frame, bytes) else b"data: " + json.dumps(frame).encode()


def test_startup_isolates_command_and_retries_port_conflict(monkeypatch, params):
    server = TrialServer(params, threading.Event())
    processes = [FakeProcess("could not bind HTTP server socket", exited=True), FakeProcess()]
    calls = []
    monkeypatch.setenv("LLAMA_ARG_API_KEY", "来自环境的密钥")
    monkeypatch.setattr(runtime, "_loopback_port", iter((45671, 45672)).__next__)

    def spawn(command, **kwargs):
        calls.append(command)
        assert "日常密钥" not in command
        assert "--cache-disk" not in command
        assert "--tools" not in command
        assert "LLAMA_ARG_API_KEY" not in kwargs["env"]
        assert command[command.index("--host") + 1] == "127.0.0.1"
        assert command[command.index("-lv") + 1] == "4"
        assert "--api-key" not in command
        assert kwargs["env"]["LLAMA_API_KEY"] == server.api_key
        assert server.api_key != params["api_key"]
        return processes[len(calls) - 1]

    def health(_session, url, **kwargs):
        assert url in ("http://127.0.0.1:45672/health", "http://127.0.0.1:45672/props")
        assert kwargs["headers"]["Authorization"] is None
        assert kwargs["allow_redirects"] is False
        if url.endswith("/props"):
            return FakeResponse(status_code=401)
        return FakeResponse(payload={"status": "ok"})

    monkeypatch.setattr(runtime.subprocess, "Popen", spawn)
    monkeypatch.setattr(requests.Session, "get", health)
    monkeypatch.setattr(server, "_owns_port", lambda port: port == 45672)
    monkeypatch.setattr(server, "_json", lambda *_: {
        "model_path": params["model_path"], "model_alias": server._alias, "total_slots": 2,
        "default_generation_settings": {"n_ctx": 2048},
    })
    with server:
        assert server.per_lane_context == 2048
        assert len(calls) == 2
        with server._session() as session:
            assert session.trust_env is False
    assert all(process.stdout.closed for process in processes)
    assert processes[1].poll() == -1


@pytest.mark.parametrize("issue", ["身份", "槽位", "上下文"])
def test_invalid_props_releases_process(monkeypatch, params, issue):
    server = TrialServer(params, threading.Event())
    process = FakeProcess()
    props = {
        "model_path": params["model_path"], "model_alias": server._alias, "total_slots": 2,
        "default_generation_settings": {"n_ctx": 2048},
    }
    if issue == "身份":
        props["model_path"] = "其他.gguf"
    elif issue == "槽位":
        props["total_slots"] = 1
    else:
        props["default_generation_settings"]["n_ctx"] = 0
    monkeypatch.setattr(runtime.subprocess, "Popen", lambda *_args, **_kwargs: process)
    monkeypatch.setattr(requests.Session, "get", lambda *_args, **_kwargs: FakeResponse(payload={"status": "ok"}))
    monkeypatch.setattr(server, "_owns_port", lambda _: True)
    monkeypatch.setattr(server, "_json", lambda *_: props)
    with pytest.raises(TrialError) as caught:
        with server:
            pytest.fail("身份或容量异常的服务进入了请求阶段")
    assert caught.value.kind == "invalid"
    assert process.poll() == -1
    assert process.stdout.closed


def test_port_owner_is_checked_by_pid_when_available(monkeypatch, params):
    server = TrialServer(params, threading.Event())
    server._process = SimpleNamespace(pid=321)

    def process(pid):
        assert pid == 321
        return SimpleNamespace(net_connections=lambda kind: [
            SimpleNamespace(status=runtime.psutil.CONN_LISTEN, laddr=("127.0.0.1", 45672)),
        ])

    monkeypatch.setattr(runtime.psutil, "Process", process)
    assert server._owns_port(45672) is True
    assert server._owns_port(45673) is False

    def unavailable(_):
        raise RuntimeError("GetExtendedTcpTable failed")

    monkeypatch.setattr(runtime.psutil, "Process", unavailable)
    assert server._owns_port(45672) is None


def test_unauthenticated_props_must_be_denied(params):
    server = TrialServer(params, threading.Event())
    with pytest.raises(TrialError) as caught:
        server._validate_auth(SimpleNamespace(get=lambda *_args, **_kwargs: FakeResponse()))
    assert caught.value.kind == "invalid"


def test_startup_oom_is_classified_without_logging_sensitive_data(monkeypatch, params):
    process = FakeProcess("CUDA out of memory: 保密信息", exited=True)
    monkeypatch.setattr(runtime.subprocess, "Popen", lambda *_args, **_kwargs: process)
    with pytest.raises(TrialError) as caught:
        with TrialServer(params, threading.Event()):
            pytest.fail("启动失败后仍进入上下文")
    assert caught.value.kind == "oom"
    assert "保密信息" not in str(caught.value)
    assert process.stdout.closed


def test_startup_timeout_and_cancel_both_cleanup(monkeypatch, params):
    process = FakeProcess()
    monkeypatch.setattr(runtime, "_START_TIMEOUT", 0)
    monkeypatch.setattr(runtime.subprocess, "Popen", lambda *_args, **_kwargs: process)
    with pytest.raises(TrialError) as caught:
        with TrialServer(params, threading.Event()):
            pytest.fail("加载超时后仍进入上下文")
    assert caught.value.kind == "timeout"
    assert process.poll() == -1

    process = FakeProcess()
    cancel = threading.Event()
    monkeypatch.setattr(runtime, "_START_TIMEOUT", 1)
    monkeypatch.setattr(cancel, "wait", lambda _: True)
    monkeypatch.setattr(runtime.subprocess, "Popen", lambda *_args, **_kwargs: process)

    def cancel_loading(*_args, **_kwargs):
        cancel.set()
        return FakeResponse(payload={"status": "loading"})

    monkeypatch.setattr(requests.Session, "get", cancel_loading)
    with pytest.raises(InterruptedError):
        with TrialServer(params, cancel):
            pytest.fail("取消后仍进入上下文")
    assert process.poll() == -1
    assert process.stdout.closed


def response_timings(prompt=48, generated=14, cached=0, tps=30.0):
    return {"prompt_n": prompt, "predicted_n": generated, "cache_n": cached, "predicted_per_second": tps}


def chat_chunk(delta=None, finish=None):
    return {"choices": [{"delta": delta or {}, "finish_reason": finish}]}


def bind_stream(server, frames):
    server._process = FakeProcess()
    return SimpleNamespace(post=lambda *_args, **_kwargs: FakeResponse(frames=frames))


def test_chat_stream_measures_visible_text_after_reasoning_and_empty_events(params):
    server = TrialServer(params, threading.Event())
    session = bind_stream(server, (
        b": keep-alive", chat_chunk({"role": "assistant"}), chat_chunk({"reasoning_content": "思考"}),
        chat_chunk({"content": ""}), chat_chunk({"content": "回答"}), chat_chunk(finish="stop"),
        {"choices": [], "timings": {
            **response_timings(prompt=40, cached=8), "draft_n": 16, "draft_n_accepted": 12,
        }},
        b"data: [DONE]",
    ))
    result = server._read_stream(session, "/v1/chat/completions", {"cache_prompt": True},
                                 chat=True, expected_prompt=48)
    assert result["first_ms"] > result["reasoning_first_ms"] >= 0
    assert result["elapsed_ms"] >= result["first_ms"]
    assert result["generated_n"] == 14
    assert result["cache_n"] == 8
    assert result["acceptance"] == 0.75
    assert "回答" not in str(result)


@pytest.mark.parametrize(
    "frames",
    (
        (chat_chunk({"reasoning": "只有推理"}), chat_chunk(finish="stop"), {"timings": response_timings()}),
        (chat_chunk({"content": "输出"}), chat_chunk(finish="length"), {"timings": response_timings()}),
        (chat_chunk({"content": "输出"}), chat_chunk(finish="stop")),
        (chat_chunk({"content": "输出"}), {"timings": response_timings()}),
        (chat_chunk({"content": "输出"}), chat_chunk(finish="stop"), {"timings": response_timings(prompt=47)}),
    ),
)
def test_chat_invalid_results_are_rejected(params, frames):
    server = TrialServer(params, threading.Event())
    session = bind_stream(server, frames)
    with pytest.raises(TrialError) as caught:
        server._read_stream(session, "/v1/chat/completions", {}, chat=True, expected_prompt=48)
    assert caught.value.kind == "invalid"


def test_native_rejects_truncated_or_wrong_length_accepts_one_token_primer(params):
    server = TrialServer(params, threading.Event())
    final = {"stop": True, "timings": response_timings(generated=1, tps=0.0)}
    session = bind_stream(server, ({"content": "输出"}, final))
    result = server._read_stream(session, "/completion", {}, chat=False, expected_prompt=48, fixed=1)
    assert result["generated_n"] == 1
    for frames, count in (((final,), 2), (({**final, "truncated": True},), 1)):
        with pytest.raises(TrialError) as caught:
            server._read_stream(bind_stream(server, frames), "/completion", {},
                                chat=False, expected_prompt=48, fixed=count)
        assert caught.value.kind == "invalid"


def test_request_timeout(params):
    server = TrialServer(params, threading.Event())
    server._process = FakeProcess()

    def timeout(*_args, **_kwargs):
        raise requests.Timeout

    with pytest.raises(TrialError) as caught:
        server._read_stream(SimpleNamespace(post=timeout), "/completion", {},
                            chat=False, expected_prompt=48, fixed=1)
    assert caught.value.kind == "timeout"


def test_running_request_is_cancelled_by_stopping_trial_process(params):
    cancel = threading.Event()
    server = TrialServer(params, cancel)
    stopped = threading.Event()

    class BlockingProcess(FakeProcess):
        def terminate(self):
            super().terminate()
            stopped.set()

    process = BlockingProcess()
    server._process = process
    watcher = threading.Thread(target=server._watch_cancel)
    watcher.start()

    def blocked(*_args, **_kwargs):
        cancel.set()
        assert stopped.wait(timeout=2)
        assert process.poll() == -1
        raise requests.ConnectionError

    try:
        with pytest.raises(InterruptedError):
            server._read_stream(SimpleNamespace(post=blocked), "/completion", {},
                                chat=False, expected_prompt=48, fixed=1)
    finally:
        server.__exit__()
        watcher.join(timeout=1)
    assert process.stdout.closed


@pytest.mark.parametrize("overlap", [False, True])
def test_capacity_probe_checks_all_lanes_are_active(monkeypatch, params, overlap):
    server = TrialServer(params, threading.Event())
    server._process = FakeProcess()
    server.per_lane_context = 2048
    monkeypatch.setattr(server, "_corpus_tokens", lambda _, sample, lane, size, text: [sample + lane] * size)
    concurrently_active = threading.Barrier(2, timeout=2)
    seen = {}

    def measure(_session, tokens, output, sample, lane, *, cache):
        assert not cache
        concurrently_active.wait()
        seen[lane] = (tokens[0], len(tokens), output)
        return {
            "prompt_n": len(tokens), "generated_n": output, "cache_n": 0,
            "requested_prompt_n": len(tokens), "first_ms": 2.0, "elapsed_ms": 15.0, "slot_id": lane,
            "tps": 20.0,
            "_decode_started": 10 if overlap else 10 + lane * 2,
            "_decode_finished": 11 if overlap else 11 + lane * 2,
        }

    monkeypatch.setattr(server, "_native", measure)
    if not overlap:
        with pytest.raises(TrialError, match="未观测到全部槽位同时达到"):
            server.measure("chat", 70, capacity=2048)
        return
    result = server.measure("chat", 70, capacity=2048)
    assert seen == {0: (70, 2030, 16), 1: (71, 2030, 16)}
    assert result["lanes"] == 2
    assert result["verified_tokens_per_lane"] == 2046
    assert result["tps"] == pytest.approx(32000 / result["elapsed_ms"])


def test_effective_uses_target_context_and_sanitized_loading_evidence(params):
    server = TrialServer(params, threading.Event())
    server._read_logs(io.StringIO(
        "loading model sensitive-name.gguf\n"
        "0.00.993.788 I llama_prepare_model_devices: using device CUDA0 (GPU) (0000:01:00.0) - 15172 MiB free\n"
        "llama_prepare_model_devices: using device Vulkan0 (GPU) (0000:02:00.0) - 5120 MiB free\n"
        "load_tensors: offloaded 41/53 layers to GPU\n"
        "llama_context: n_ctx = 8192\n"
        "llama_context: flash_attn = auto\n"
        "llama_context: kv_unified = true\n"
        "resolve_fused_ops: Flash Attention enabled\n"
        "load_tensors: offloaded 8/8 layers to GPU\n"
        "llama_context: n_ctx = 2048\n"
        "llama_context: flash_attn = disabled\n"
        "llama_context: kv_unified = false\n"
        "init: initializing, n_slots = 4, n_ctx_slot = 8192, kv_unified = 'true'\n"
        "common_speculative_impl_draft_dflash: adding speculative implementation 'draft-dflash2'\n"
        "common_speculative_impl_draft_dflash: - n_max=3, n_min=0, p_min=0.00\n"
        "init: speculative decoding context initialized\n"
        "load_model: prompt cache is enabled, size limit: 512 MiB\n"
    ))
    assert server.effective == {
        "offloaded": 41, "total_layers": 53, "total_context": 8192, "flash_attn": True,
        "kv_unified": True, "spec_type": "draft-dflash2", "cache_ram": 512,
        "spec_draft_n_max": 3, "spec_draft_n_min": 0, "spec_draft_p_min": 0.0,
        "gpu_pci": ["0000:01:00.0"], "unmapped_gpu": True,
    }


def running_workload(monkeypatch, params, *, context=2048, **workload):
    server = TrialServer({
        **params, "_workload": {"lanes": 2, "capacity": 1200, **workload},
    }, threading.Event())
    server._process = FakeProcess()
    server.per_lane_context = context
    monkeypatch.setattr(server, "_corpus_tokens", lambda _, sample, lane, size, text: [sample, lane] * (size // 2)
                        + [sample] * (size % 2))
    return server


def native_measurement(tokens, output, slot, *, tps=20.0, hits=0):
    return {
        "requested_prompt_n": len(tokens), "prompt_n": len(tokens) - hits,
        "generated_n": output, "cache_n": hits, "slot_id": slot,
        "tps": tps, "first_ms": 3.0, "elapsed_ms": 5.0,
        "_decode_started": 10, "_decode_finished": 11,
    }


@pytest.mark.parametrize("scenario", ("generate", "parallel"))
def test_fixed_load_ignores_extra_slots_and_reports_all_throughput(monkeypatch, params, scenario):
    server = running_workload(monkeypatch, {**params, "parallel": 4}, input_tokens=640, output_tokens=512)
    seen = {}

    def run(_session, tokens, output, sample, lane, *, cache):
        assert cache is False
        seen[lane] = (len(tokens), output)
        return native_measurement(tokens, output, lane, tps=(20.0, 40.0)[lane])

    monkeypatch.setattr(server, "_native", run)
    result = server.measure(scenario, 19)
    assert seen == {0: (640, 512), 1: (640, 512)}
    assert result["slowest_tps"] == 20.0
    assert result["total_tps"] == pytest.approx(1024000 / result["elapsed_ms"])
    assert result["tps"] == (30.0 if scenario == "generate" else result["total_tps"])


def test_lacks_context_to_fit_exact_target_does_not_shorten_it(monkeypatch, params):
    server = running_workload(monkeypatch, params, context=1024, capacity=1024, input_tokens=512, output_tokens=512)
    monkeypatch.setattr(server, "_native", lambda *_args, **_kwargs: pytest.fail("构造了缩短的目标请求"))
    with pytest.raises(TrialError, match="固定输入和输出"):
        server.measure("generate", 1)


def test_single_lane_parallel_uses_wall_time_and_generate_uses_server_rate(monkeypatch, params):
    server = running_workload(monkeypatch, params, lanes=1)
    monkeypatch.setattr(server, "_native", lambda session, tokens, output, sample, lane, cache:
                        native_measurement(tokens, output, lane))
    generate = server.measure("generate", 1)
    assert (generate["requested_prompt_n"], generate["generated_n"]) == (512, 512)
    assert generate["tps"] == 20.0
    parallel = server.measure("parallel", 1)
    assert parallel["tps"] == parallel["total_tps"] == parallel["generated_n"] * 1000 / parallel["elapsed_ms"]
    assert parallel["slowest_tps"] == 20.0


def test_shared_cache_probes_required_lanes_with_actual_pool_limit(monkeypatch, params):
    server = running_workload(monkeypatch, {**params, "parallel": 4}, capacity=2048)
    server.effective.update(kv_unified=True, total_context=4096)
    monkeypatch.setattr(server, "_native", lambda session, tokens, output, sample, lane, cache:
                        native_measurement(tokens, output, lane))
    result = server.measure("generate", 101, capacity=2048)
    assert result["lanes"] == 2
    assert result["verified_tokens_per_lane"] == 2046
    server.effective["total_context"] = 4095
    with pytest.raises(TrialError, match="共享 KV 池容量不足"):
        server.measure("generate", 101, capacity=2048)


@pytest.mark.parametrize("mode", ("cache_prompt", "cache_ram"))
def test_cache_comparison_leaves_default_in_control_and_measures_revisit(monkeypatch, params, mode):
    server = running_workload(
        monkeypatch, {**params, "cache_prompt": False}, lanes=1, cache_test=mode,
        cache_sessions=3, input_tokens=80, output_tokens=64,
    )
    requests_seen = []

    def stream(_session, path, body, *, chat, expected_prompt, fixed):
        assert path == "/completion"
        assert "cache_prompt" not in body
        requests_seen.append(body)
        assert expected_prompt == 80
        assert body["n_predict"] == fixed
        slot = body["id_slot"]
        return native_measurement(body["prompt"], fixed, slot if slot >= 0 else 0, hits=0)

    monkeypatch.setattr(server, "_read_stream", stream)
    row = server.measure("generate", 2)
    assert row["cache_n"] == row["same_slot_cache_n"] == 0
    assert row["cold_first_ms"] == 3.0
    assert row["revisit_generated_n"] == 64
    assert row["tps"] == row["revisit_tps"] == 20.0
    assert row["elapsed_ms"] >= row["preparation_elapsed_ms"] > 0
    assert row["generated_n"] == 64 + row["preparation_generated_n"]
    assert requests_seen[0]["prompt"][:60] == requests_seen[-1]["prompt"][:60]
    assert requests_seen[0]["prompt"][60:] != requests_seen[-1]["prompt"][60:]
    if mode == "cache_ram":
        assert row["preparation_request_count"] == 4
        assert [body["id_slot"] for body in requests_seen] == [0, 0, -1, -1, -1]
        assert requests_seen[1]["prompt"] == requests_seen[-1]["prompt"]
        assert requests_seen[2]["prompt"] != requests_seen[3]["prompt"]
    else:
        assert row["preparation_request_count"] == 1
        assert [body["id_slot"] for body in requests_seen] == [0, 0]


def test_chat_cache_keeps_visible_chat_timing_and_measures_full_preparation(monkeypatch, params):
    server = running_workload(monkeypatch, params, lanes=1, cache_test="cache_prompt")
    monkeypatch.setattr(server, "_native", lambda session, tokens, output, sample, lane, cache:
                        native_measurement(tokens, output, lane))
    monkeypatch.setattr(server, "_chat", lambda *_: {
        "first_ms": 40.0, "reasoning_first_ms": 12.0, "elapsed_ms": 60.0, "generated_n": 12, "tps": 20.0,
    })
    row = server.measure("chat", 10)
    assert row["first_ms"] == 40.0
    assert row["reasoning_first_ms"] == 12.0
    assert row["revisit_first_ms"] == 3.0
    assert row["max_lane_elapsed_ms"] == 60.0
