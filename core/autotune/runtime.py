"""临时 llama-server 与自动调优工作负载。"""

import json
import math
import os
import random
import re
import secrets
import socket
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from statistics import median

import psutil
import requests

from core.process_manager import ProcessSupervisor

_HOST = "127.0.0.1"
_START_TIMEOUT = 180
_REQUEST_TIMEOUT = 180
_OOM = re.compile(
    r"out of memory|cuda_error_out_of_memory|std::bad_alloc|cublas_status_alloc_failed"
    r"|failed to allocate|cannot allocate memory|not enough (?:device |gpu )?memory",
    re.IGNORECASE,
)
_PORT_BUSY = re.compile(r"(?:could not|failed to|unable to) bind|address already in use", re.IGNORECASE)
_TOPIC = ("步道", "潮汐", "温室", "水库", "集市", "列车", "展览", "庭院")
_CORPUS = (
    "Weather data should be checked before the morning survey.",
    "The records include different elevations and several sampling intervals.",
    "Local staff compared the measurements against the previous inventory.",
    "Most observations were consistent, although a few were recorded after dark.",
    "The map lists alternate routes, expected delays and nearby shelters.",
    "The field report distinguishes earlier estimates from confirmed observations.",
    "Investigators tracked seasonal variation, daily averages and unusual peaks.",
    "A second visit will clarify the unusual readings in the western section.",
)
_SIZE = {"long": (8192, 128), "generate": (512, 512), "parallel": (512, 96)}
_CONTEXT_MARGIN = 2
_OFFLOAD = re.compile(r"\boffloaded (\d+)/(\d+) layers to GPU\b")
_CONTEXT_INFO = re.compile(r"\bllama_context:\s+(n_ctx|n_batch|n_ubatch|kv_unified|flash_attn)\s*=\s*(\w+)")
_SPEC_NAME = re.compile(
    r"\badding speculative implementation '(draft-(?:simple|eagle3|mtp|dflash|dspark|dflash2|lilicorr)|"
    r"ngram-(?:simple|map-k|map-k4v|mod|cache)|dflash)'"
)
_CACHE_RESTORE = re.compile(r"\bslot \d+: prompt cache restore took ")
_GPU_DEVICE = re.compile(r"\bllama_prepare_model_devices: using device ([\w-]+)\b")
_GPU_PCI = re.compile(r"\(([0-9a-f]{4,8}:[0-9a-f]{2}:[0-9a-f]{2}\.[0-7])\)", re.I)
_CODE_BODIES = (
    '    return sum(item.get("{field}", {default}) for item in {rows})\n',
    '    return sorted({rows}, key=lambda record: record["{field}"])[:{default}]\n',
    '    return [entry for entry in {rows} if entry.get("{field}", 0) >= {default}]\n',
    '    return {{entry["{field}"]: position for position, entry in enumerate({rows})}}\n',
    '    total_{field} = sum(record["{field}"] for record in {rows})\n'
    '    return round(total_{field} / (len({rows}) or 1), {default})\n',
    '    for reading in reversed({rows}):\n'
    '        if reading.get("{field}") is not None:\n'
    '            return reading["{field}"]\n'
    '    return {default}\n',
    '    values = (observation.get("{field}", {default}) for observation in {rows})\n'
    '    return max(values, default={default})\n',
    '    return tuple(dict.fromkeys(row["{field}"] for row in {rows} if "{field}" in row))\n',
)
_CODE_FIELDS = ("depth", "temperature", "volume", "duration", "speed", "height", "score", "pressure", "flow")
_CODE_ROWS = ("stations", "observations", "samples", "records", "reports", "measurements", "events")


class TrialError(RuntimeError):
    """可分类的试验失败，错误文本只含诊断摘要。"""

    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind = kind


class _PortConflict(Exception):
    pass


def _loopback_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        if os.name == "nt":
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        sock.bind((_HOST, 0))
        return sock.getsockname()[1]


