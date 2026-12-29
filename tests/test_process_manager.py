"""ProcessSupervisor 的进程状态和命令行测试。"""

from threading import Event, Thread
from unittest.mock import MagicMock, patch

import pytest

from core.events import EVENT_STATUS_CHANGED
from core.process_manager import ProcessStatus, ProcessSupervisor


@pytest.fixture
def process(bus):
    events = []
    bus.on(EVENT_STATUS_CHANGED, lambda **data: events.append(data))
    return ProcessSupervisor(bus), events


def test_启动发出starting并报告未就绪就退出的进程(process, bus):
    supervisor, events = process
    assert supervisor.status() == ProcessStatus.STOPPED
    child = MagicMock(pid=12345, stdout=[])
    child.poll.return_value = 17

    with (
        patch("subprocess.Popen", return_value=child),
        patch("socket.socket") as socket,
    ):
        socket.return_value.connect_ex.return_value = 1
        assert supervisor.start({"model_path": "test.gguf"}) == 12345
        supervisor._poll_thread.join(timeout=2)
        assert not supervisor._poll_thread.is_alive()
    bus.flush()

    assert [event["status"] for event in events] == ["starting", "crashed"]
    assert events[-1]["exit_code"] == 17
    assert supervisor.status() == ProcessStatus.CRASHED


def test_stop终止进程():
    supervisor = ProcessSupervisor(MagicMock())
    supervisor._pid = 12345
    supervisor._status = ProcessStatus.RUNNING
    child = MagicMock()

    with patch("psutil.Process", return_value=child):
        assert supervisor.stop()

    child.terminate.assert_called_once()
    child.wait.assert_called_once()
    assert supervisor.status() == ProcessStatus.STOPPED


def test_就绪日志无需等待下一轮进程轮询(process, bus):
    supervisor, _ = process
    waiting, send_line, ready, close = Event(), Event(), Event(), Event()

    def stdout():
        waiting.set()
        send_line.wait(2)
        yield "main: server is listening on http://127.0.0.1:8080"
        close.wait(2)

    supervisor._POLL_INTERVAL = 10
    supervisor._status = ProcessStatus.STARTING
    supervisor._process = MagicMock(stdout=stdout())
    supervisor._process.poll.return_value = None
    bus.on(EVENT_STATUS_CHANGED, lambda status, **_: ready.set() if status == "running" else None)
    thread = Thread(target=supervisor._poll_loop)
    thread.start()
    try:
        assert waiting.wait(1)
        send_line.set()
        assert ready.wait(1)
        assert supervisor.status() == ProcessStatus.RUNNING
        supervisor._process.poll.assert_not_called()
    finally:
        supervisor._poll_stop.set()
        close.set()
        thread.join(2)
    assert not thread.is_alive()


def test_新版日志就绪后进程消失时报告崩溃并保留日志(process, bus):
    supervisor, events = process
    supervisor._pid = 99999
    supervisor._status = ProcessStatus.STARTING
    line = "0.00.102 I srv llama_server: listening on http://127.0.0.1:8080"
    supervisor._handle_log_line(line)
    assert supervisor.status() == ProcessStatus.RUNNING

    with patch("psutil.pid_exists", return_value=False):
        supervisor._check_process()
    bus.flush()

    assert supervisor.status() == ProcessStatus.CRASHED
    assert [event["status"] for event in events] == ["running", "crashed"]
    assert events[-1]["exit_code"] == -1
    assert events[-1]["last_logs"] == [line]


def test_嵌入服务保留模型路径与别名并传入池化模式():
    model_path = "D:/模型目录/embedding gemma.gguf"
    cmd = ProcessSupervisor._build_command({
        "model_path": model_path,
        "alias": "embedding gemma2",
        "embeddings": True,
        "pooling": "none",
    })
    assert cmd[cmd.index("-m") + 1] == model_path
    assert cmd[cmd.index("--alias") + 1] == "embedding gemma2"
    assert cmd.count("--embeddings") == 1
    assert cmd[cmd.index("--pooling") + 1] == "none"


