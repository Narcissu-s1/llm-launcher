# core/process_manager.py
"""llama-server 进程生命周期管理：启动、停止、存活检测"""

import atexit
import logging
import os
import socket
import subprocess
import threading
import time
from collections import deque
from enum import Enum
from queue import Queue, Empty

import psutil

from core.events import EventBus, EVENT_STATUS_CHANGED, EVENT_LOG_LINE
from core.server_readiness import is_server_ready_log

logger = logging.getLogger(__name__)


class ProcessStatus(str, Enum):
    """进程状态枚举"""
    STOPPED = "stopped"
    STARTING = "starting"
    RUNNING = "running"
    CRASHED = "crashed"


class ProcessError(Exception):
    """进程操作异常基类"""
    pass


class PortInUseError(ProcessError):
    """端口被占用异常"""
    def __init__(self, port: int):
        self.port = port
        super().__init__(f"端口 {port} 已被占用，请更换端口")


class ProcessSupervisor:
    """llama-server 进程生命周期管理器"""

    _LOG_BUFFER_SIZE = 50      # 崩溃诊断保留的日志行数
    _POLL_INTERVAL = 1.0       # 轮询间隔（秒）
    _STOP_GRACE_PERIOD = 3     # SIGTERM 优雅终止等待时间

    def __init__(self, event_bus: EventBus):
        """初始化进程管理器

        Args:
            event_bus: 事件总线，用于通知 UI 状态变化
        """
        self._event_bus = event_bus
        self._pid: int | None = None
        self._status = ProcessStatus.STOPPED
        self._process: subprocess.Popen | None = None
        self._running_params: dict = {}
        self._poll_thread: threading.Thread | None = None
        self._poll_stop = threading.Event()
        self._last_logs: deque[str] = deque(maxlen=self._LOG_BUFFER_SIZE)
        atexit.register(self._force_kill_on_exit)

    def status(self) -> ProcessStatus:
        """获取当前进程状态"""
        return self._status

    @property
    def pid(self) -> int | None:
        """获取当前管理的 PID"""
        return self._pid

    @property
    def running_params(self) -> dict | None:
        """仅返回本启动器实际启动时的参数，供调优结束后恢复。"""
        return self._running_params.copy() if self._pid and self._running_params else None

    def start(self, params: dict) -> int:
        """启动 llama-server 进程

        Args:
            params: 参数字典，包含 model_path, port, host 等

        Returns:
            子进程 PID

        Raises:
            ProcessError: 服务器已在运行
            PortInUseError: 端口被占用
            ProcessError: 启动失败（文件不存在、权限不足等）
        """
        if self._status in (ProcessStatus.STARTING, ProcessStatus.RUNNING):
            raise ProcessError("服务器已在运行中，请先停止")

        port = params.get("port", 8080)
        self._check_port(port)

        cmd = self._build_command(params)
        display = ["******" if i and cmd[i - 1] == "--api-key" else arg
                   for i, arg in enumerate(cmd)]
        logger.info("启动命令: %s", " ".join(display))
        self._event_bus.emit(EVENT_LOG_LINE, line=">>> 启动命令:")
        for arg in display:
            self._event_bus.emit(EVENT_LOG_LINE, line=f"    {arg}")

        creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        try:
            self._process = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                creationflags=creationflags,
            )
        except FileNotFoundError:
            raise ProcessError(
                f"找不到 {params.get('server_path', 'llama-server')}，"
                f"请确认 llama.cpp 已安装且路径正确"
            )
        except PermissionError:
            raise ProcessError("没有权限执行 llama-server.exe，请检查文件权限")

        self._pid = self._process.pid
        self._running_params = params.copy()
        self._set_status(ProcessStatus.STARTING)
        self._last_logs.clear()

        self._poll_stop.clear()
        self._poll_thread = threading.Thread(target=self._poll_loop, daemon=True)
        self._poll_thread.start()

        return self._pid

    def stop(self) -> bool:
        """停止 llama-server 进程

        优雅终止（SIGTERM）→ 等待 → 强杀（SIGKILL）
        """
        if self._pid is None:
            return True

        # 优先使用原进程句柄。未能停止时继续跟踪，禁止调优器叠加加载模型。
        try:
            proc = self._process or psutil.Process(self._pid)
            if self._process is None or proc.poll() is None:
                proc.terminate()
                self._poll_stop.set()
                try:
                    proc.wait(timeout=self._STOP_GRACE_PERIOD)
                except (psutil.TimeoutExpired, subprocess.TimeoutExpired):
                    proc.kill()
                    proc.wait(timeout=2)
        except (psutil.NoSuchProcess, ProcessLookupError):
            pass
        except (psutil.Error, OSError, subprocess.TimeoutExpired):
            if self._process is None or self._process.poll() is None:
                self._poll_stop.clear()
                logger.warning("无法确认服务已退出，保留原进程状态")
                return False
        self._poll_stop.set()
        if self._poll_thread and self._poll_thread is not threading.current_thread():
            self._poll_thread.join(timeout=2)
        self._pid = None
        self._running_params = {}
        self._process = None
        self._set_status(ProcessStatus.STOPPED)
        return True

    def _force_kill_on_exit(self) -> None:
        """atexit 回调：Python 退出时强杀子进程，防止孤儿进程占用端口"""
        if self._process is not None:
            try:
                self._process.kill()
            except Exception:
                pass

    def _check_port(self, port: int) -> None:
        """检查端口是否可用（socket bind 探测）

        Args:
            port: 要检查的端口号

        Raises:
            PortInUseError: 端口已被占用
        """
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(0.5)
        try:
            result = sock.connect_ex(("127.0.0.1", port))
            if result == 0:
                raise PortInUseError(port)
        finally:
            sock.close()

    @staticmethod
    def _build_command(params: dict) -> list[str]:
        """根据参数构建 llama-server 命令行

        Windows 下路径中的反斜杠 + 中文字符在 subprocess 传参时可能被错误转码，
        统一转为正斜杠格式以兼容。
        """
        from pathlib import Path

        def _safe_path(p: str) -> str:
            """将路径转为正斜杠格式，避免 Windows 编码问题"""
            if not p:
                return p
            return Path(p).as_posix()

        server_path = _safe_path(params.get("server_path", "llama-server"))
        router_mode = params.get("router_mode", False)

        cmd = [server_path]

        if router_mode:
            # 路由模式：用 --models-dir 替代 -m，服务器自动扫描目录中的 GGUF
            models_dir = _safe_path(params.get("models_dir", ""))
            if models_dir:
                cmd.extend(["--models-dir", models_dir])
        else:
            # 单模型模式
            model_path = _safe_path(params["model_path"])
            cmd.extend(["-m", model_path])
            mmproj = params.get("mmproj_path", "")
            if mmproj and os.path.isfile(mmproj):
                cmd.extend(["--mmproj", _safe_path(mmproj)])

        cmd.extend([
            "--host", str(params.get("host", "127.0.0.1")),
            "--port", str(params.get("port", 8080)),
            "-c", str(params.get("context_size", 4096)),
            "-np", str(params.get("parallel", 1)),
        ])
        if params.get("alias"):
            cmd.extend(["--alias", params["alias"]])
        if params.get("embeddings", False):
            cmd.append("--embeddings")
        pooling = params.get("pooling", "auto")
        if pooling not in (None, "", "auto"):
            cmd.extend(["--pooling", pooling])
        n_gpu_layers = params.get("n_gpu_layers", "auto")
        if n_gpu_layers not in (None, "", "auto"):
            cmd.extend(["--n-gpu-layers", str(n_gpu_layers)])
        load_mode = params.get("load_mode", "auto")
        if load_mode not in (None, "", "auto"):
            cmd.extend(["--load-mode", str(load_mode)])
        act_type = params.get("act_type", "auto")
        if act_type not in (None, "", "auto"):
            cmd.extend(["--act-type", act_type])

        # Phase 2 - KV Cache 与显存
        if params.get("cache_type_k", "f16") != "f16":
            cmd.extend(["-ctk", params["cache_type_k"]])
        if params.get("cache_type_v", "f16") != "f16":
            cmd.extend(["-ctv", params["cache_type_v"]])
        if params.get("kv_unified") is not None:
            cmd.append("--kv-unified" if params["kv_unified"] else "--no-kv-unified")
        preempt = params.get("kv_unified_preempt")
        if params.get("kv_unified") and preempt is not None:
            cmd.append("--kv-unified-preempt" if preempt else "--no-kv-unified-preempt")
        kv_offload = params.get("no_kv_offload")
        if kv_offload is not None:
            cmd.append("--no-kv-offload" if kv_offload else "--kv-offload")
        fa = params.get("flash_attn", "auto")
        if isinstance(fa, bool):
            fa = "on" if fa else "off"
        if fa != "auto":
            cmd.extend(["-fa", str(fa)])
        cache_prompt = params.get("cache_prompt")
        if cache_prompt is not None:
            cmd.append("--cache-prompt" if cache_prompt else "--no-cache-prompt")
        if not params.get("cache_idle_slots", True):
            cmd.append("--no-cache-idle-slots")
        if params.get("cache_ram") is not None:
            cmd.extend(["--cache-ram", str(params["cache_ram"])])

        if params.get("cache_disk") and params.get("cache_ram") != 0:
            cmd.extend(["--cache-disk", _safe_path(params["cache_disk"])])

        # Phase 2 - 推理速度
        if params.get("threads", -1) != -1:
            cmd.extend(["-t", str(params["threads"])])
        if params.get("threads_batch", -1) != -1:
            cmd.extend(["-tb", str(params["threads_batch"])])
        if params.get("batch_size", 2048) != 2048:
            cmd.extend(["-b", str(params["batch_size"])])
        if params.get("ubatch_size", 512) != 512:
            cmd.extend(["-ub", str(params["ubatch_size"])])
        if params.get("threads_http", -1) != -1:
            cmd.extend(["--threads-http", str(params["threads_http"])])
        if params.get("n_cpu_moe", 0) != 0:
            cmd.extend(["--n-cpu-moe", str(params["n_cpu_moe"])])
        if params.get("moe_cache_fit", False):
            cmd.append("--moe-cache-fit")
        if params.get("moe_cache_mib") is not None:
            cmd.extend(["--moe-cache-mib", str(params["moe_cache_mib"])])
        if params.get("moe_cache_cpu_share") is not None:
            cmd.extend(["--moe-cache-cpu-share", str(params["moe_cache_cpu_share"])])
        if params.get("no_warmup", False):
            cmd.append("--no-warmup")
        if not params.get("jinja", True):
            cmd.append("--no-jinja")
        chat_template_file = params.get("chat_template_file", "")
        if chat_template_file:
            cmd.extend(["--chat-template-file", _safe_path(chat_template_file)])
        if params.get("context_shift", False):
            cmd.append("--context-shift")
        if params.get("keep", 0) != 0:
            cmd.extend(["--keep", str(params["keep"])])
        if params.get("poll") is not None and params["poll"] != 50:
            cmd.extend(["--poll", str(params["poll"])])

        # Phase 2 - 采样参数
        if "temp" in params and abs(params["temp"] - 0.80) > 0.001:
            cmd.extend(["--temp", str(params["temp"])])
        if params.get("top_k", 40) != 40:
            cmd.extend(["--top-k", str(params["top_k"])])
        if "top_p" in params and abs(params["top_p"] - 0.95) > 0.001:
            cmd.extend(["--top-p", str(params["top_p"])])
        if abs(params.get("min_p", 0.05) - 0.05) > 0.001:
            cmd.extend(["--min-p", str(params["min_p"])])
        if "repeat_penalty" in params and abs(params["repeat_penalty"] - 1.00) > 0.001:
            cmd.extend(["--repeat-penalty", str(params["repeat_penalty"])])
        if abs(params.get("presence_penalty", 0.0)) > 0.001:
            cmd.extend(["--presence-penalty", str(params["presence_penalty"])])
        if abs(params.get("frequency_penalty", 0.0)) > 0.001:
            cmd.extend(["--frequency-penalty", str(params["frequency_penalty"])])
        if params.get("seed", -1) != -1:
            cmd.extend(["-s", str(params["seed"])])
        if params.get("n_predict", -1) != -1:
            cmd.extend(["-n", str(params["n_predict"])])
        if params.get("ignore_eos", False):
            cmd.append("--ignore-eos")

        # Phase 2 - 思考模式
        if params.get("reasoning", "auto") != "auto":
            cmd.extend(["--reasoning", params["reasoning"]])
        if params.get("reasoning_format") and params["reasoning_format"] != "auto":
            cmd.extend(["--reasoning-format", params["reasoning_format"]])
        if params.get("reasoning_budget", -1) != -1:
            cmd.extend(["--reasoning-budget", str(params["reasoning_budget"])])

        # Phase 2 - 多模态
        if not params.get("mmproj_auto", True):
            cmd.append("--no-mmproj")
        if not params.get("mmproj_offload", True):
            cmd.append("--no-mmproj-offload")
        if (params.get("image_min_tokens") or 0) > 0:
            cmd.extend(["--image-min-tokens", str(params["image_min_tokens"])])
        if (params.get("image_max_tokens") or 0) > 0:
            cmd.extend(["--image-max-tokens", str(params["image_max_tokens"])])

        # Phase 2 - 安全与访问控制
        if params.get("api_key", ""):
            cmd.extend(["--api-key", params["api_key"]])
        if params.get("timeout", 3600) != 3600:
            cmd.extend(["--timeout", str(params["timeout"])])
        if params.get("metrics", False):
            cmd.append("--metrics")
        if not params.get("slots", True):
            cmd.append("--no-slots")
        if params.get("tools", False):
            cmd.extend(["--tools", "all"])

        # 投机解码
        spec_type = params.get("spec_type")
        if spec_type == "none":
            return cmd
        if spec_type not in (None, "auto"):
            cmd.extend(["--spec-type", spec_type])
        if params.get("spec_draft_n_max", 3) != 3:
            cmd.extend(["--spec-draft-n-max", str(params["spec_draft_n_max"])])
        if params.get("spec_draft_n_min", 0) != 0:
            cmd.extend(["--spec-draft-n-min", str(params["spec_draft_n_min"])])
        if abs(params.get("spec_draft_p_split", 0.1) - 0.1) > 0.001:
            cmd.extend(["--spec-draft-p-split", str(params["spec_draft_p_split"])])
        if abs(params.get("spec_draft_p_min", 0.0) - 0.0) > 0.001:
            cmd.extend(["--spec-draft-p-min", str(params["spec_draft_p_min"])])
        if params.get("spec_draft_model"):
            cmd.extend(["-md", _safe_path(params["spec_draft_model"])])

        return cmd

    def _poll_loop(self) -> None:
        """日志到达即处理，进程存活检查仍按原间隔执行。"""
        line_queue: Queue = Queue()

        def reader():
            """专用读线程：逐行读取 stdout 放入队列"""
            try:
                for line in self._process.stdout:
                    if self._poll_stop.is_set():
                        break
                    line_queue.put(line)
            except (ValueError, OSError):
                pass  # pipe 已关闭
            finally:
                line_queue.put(None)  # 读取结束，立即检查退出状态

        reader_thread = threading.Thread(target=reader, daemon=True)
        reader_thread.start()

        next_poll = time.monotonic() + self._POLL_INTERVAL
        while not self._poll_stop.is_set():
            # 用队列等待替代固定休眠。连续输出时也不能推迟进程检查。
            remaining = next_poll - time.monotonic()
            if remaining > 0:
                try:
                    line = line_queue.get(timeout=remaining)
                except Empty:
                    line = None
                if self._poll_stop.is_set():
                    break
                if line is not None:
                    self._handle_log_line(line)
                    continue

            # 检测子进程是否已退出
            poll_result = self._process.poll()
            if poll_result is not None:
                # 队列中可能还有残留行，全部读取
                while True:
                    try:
                        line = line_queue.get_nowait()
                        if line is None:
                            break
                        line = line.rstrip()
                        self._last_logs.append(line)
                        self._event_bus.emit(EVENT_LOG_LINE, line=line)
                    except Empty:
                        break

                if self._status in (ProcessStatus.STARTING, ProcessStatus.RUNNING):
                    self._set_status(
                        ProcessStatus.CRASHED,
                        exit_code=poll_result,
                        last_logs=list(self._last_logs),
                    )
                break

            # 定期检测进程存活（处理外部 kill 的情况）
            self._check_process()
            if self._status == ProcessStatus.CRASHED:
                break

            next_poll = time.monotonic() + self._POLL_INTERVAL

        reader_thread.join(timeout=1)

    def _handle_log_line(self, line: str) -> None:
        """记录日志行，并在服务开始监听时切换为运行中。"""
        line = line.rstrip()
        self._last_logs.append(line)
        self._event_bus.emit(EVENT_LOG_LINE, line=line)

        if self._status == ProcessStatus.STARTING and is_server_ready_log(line):
            self._set_status(ProcessStatus.RUNNING, pid=self._pid)

    def _check_process(self) -> None:
        """单次 PID 存活检查

        当进程被外部 kill（任务管理器等）时，poll() 可能不会立即返回，
        此方法通过 PID 检查提供额外的检测手段。
        """
        if self._pid is None:
            return
        if self._status == ProcessStatus.RUNNING and not psutil.pid_exists(self._pid):
            self._set_status(
                ProcessStatus.CRASHED,
                exit_code=-1,
                last_logs=list(self._last_logs),
            )

    def _set_status(self, status: ProcessStatus, **extra) -> None:
        """设置状态并发送事件

        Args:
            status: 新状态
            **extra: 额外事件数据（如 exit_code）
        """
        old_status = self._status
        self._status = status
        event_data = {"old_status": old_status.value, "status": status.value}
        event_data.update(extra)
        self._event_bus.emit(EVENT_STATUS_CHANGED, **event_data)