class TrialServer:
    """独占临时服务。退出上下文时同步回收进程。"""

    def __init__(self, params: dict, cancel: threading.Event):
        self._params = dict(params)
        self._workload = dict(params["_workload"]) if "_workload" in params else None
        self._cancel = cancel
        self._key = secrets.token_urlsafe(32)
        self._alias = f"tune-{secrets.token_hex(16)}"
        self._process = None
        self._reader = None
        self._log_flags = set()
        self._closed = threading.Event()
        self._parallel = int(params.get("parallel", 1))
        self.effective = {"gpu_pci": []}
        self._spec_implementations = []
        self._spec_draft_args = {}
        self._cache_restores = 0
        self.url = ""
        self.props = {}
        self.load_s = 0.0
        self.per_lane_context = 0

    def __enter__(self):
        self._check_cancel()
        for key, label in (("server_path", "引擎"), ("model_path", "模型")):
            path = Path(self._params.get(key) or "")
            if not path.is_absolute() or not path.is_file():
                raise TrialError("invalid", f"调优需要有效的{label}绝对路径")
        if self._params.get("embeddings") or self._params.get("router_mode") or self._parallel < 1:
            raise TrialError("invalid", "调优需要单一生成模型和有效的并发槽位")
        started = time.monotonic()
        deadline = started + _START_TIMEOUT
        watcher = threading.Thread(target=self._watch_cancel, daemon=True)
        watcher.start()
        try:
            for _ in range(3):
                self._check_cancel()
                try:
                    self._start(_loopback_port(), deadline)
                    self.load_s = time.monotonic() - started
                    return self
                except _PortConflict:
                    self._stop()
            raise TrialError("failed", "无法分配调优服务的回环端口")
        except BaseException:
            self._closed.set()
            self._stop()
            raise
        finally:
            if self._closed.is_set():
                watcher.join(0.2)

    def __exit__(self, *_):
        self._closed.set()
        self._stop()

    @property
    def api_key(self) -> str:
        """仅供本次进程的本地客户端认证。"""
        return self._key

    def _check_cancel(self):
        if self._cancel.is_set():
            raise InterruptedError("自动调优已取消")

    def _watch_cancel(self):
        while not self._closed.wait(0.05):
            if self._cancel.is_set():
                self._terminate()
                return

    def _terminate(self):
        process = self._process
        if process is not None and process.poll() is None:
            try:
                process.terminate()
            except OSError:
                if process.poll() is None:
                    process.kill()

    def _stop(self):
        process = self._process
        if process is None:
            return
        self._terminate()
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=3)
        if self._reader is not None:
            self._reader.join(timeout=1)
        if process.stdout is not None:
            process.stdout.close()
        self._process = None
        self._reader = None

    def _read_logs(self, pipe):
        for line in pipe:
            if _OOM.search(line):
                self._log_flags.add("oom")
            if _PORT_BUSY.search(line):
                self._log_flags.add("port")
            if _CACHE_RESTORE.search(line):
                self._cache_restores += 1
            self._read_effective(line)

    def _read_effective(self, line):
        device = _GPU_DEVICE.search(line)
        if device and not device[1].upper().startswith("CPU"):
            pci = _GPU_PCI.search(line) if re.fullmatch(r"CUDA\d+", device[1]) else None
            if pci is None:
                self.effective["unmapped_gpu"] = True
            elif pci[1].lower() not in self.effective["gpu_pci"]:
                self.effective["gpu_pci"].append(pci[1].lower())
        # 首个卸载摘要和上下文属于目标模型，后续还可能有草稿模型。
        match = _OFFLOAD.search(line)
        if match and "offloaded" not in self.effective:
            offloaded, total = map(int, match.groups())
            self.effective.update(offloaded=offloaded, total_layers=total)
        match = _CONTEXT_INFO.search(line)
        if match:
            key, value = match.groups()
            if key == "n_ctx" and "total_context" in self.effective:
                self._log_flags.add("secondary_context")
            if "secondary_context" not in self._log_flags:
                if key == "kv_unified" and value in ("true", "false"):
                    self.effective[key] = value == "true"
                elif key == "flash_attn" and value in ("enabled", "disabled", "on", "off"):
                    self.effective[key] = value in ("enabled", "on")
                elif value.isdigit():
                    numeric_key = {"n_ctx": "total_context", "n_batch": "batch_size", "n_ubatch": "ubatch_size"}
                    if key in numeric_key:
                        self.effective[numeric_key[key]] = int(value)
        if "secondary_context" not in self._log_flags:
            if re.search(r"\bFlash Attention (?:was auto, set to |not supported, set to )?disabled\b", line):
                self.effective["flash_attn"] = False
            elif re.search(r"\bFlash Attention (?:was auto, set to )?enabled\b", line):
                self.effective["flash_attn"] = True
        if "initializing, n_slots =" in line:
            unified = re.search(r"kv_unified = '(true|false)'", line)
            if unified:
                self.effective["kv_unified"] = unified[1] == "true"
        match = _SPEC_NAME.search(line)
        if match and match[1] not in self._spec_implementations:
            self._spec_implementations.append(match[1])
        draft = re.search(
            r"\bcommon_speculative_impl_\w+:\s*-\s*n_max=(\d+), n_min=(\d+), p_min=(\d+(?:\.\d+)?)",
            line,
        )
        if draft:
            self._spec_draft_args.update(
                spec_draft_n_max=int(draft[1]), spec_draft_n_min=int(draft[2]), spec_draft_p_min=float(draft[3]),
            )
        if "speculative decoding context initialized" in line and self._spec_implementations:
            self.effective["spec_type"] = ",".join(self._spec_implementations)
            self.effective.update(self._spec_draft_args)
        if "failed to initialize speculative decoding context" in line:
            self.effective["spec_type"] = "none"
        if "prompt cache is disabled - use `--cache-ram" in line:
            self.effective["cache_ram"] = 0
        match = re.search(r"\bprompt cache is enabled, size limit: (\d+) MiB", line)
        if match:
            self.effective["cache_ram"] = int(match[1])
        elif "prompt cache is enabled, size limit: no limit" in line:
            self.effective["cache_ram"] = -1

    def _start(self, port: int, deadline: float):
        self._log_flags.clear()
        self.effective.clear()
        self.effective["gpu_pci"] = []
        self._spec_implementations.clear()
        self._spec_draft_args.clear()
        self._cache_restores = 0
        self.url = f"http://{_HOST}:{port}"
        isolated = {
            **self._params,
            "host": _HOST,
            "port": port,
            "alias": self._alias,
            "api_key": "",
            "tools": False,
            "cache_disk": "",
        }
        # 子进程仅接收面板设置的服务参数，避免环境变量启用认证文件、缓存目录或工具。
        env = {
            key: value for key, value in os.environ.items()
            if not key.upper().startswith("LLAMA_ARG_") and key.upper() != "LLAMA_API_KEY"
        }
        env["LLAMA_API_KEY"] = self._key
        try:
            self._process = subprocess.Popen(
                [*ProcessSupervisor._build_command(isolated), "-lv", "4"],
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
        except OSError:
            raise TrialError("failed", "无法启动调优服务") from None
        self._reader = threading.Thread(target=self._read_logs, args=(self._process.stdout,), daemon=True)
        self._reader.start()
        with self._session() as session:
            while time.monotonic() < deadline:
                self._check_cancel()
                if self._process.poll() is not None:
                    self._reader.join(timeout=0.5)
                    if "port" in self._log_flags:
                        raise _PortConflict
                    self._check_process()
                try:
                    with session.get(
                        self.url + "/health", headers={"Authorization": None},
                        timeout=(0.3, 0.8), allow_redirects=False,
                    ) as response:
                        ready = response.status_code == 200 and response.json().get("status") == "ok"
                except (requests.RequestException, ValueError, AttributeError):
                    ready = False
                if ready:
                    if self._owns_port(port) is False:
                        raise _PortConflict
                    self.props = self._json(session, "GET", "/props")
                    self._validate_props()
                    self._validate_auth(session)
                    return
                self._cancel.wait(0.15)
        self._check_process()
        raise TrialError("timeout", "调优服务加载超时")

    def _owns_port(self, port: int) -> bool | None:
        try:
            listeners = psutil.Process(self._process.pid).net_connections(kind="tcp4")
        except (psutil.Error, OSError, RuntimeError):
            # Windows 受限环境可能禁止查询 TCP 表，此时依赖认证后的随机服务标识。
            return None
        return any(
            entry.status == psutil.CONN_LISTEN and entry.laddr == (_HOST, port)
            for entry in listeners
        )

    def _validate_props(self):
        model = self.props.get("model_path")
        expected = self._params["model_path"]
        if (
            self.props.get("model_alias") != self._alias
            or not isinstance(model, str)
            or Path(model).resolve() != Path(expected).resolve()
        ):
            raise TrialError("invalid", "临时服务的模型或实例标识不匹配")
        settings = self.props.get("default_generation_settings")
        context = settings.get("n_ctx") if isinstance(settings, dict) else None
        if self.props.get("total_slots") != self._parallel or type(context) is not int or context < 8:
            raise TrialError("invalid", "临时服务的并发槽位或上下文不匹配")
        self.per_lane_context = context
        self.effective.update(parallel=self._parallel, per_lane_context=context)
        for field in ("kv_unified", "flash_attn"):
            if type(self.props.get(field)) is bool:
                self.effective.setdefault(field, self.props[field])

    def _validate_auth(self, session):
        """确认引擎实际启用了临时认证。"""
        try:
            with session.get(
                self.url + "/props", headers={"Authorization": None},
                timeout=(0.3, 0.8), allow_redirects=False,
            ) as response:
                if response.status_code not in (401, 403):
                    raise TrialError("invalid", "临时服务未启用认证")
        except requests.RequestException as exc:
            self._transport_error(exc)

    def _session(self):
        session = requests.Session()
        session.trust_env = False
        session.headers["Authorization"] = f"Bearer {self._key}"
        return session

    def _check_process(self):
        self._check_cancel()
        if self._process is not None and self._process.poll() is None:
            return
        if self._reader is not None:
            self._reader.join(timeout=0.2)
        if "oom" in self._log_flags:
            raise TrialError("oom", "调优服务分配模型或推理内存失败")
        raise TrialError("failed", "调优服务已退出")

    def _check_response(self, response):
        if response.status_code == 200:
            return
        self._raise_error(response.text, response.status_code)

    def _raise_error(self, details, status=0):
        self._check_cancel()
        message = str(details)
        if _OOM.search(message) or "oom" in self._log_flags:
            raise TrialError("oom", "调优请求的推理内存分配失败")
        if status in (408, 504):
            raise TrialError("timeout", "调优请求超时")
        if status in (400, 413, 422) or "context size" in message.lower():
            raise TrialError("invalid", "临时服务拒绝请求，请检查上下文和模型支持情况")
        suffix = f"（HTTP {status}）" if status else ""
        raise TrialError("failed", f"临时服务请求失败{suffix}")

    def _transport_error(self, exc):
        self._check_process()
        if isinstance(exc, requests.Timeout) or "timed out" in str(exc).lower():
            raise TrialError("timeout", "调优请求超时") from None
        raise TrialError("failed", "临时服务连接中断") from None

    def _json(self, session, method, path, body=None):
        self._check_process()
        try:
            with session.request(
                method, self.url + path, json=body, timeout=(1, _REQUEST_TIMEOUT), allow_redirects=False
            ) as response:
                self._check_response(response)
                payload = response.json()
        except requests.exceptions.JSONDecodeError:
            raise TrialError("invalid", "调优接口返回了无效的 JSON") from None
        except requests.RequestException as exc:
            self._transport_error(exc)
        if not isinstance(payload, dict):
            raise TrialError("invalid", "调优接口返回了无效的数据结构")
        self._check_cancel()
        return payload

    def _tokenize(self, session, text: str, *, parse_special: bool) -> list[int]:
        tokens = self._json(session, "POST", "/tokenize", {
            "content": text, "add_special": True, "parse_special": parse_special,
        }).get("tokens")
        if not isinstance(tokens, list) or not tokens or any(type(token) is not int for token in tokens):
            raise TrialError("invalid", "临时服务未返回可用的分词数据")
        return tokens

    def _count_chat(self, session, body: dict) -> int:
        # 模板和生成接口采用相同参数，避免因不同模型的特殊 token 造成长度误差。
        self._check_process()
        path = "/v1/chat/completions/input_tokens"
        try:
            with session.post(
                self.url + path, json=body, timeout=(1, _REQUEST_TIMEOUT), allow_redirects=False,
            ) as response:
                if response.status_code not in (404, 405, 501):
                    self._check_response(response)
                    payload = response.json()
                    count = payload.get("input_tokens") if isinstance(payload, dict) else None
                    if type(count) is not int or count <= 0:
                        raise TrialError("invalid", "临时服务未返回聊天输入的 token 数")
                    return count
        except requests.exceptions.JSONDecodeError:
            raise TrialError("invalid", "临时服务未返回聊天输入的 token 数") from None
        except requests.RequestException as exc:
            self._transport_error(exc)
        rendered = self._json(session, "POST", "/apply-template", body).get("prompt")
        if not isinstance(rendered, str):
            raise TrialError("invalid", "临时服务未返回聊天模板")
        return len(self._tokenize(session, rendered, parse_special=True))

    def _corpus_tokens(self, session, sample: int, lane: int, size: int, text: str) -> list[int]:
        seed = (sample * 65537 + lane) & 0xffffffff
        rng = random.Random(seed)
        # 每路从不同样本开头，避免并发容量探测因共享长前缀得到虚高结果。
        kind = (self._workload or {}).get("workload", "auto")
        topic = _TOPIC[(sample + lane) % len(_TOPIC)]
        if kind == "code":
            prefix = f"# Sample {seed:010d}. Review the following Python code.\n"
        elif kind == "chat":
            prefix = f"记录 {seed:010d}\n用户：为{topic}写一条简单的提示。\n助手：请留意最新公告。\n"
            corpus = (
                "用户：请将上面的建议写得更具体些。\n"
                f"助手：出发前核对{topic}的时间、天气和最新公告。\n"
            )
        else:
            prefix = f"Survey record {seed:010d}. Write a field report from the following notes.\n"
            corpus = " ".join(rng.choices(_CORPUS, k=128)) + " "
        if text:
            prefix += text[:max(4096, size * 10)] + "\n"
        repeats = max(4, size // 16) if kind == "code" else max(1, (size * 7) // len(corpus) + 1)
        for _ in range(3):
            if kind == "code":
                parts = []
                for index in range(repeats):
                    field = rng.choice(_CODE_FIELDS)
                    rows = f"{rng.choice(_CODE_ROWS)}_{index}"
                    parts.append(f"\ndef analyze_{field}_{index}({rows}: list[dict]):\n")
                    parts.append(rng.choice(_CODE_BODIES).format(field=field, rows=rows, default=rng.randrange(1, 10)))
                contents = "".join(parts)
            else:
                contents = corpus * repeats
            tokens = self._tokenize(session, prefix + contents, parse_special=False)
            if len(tokens) >= size:
                return tokens[:size]
            repeats *= 2
        raise TrialError("invalid", "无法构造所需长度的调优输入")

    def _read_stream(self, session, path, body, *, chat: bool, expected_prompt: int, fixed: int = 0):
        self._check_process()
        start = time.monotonic()
        first_ms = reasoning_first = None
        timings = {}
        finish = None
        decode_started = decode_finished = None
        truncated = False
        slot_id = None
        try:
            with session.post(
                self.url + path, json=body, stream=True,
                timeout=(1, _REQUEST_TIMEOUT), allow_redirects=False,
            ) as response:
                self._check_response(response)
                for line in response.iter_lines(chunk_size=128):
                    self._check_cancel()
                    elapsed = time.monotonic() - start
                    if elapsed >= _REQUEST_TIMEOUT:
                        raise TrialError("timeout", "调优请求超时")
                    if not line.startswith(b"data:"):
                        continue
                    data = line[5:].strip()
                    if data == b"[DONE]":
                        break
                    try:
                        frame = json.loads(data)
                    except (ValueError, UnicodeError):
                        raise TrialError("invalid", "调优流返回了无效的事件") from None
                    if not isinstance(frame, dict):
                        raise TrialError("invalid", "调优流返回了无效的事件")
                    if "error" in frame:
                        self._raise_error(frame["error"])
                    if isinstance(frame.get("timings"), dict) and frame["timings"]:
                        timings = frame["timings"]
                    truncated |= frame.get("truncated") is True
                    if chat:
                        choices = frame.get("choices")
                        if not choices:
                            continue
                        if not isinstance(choices, list) or not isinstance(choices[0], dict):
                            raise TrialError("invalid", "聊天流返回了无效的选项")
                        choice = choices[0]
                        finish = choice.get("finish_reason") or finish
                        delta = choice.get("delta") or {}
                        if not isinstance(delta, dict):
                            raise TrialError("invalid", "聊天流返回了无效的增量")
                        reasoning = delta.get("reasoning_content") or delta.get("reasoning")
                        if reasoning_first is None and isinstance(reasoning, str) and reasoning.strip():
                            reasoning_first = elapsed * 1000
                        content = delta.get("content")
                        if decode_started is None and (reasoning or content):
                            decode_started = start + elapsed
                        if choice.get("finish_reason"):
                            decode_finished = start + elapsed
                    else:
                        content = frame.get("content")
                        predicted = frame.get("tokens_predicted")
                        if decode_started is None and type(predicted) is int and predicted > 0:
                            decode_started = start + elapsed
                        if frame.get("stop") is True:
                            finish = frame.get("stop_type") or "complete"
                            slot_id = frame.get("id_slot")
                            decode_finished = start + elapsed
                    if first_ms is None and isinstance(content, str) and content.strip():
                        first_ms = elapsed * 1000
        except requests.RequestException as exc:
            self._transport_error(exc)

        self._check_cancel()
        elapsed_ms = (time.monotonic() - start) * 1000
        if not finish or truncated or (chat and finish != "stop") or (
            not chat and fixed and finish not in ("limit", "complete")
        ):
            raise TrialError("invalid", "调优请求未正常完成或输出被截断")
        if chat and first_ms is None:
            raise TrialError("invalid", "聊天请求未生成可见正文")
        prompt_n, generated_n, cache_n = (
            timings.get(field) for field in ("prompt_n", "predicted_n", "cache_n")
        )
        tps = timings.get("predicted_per_second")
        if (
            any(type(value) is not int or value < 0 for value in (prompt_n, generated_n, cache_n))
            or type(tps) not in (int, float) or not math.isfinite(tps) or tps < 0
            or (generated_n > 1 and tps == 0)
            or generated_n == 0
        ):
            raise TrialError("invalid", "调优请求缺少可核实的服务端计时统计")
        if expected_prompt != prompt_n + cache_n:
            raise TrialError("invalid", "实际处理的输入 token 数与调优样本不一致")
        if fixed and generated_n != fixed:
            raise TrialError("invalid", "实际生成 token 数与定长任务不一致")
        if body.get("cache_prompt") is False and cache_n:
            raise TrialError("invalid", "冷样本发生了前缀缓存复用")
        result = {
            "elapsed_ms": elapsed_ms, "first_ms": first_ms,
            "reasoning_first_ms": reasoning_first, "tps": float(tps),
            "prompt_n": prompt_n, "generated_n": generated_n, "cache_n": cache_n,
            "requested_prompt_n": expected_prompt,
        }
        if type(slot_id) is int:
            result["slot_id"] = slot_id
        result["_decode_started"] = decode_started
        result["_decode_finished"] = decode_finished
        if decode_started is not None and decode_finished is not None:
            result["decode_ms"] = (decode_finished - decode_started) * 1000
        for key in ("draft_n", "draft_n_accepted"):
            if type(timings.get(key)) is int:
                result[key] = timings[key]
        draft_n = result.get("draft_n", 0)
        accepted = result.get("draft_n_accepted")
        if draft_n > 0 and type(accepted) is int and 0 <= accepted <= draft_n:
            result["acceptance"] = accepted / draft_n
        return result

    def _native(self, session, tokens: list[int], output: int, sample: int, lane: int, *, cache: bool | None):
        body = {
            "prompt": tokens, "n_predict": output, "stream": True, "ignore_eos": True,
            "id_slot": lane, "seed": sample & 0x7fffffff,
        }
        if cache is not None:
            body["cache_prompt"] = cache
        return self._read_stream(
            session, "/completion", body, chat=False, expected_prompt=len(tokens), fixed=output,
        )

    def _chat(self, sample: int, text: str, lane: int, context: int, barrier=None) -> dict:
        topic = _TOPIC[(sample // 2 + lane) % len(_TOPIC)]
        ident = f"样本 {sample // 2 + 1}，第 {lane + 1} 路"
        if self._workload is None:
            ident = f"样本 {sample // 2 + 1}"
        prefix = f"{ident}。为{topic}写一条简单的提示，只回答一句话。"
        messages = [{"role": "user", "content": prefix}]
        followup = sample % 2 != 0
        if followup:
            messages.extend((
                {"role": "assistant", "content": f"请在参观{topic}时留意最新通知。"},
                {"role": "user", "content": "把上面的提示缩短为一句容易记住的话。"},
            ))
        if text:
            messages[-1]["content"] += f" 请参考这段文字：\n{text[:context * 5]}"
        cache = bool(self._params.get("cache_prompt", True)) and followup
        with self._session() as session:
            body = {
                "model": self._alias, "messages": messages, "stream": True, "seed": sample & 0x7fffffff,
                "cache_prompt": cache, "id_slot": lane,
            }
            if self._params.get("reasoning_format") in ("none", "deepseek-legacy"):
                # 只切换输出解析格式，保留原有的思考开关与预算。
                body["reasoning_format"] = "deepseek"
            count = self._count_chat(session, body)
            limit = min(2048, context - count - _CONTEXT_MARGIN)
            if limit < 4:
                raise TrialError("invalid", "聊天样本未给生成留出足够的上下文")
            if followup:
                prime = {**body, "messages": [{"role": "user", "content": prefix}], "cache_prompt": False}
                prime_count = self._count_chat(session, prime)
                rendered = self._json(session, "POST", "/apply-template", prime).get("prompt")
                if not isinstance(rendered, str):
                    raise TrialError("invalid", "临时服务未返回追问的聊天模板")
                tokens = self._tokenize(session, rendered, parse_special=True)
                if len(tokens) != prime_count:
                    raise TrialError("invalid", "追问前缀的 token 长度与聊天模板不一致")
                self._native(session, tokens, 1, sample, lane, cache=False)
            if barrier is not None:
                barrier.wait(timeout=_REQUEST_TIMEOUT)
            result = self._read_stream(
                session, "/v1/chat/completions", {**body, "max_tokens": limit},
                chat=True, expected_prompt=count,
            )
            # OpenAI 兼容流不含原生的 id_slot。容量探测另用原生接口实测槽位。
            return {**result, "slot_id": lane}

    def measure(
        self, scenario: str, sample: int, *, text: str = "", warmup: bool = False, capacity: int = 0,
    ) -> dict:
        """测量一次单请求、并发整批或近上限容量探测。"""
        self._check_process()
        if scenario != "chat" and scenario not in _SIZE:
            raise TrialError("invalid", "未知的自动调优场景")
        workload = self._workload
        legacy_lanes = self._parallel if capacity or scenario == "parallel" else 1
        lanes = workload.get("lanes", legacy_lanes) if workload is not None else legacy_lanes
        configured = self._params.get("context_size", self.per_lane_context * self._parallel) // self._parallel
        context = workload.get("capacity") if workload is not None else min(self.per_lane_context, configured)
        minimum = capacity or context
        if type(lanes) is not int or not 1 <= lanes <= self._parallel:
            raise TrialError("invalid", "临时服务槽位少于固定并发请求数")
        if type(minimum) is not int or not 8 <= minimum <= self.per_lane_context:
            raise TrialError("invalid", "每路上下文容量超过临时服务支持范围")
        if self.effective.get("kv_unified") is True:
            total = self.effective.get("total_context")
            if total is not None and minimum * lanes > total:
                raise TrialError("invalid", "共享 KV 池容量不足以同时容纳固定并发请求")
        http_threads = self._params.get("threads_http", -1)
        if type(http_threads) is int and 0 < http_threads < lanes:
            raise TrialError("invalid", "HTTP 处理线程不足，无法同时服务所需槽位")
        cache_test = workload.get("cache_test") if workload and not capacity and not warmup else ""
        chat_probe = scenario == "chat" and not warmup and not capacity
        if chat_probe:
            def run_chat(lane, barrier=None):
                return self._chat(sample, text, lane, context, barrier)

            if not cache_test:
                result = self._measure_group(lanes, run_chat, median_tps=workload is not None)
                result["per_lane_context"] = self.per_lane_context
                return result

        available = minimum - _CONTEXT_MARGIN
        if capacity:
            output = min(16, max(4, available // 4))
            size = available - output
        elif warmup:
            output, size = 4, min(64, available - 4)
        else:
            target_size, target_output = _SIZE.get(scenario, (512, 96))
            if workload and workload.get("workload") == "long":
                target_size = _SIZE["long"][0]
            fixed_output = (workload or {}).get("output_tokens") or 0
            fixed_input = (workload or {}).get("input_tokens") or 0
            output = fixed_output or min(target_output, max(4, (available - fixed_input) // 2))
            size = fixed_input or min(target_size, available - output)
        if size < 2 or output < 1 or size + output > available:
            raise TrialError("invalid", "单路上下文不足以容纳固定输入和输出 token 数")
        followup = workload is None and not warmup and not capacity and sample % 2 != 0
        cache = bool(self._params.get("cache_prompt", True)) and followup

        with self._session() as session:
            prompts = [self._corpus_tokens(session, sample, lane, size, text) for lane in range(lanes)]
        cold_rows = preparation = []
        same_slot_cache_n = None
        if cache_test:
            cache_started = time.monotonic()
            early_restores = self._cache_restores
            cold_rows, preparation, same_slot_cache_n = self._prepare_cache(
                cache_test, sample, prompts, output, text,
            )
            preparation_ms = (time.monotonic() - cache_started) * 1000
        restore_count = self._cache_restores

        def run(lane, start_barrier=None):
            with self._session() as session:
                if followup:
                    self._native(session, prompts[lane][:max(1, size * 3 // 4)], 1, sample, lane, cache=False)
                if start_barrier is not None:
                    start_barrier.wait(timeout=_REQUEST_TIMEOUT)
                slot = -1 if cache_test == "cache_ram" else lane
                return self._native(session, prompts[lane], output, sample, slot, cache=None if cache_test else cache)

        result = self._measure_group(
            lanes, run, median_tps=workload is not None and scenario != "parallel" and not capacity,
            require_overlap=bool(capacity), auto_slot=cache_test == "cache_ram", wall_tps=scenario == "parallel",
        )
        if capacity:
            result["capacity"] = capacity
            result["verified_tokens_per_lane"] = size + output
        if cold_rows:
            cache_elapsed_ms = (time.monotonic() - cache_started) * 1000
            prep_totals = {
                key: sum(row[key] for row in preparation)
                for key in ("cache_n", "prompt_n", "requested_prompt_n", "generated_n")
            }
            revisit = {key: result[key] for key in ("tps", "elapsed_ms", "first_ms", *prep_totals)}
            max_lane_ms = max(
                result.get("max_lane_elapsed_ms", result["elapsed_ms"]),
                max(row["elapsed_ms"] for row in preparation),
            )
            result.update(
                cold_cache_n=sum(row["cache_n"] for row in cold_rows),
                cold_first_ms=max((row["first_ms"] for row in cold_rows if row["first_ms"] is not None), default=None),
                cold_max_lane_elapsed_ms=max(row["elapsed_ms"] for row in cold_rows),
                same_slot_cache_n=revisit["cache_n"] if same_slot_cache_n is None else same_slot_cache_n,
                ram_restores=self._cache_restores - restore_count,
                preparation_ram_restores=restore_count - early_restores,
                preparation_elapsed_ms=preparation_ms, preparation_request_count=len(preparation),
                max_lane_elapsed_ms=max_lane_ms, elapsed_ms=cache_elapsed_ms,
            )
            for key, value in revisit.items():
                result[f"revisit_{key}"] = value
            for key, value in prep_totals.items():
                result[f"preparation_{key}"] = value
                result[key] = revisit[key] + value
            result["total_tps"] = result["generated_n"] * 1000 / cache_elapsed_ms
            if scenario == "parallel":
                result["tps"] = result["total_tps"]
            if chat_probe:
                # 原生缓存诊断流会混合推理与正文，聊天首段只从聊天模板流读取。
                chat_row = self._measure_group(lanes, run_chat, median_tps=True)
                result.update(
                    first_ms=chat_row["first_ms"], reasoning_first_ms=chat_row["reasoning_first_ms"],
                    chat_elapsed_ms=chat_row["elapsed_ms"],
                    max_lane_elapsed_ms=max(max_lane_ms, chat_row.get("max_lane_elapsed_ms", chat_row["elapsed_ms"])),
                )
        result["per_lane_context"] = self.per_lane_context
        return result

    def _prepare_cache(self, mode, sample, prompts, output, text):
        # 先运行等长冷请求，再在同一槽发出共享前缀的请求。两个配置使用同样的序列。
        lanes = len(prompts)
        size = len(prompts[0])
        prefix_size = max(1, size * 3 // 4)
        cold_rows = []
        previous_rows = []
        same_slot_cache_n = None
        with self._session() as session:
            for lane, prompt in enumerate(prompts):
                alternate = self._corpus_tokens(session, sample + 1_000_000, lane, size, text)
                cold = prompt[:prefix_size] + alternate[1:1 + size - prefix_size]
                row = self._native(session, cold, output, sample, lane, cache=None)
                if row.get("slot_id") != lane:
                    raise TrialError("invalid", "缓存测量的冷请求未使用指定槽位")
                cold_rows.append(row)
            if mode == "cache_ram":
                same_slot_cache_n = 0
                for lane, prompt in enumerate(prompts):
                    row = self._native(session, prompt, output, sample, lane, cache=None)
                    if row.get("slot_id") != lane:
                        raise TrialError("invalid", "缓存测量的前缀请求未使用指定槽位")
                    same_slot_cache_n += row["cache_n"]
                    previous_rows.append(row)
                sessions = self._workload.get("cache_sessions") or self._parallel + lanes
                if sessions < self._parallel + lanes:
                    raise TrialError("invalid", "内存缓存重访负载不足以换出槽位中的历史")
                replaced = set()
                for index in range(sessions - lanes):
                    session_id = sample + (index + 2) * 1_000_000
                    tokens = self._corpus_tokens(session, session_id, 0, size, text)
                    row = self._native(session, tokens, 1, sample, -1, cache=None)
                    replaced.add(row.get("slot_id"))
                    previous_rows.append(row)
                if not set(range(lanes)).issubset(replaced):
                    raise TrialError("invalid", "内存缓存重访前未观测到原槽位被替换")
        return cold_rows, cold_rows + previous_rows, same_slot_cache_n

    def _measure_group(self, lanes, run, *, median_tps=False, require_overlap=False, auto_slot=False, wall_tps=False):
        if lanes > 1:
            return self._batch(lanes, run, require_overlap=require_overlap, median_tps=median_tps,
                               auto_slot=auto_slot)
        result = run(0)
        if require_overlap and result.get("slot_id") != 0:
            raise TrialError("invalid", "容量探测未核实请求使用了指定槽位")
        result.pop("_decode_started", None)
        result.pop("_decode_finished", None)
        total_tps = result["generated_n"] * 1000 / result["elapsed_ms"]
        result.update(lanes=1, total_tps=total_tps, slowest_tps=result["tps"])
        if wall_tps:
            result["tps"] = total_tps
        return result

    def _batch(self, lanes, run, *, require_overlap, median_tps, auto_slot):
        # 屏障之前完成前缀准备，整批耗时只计并发目标请求。
        started = 0.0

        def mark_start():
            nonlocal started
            started = time.monotonic()

        barrier = threading.Barrier(lanes, action=mark_start)
        with ThreadPoolExecutor(max_workers=lanes) as executor:
            futures = [executor.submit(run, lane, barrier) for lane in range(lanes)]
            try:
                results = [future.result() for future in as_completed(futures)]
            except BaseException:
                barrier.abort()
                self._terminate()
                self._check_cancel()
                raise
        elapsed_ms = (time.monotonic() - started) * 1000
        slots = {row.get("slot_id") for row in results}
        expected = set(range(self._parallel if auto_slot else lanes))
        if len(slots) != lanes or not slots.issubset(expected):
            raise TrialError("invalid", "并发请求未覆盖要求的全部槽位")
        if require_overlap:
            starts = [row.get("_decode_started") for row in results]
            ends = [row.get("_decode_finished") for row in results]
            if None in starts or None in ends or max(starts) >= min(ends):
                raise TrialError("invalid", "未观测到全部槽位同时达到接近容量上限的输入长度")
        result = {
            key: sum(row[key] for row in results)
            for key in ("prompt_n", "generated_n", "cache_n", "requested_prompt_n")
        }
        first = [row["first_ms"] for row in results if row["first_ms"] is not None]
        reasoning = [row["reasoning_first_ms"] for row in results if row.get("reasoning_first_ms") is not None]
        total_tps = result["generated_n"] * 1000 / elapsed_ms
        speeds = [row["tps"] for row in results]
        result.update({
            "elapsed_ms": elapsed_ms, "first_ms": max(first, default=None),
            "reasoning_first_ms": max(reasoning, default=None), "tps": median(speeds) if median_tps else total_tps,
            "total_tps": total_tps, "slowest_tps": min(speeds),
            "max_lane_elapsed_ms": max(row["elapsed_ms"] for row in results), "lanes": lanes,
        })
        if all("acceptance" in row for row in results):
            result["draft_n"] = sum(row["draft_n"] for row in results)
            result["draft_n_accepted"] = sum(row["draft_n_accepted"] for row in results)
            result["acceptance"] = result["draft_n_accepted"] / result["draft_n"]
        if all("decode_ms" in row for row in results):
            result["decode_ms"] = max(row["decode_ms"] for row in results)
        return result