@pytest.mark.parametrize("settings", [
    pytest.param({}, id="省略设置"),
    pytest.param({
        "alias": "", "embeddings": False, "pooling": "auto", "load_mode": "auto", "act_type": "auto",
        "n_gpu_layers": "auto", "n_cpu_moe": 0, "spec_draft_model": None,
        "temp": 0.8, "top_p": 0.95, "repeat_penalty": 1.0, "timeout": 3600,
    }, id="显式默认设置"),
])
def test_默认参数不额外传入命令(settings):
    cmd = ProcessSupervisor._build_command({"model_path": "test.gguf", **settings})
    assert {
        "--alias", "--embeddings", "--pooling", "--load-mode", "--n-gpu-layers", "--act-type",
        "--n-cpu-moe", "-md", "-ctk", "-fa", "--cache-ram", "--temp",
        "--presence-penalty", "--frequency-penalty", "--api-key",
        "--top-p", "--repeat-penalty", "--timeout",
        "--chat-template-file", "--reasoning", "--no-mmproj", "--no-mmproj-offload",
    }.isdisjoint(cmd)


@pytest.mark.parametrize(("settings", "flags"), [
    pytest.param(
        {"cache_type_k": "q8_0", "flash_attn": True, "cache_ram": 8192},
        {"-ctk": "q8_0", "-fa": "on", "--cache-ram": "8192"}, id="KV与旧闪存布尔值",
    ),
    pytest.param(
        {"temp": 0.7, "top_k": 20, "presence_penalty": 0.3, "frequency_penalty": 0.4},
        {"--temp": "0.7", "--top-k": "20", "--presence-penalty": "0.3",
         "--frequency-penalty": "0.4"}, id="采样",
    ),
    pytest.param(
        {"temp": 0.6, "top_p": 0.9, "repeat_penalty": 1.1},
        {"--temp": "0.6", "--top-p": "0.9", "--repeat-penalty": "1.1"}, id="启动器默认采样",
    ),
    pytest.param(
        {"load_mode": "mmap+mlock", "n_gpu_layers": 20, "n_cpu_moe": 4},
        {"--load-mode": "mmap+mlock", "--n-gpu-layers": "20", "--n-cpu-moe": "4"},
        id="模型加载",
    ),
    pytest.param({"api_key": "my-secret-key"}, {"--api-key": "my-secret-key"}, id="认证"),
    pytest.param({"spec_draft_model": "draft.gguf"}, {"-md": "draft.gguf"}, id="草稿模型"),
    pytest.param({"timeout": 0}, {"--timeout": "0"}, id="无超时"),
])
def test_非默认参数映射到命令(settings, flags):
    cmd = ProcessSupervisor._build_command({"model_path": "test.gguf", **settings})
    for flag, value in flags.items():
        assert cmd[cmd.index(flag) + 1] == value


def test_聊天模板推理和多模态选项映射到命令():
    cmd = ProcessSupervisor._build_command({
        "model_path": "test.gguf",
        "chat_template_file": r"D:\templates\chat.jinja",
        "jinja": False,
        "reasoning": "on",
        "reasoning_format": "deepseek",
        "mmproj_auto": False,
        "mmproj_offload": False,
    })
    assert cmd[cmd.index("--chat-template-file") + 1] == "D:/templates/chat.jinja"
    assert cmd[cmd.index("--reasoning") + 1] == "on"
    assert cmd[cmd.index("--reasoning-format") + 1] == "deepseek"
    assert {"--no-jinja", "--no-mmproj", "--no-mmproj-offload"}.issubset(cmd)
    assert "-rea" not in cmd


@pytest.mark.parametrize(("value", "flag"), [(True, "--kv-unified"), (False, "--no-kv-unified")])
def test_统一KV明确传递开关(value, flag):
    cmd = ProcessSupervisor._build_command({"model_path": "test.gguf", "kv_unified": value})
    assert flag in cmd
