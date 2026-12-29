"""探测和调用与 llama-server 同一构建的可选官方工具。"""

import ctypes
from ctypes import wintypes
from dataclasses import dataclass
from hashlib import sha256
from itertools import product
import json
import math
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event
import time
from typing import Callable
from urllib.parse import urlsplit

UPSTREAM_COMMIT = "7b923e60af99239b876f33c192b736623ab573cf"
_VENDOR = Path(__file__).with_name("vendor")
_VERSION = re.compile(r"\bbuild\s+(\d+),\s*commit\s+([0-9a-f]+)\b|\bversion:\s*(\d+)\s*\(([0-9a-f]+)\)", re.I)
_OPTIONS = {
    "llama-fit-params": {"-m", "-c", "-np", "-b", "-ub", "-ctk", "-ctv", "-fa", "-fitt", "-fitc"},
    "llama-bench": {"-m", "-o", "-r", "-p", "-n", "-pg", "-d", "-b", "-ub", "-t", "-fa", "-ngl", "-ctk", "-ctv"},
    "llama-batched-bench": {"-m", "-c", "-npp", "-ntg", "-npl", "--output-format", "-b", "-ub", "-ctk", "-ctv", "-fa", "-fit"},
}
_FA_VALUES = {"auto": -1, "off": 0, "on": 1}
_BENCH_FLAGS = ("-b", "-ub", "-t", "-fa")


@dataclass(frozen=True)
class _Run:
    output: str = ""
    errors: str = ""
    code: int | None = None
    timeout: bool = False


def _version(text: str) -> tuple[int, str] | None:
    match = _VERSION.search(text)
    if match is None:
        return None
    return int(match[1] or match[3]), (match[2] or match[4]).lower()


def _flags(text: str) -> set[str]:
    return set(re.findall(r"(?<![\w-])--?[a-z][a-z0-9-]*(?![\w-])", text))


def _json_rows(output: str):
    for line in output.splitlines():
        if not line.lstrip().startswith("{"):
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            yield row


def _positive(value) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value > 0:
        return float(value)
    return None


def _windows_job(process):
    """关闭 Job 即回收校准脚本的全部派生进程。"""
    class _Limits(ctypes.Structure):
        _fields_ = [("process_time", ctypes.c_int64), ("job_time", ctypes.c_int64),
                    ("flags", wintypes.DWORD), ("min_working_set", ctypes.c_size_t),
                    ("max_working_set", ctypes.c_size_t), ("process_limit", wintypes.DWORD),
                    ("affinity", ctypes.c_size_t), ("priority", wintypes.DWORD), ("scheduling", wintypes.DWORD)]

    class _ExtendedLimits(ctypes.Structure):
        _fields_ = [("limits", _Limits), ("io", ctypes.c_uint64 * 6),
                    ("process_memory", ctypes.c_size_t), ("job_memory", ctypes.c_size_t),
                    ("peak_process_memory", ctypes.c_size_t), ("peak_job_memory", ctypes.c_size_t)]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.argtypes = (ctypes.c_void_p, wintypes.LPCWSTR)
    kernel.CreateJobObjectW.restype = wintypes.HANDLE
    kernel.SetInformationJobObject.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD)
    kernel.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    handle = kernel.CreateJobObjectW(None, None)
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    info = _ExtendedLimits()
    info.limits.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    if (not kernel.SetInformationJobObject(handle, 9, ctypes.byref(info), ctypes.sizeof(info))
            or not kernel.AssignProcessToJobObject(handle, int(process._handle))):
        error = ctypes.WinError(ctypes.get_last_error())
        kernel.CloseHandle(handle)
        raise error
    return lambda: kernel.CloseHandle(handle)


def run_bundled_tool(arguments: list[str]) -> int:
    """打包版在应用初始化前调用。"""
    if not arguments:
        return 2
    if arguments[0] == "server-bench":
        from core.autotune.vendor import server_bench
        server_bench.main(arguments[1:])
    elif arguments[0] == "moe-cache-tune":
        from core.autotune.vendor import moe_cache_tune
        moe_cache_tune.main(arguments[1:])
    else:
        return 2
    return 0


def _script_command(name: str) -> list[str]:
    if getattr(sys, "frozen", False) or "__compiled__" in globals():
        return [sys.executable, "--autotune-tool", name]
    return [sys.executable, str(_VENDOR / f"{name.replace('-', '_')}.py")]


def _tool_environment() -> dict[str, str]:
    # 禁止继承可改变调优服务行为的 LLAMA_ARG_* 或主动开启自定义跟踪。
    blocked = ("LLAMA_ARG_", "LLAMA_API_KEY", "LLAMA_MOE_", "LLM_LAUNCHER_BENCH_KEY", "HF_TOKEN",
               "HUGGING_FACE_HUB_TOKEN", "OPENAI_API_KEY")
    return {key: value for key, value in os.environ.items() if not key.upper().startswith(blocked)}


def _model_identity(model_path: Path) -> list[tuple]:
    match = re.fullmatch(r"(.*)-\d{5}-of-(\d{5})\.gguf", model_path.name, re.I)
    paths = [model_path]
    if match:
        paths = [
            model_path.with_name(f"{match[1]}-{index:05d}-of-{match[2]}.gguf")
            for index in range(1, int(match[2]) + 1)
        ]
    identities = []
    for path in paths:
        stat = path.stat()
        identities.append((str(path), stat.st_size, stat.st_mtime_ns))
    return identities


def _plain_text(params: dict) -> bool:
    return not (params.get("router_mode") or params.get("embeddings") or params.get("mmproj_path")
                or params.get("spec_draft_model") or params.get("spec_type", "none") != "none")


def _layers(params: dict) -> str:
    value = params.get("n_gpu_layers", "auto")
    return "-1" if value in ("auto", None, "") else str(value)


def _bench_tuple(params: dict) -> tuple:
    return (int(params.get("batch_size", 2048)), int(params.get("ubatch_size", 512)),
            int(params.get("threads", -1)), params.get("flash_attn", "auto"))


def _common_args(params: dict, *, fit_layers=False) -> list[str]:
    args = ["-m", params["model_path"], "-c", str(params.get("context_size", 4096)),
            "-np", str(params.get("parallel", 1)), "-b", str(params.get("batch_size", 2048)),
            "-ub", str(params.get("ubatch_size", 512)), "-ctk", params.get("cache_type_k", "f16"),
            "-ctv", params.get("cache_type_v", "f16"), "-fa", params.get("flash_attn", "auto")]
    for key, flag, default in (
        ("load_mode", "-lm", "auto"), ("n_cpu_moe", "-ncmoe", 0), ("threads", "-t", -1),
        ("threads_batch", "-tb", -1), ("poll", "--poll", 50), ("act_type", "--act-type", "auto"),
    ):
        value = params.get(key, default)
        if value is not None and value != default:
            args.extend([flag, str(value)])
    if not fit_layers and _layers(params) != "-1":
        args.extend(["-ngl", _layers(params)])
    if params.get("no_kv_offload"):
        args.append("-nkvo")
    if params.get("kv_unified") is not None:
        args.append("--kv-unified" if params["kv_unified"] else "--no-kv-unified")
    if params.get("kv_unified") and params.get("kv_unified_preempt") is not None:
        args.append("--kv-unified-preempt" if params["kv_unified_preempt"] else "--no-kv-unified-preempt")
    return args


def _allowed(args: list[str], flags: set[str]) -> bool:
    return all(arg in flags for arg in args if re.fullmatch(r"--?[a-z][a-z0-9-]*", arg))


def _rectangles(indexed: list[tuple[int, tuple]]) -> list[list[int]]:
    """沿单个维度合并完整矩形，避免命令执行未获预算的交叉组合。"""
    by_values = {}
    for index, values in indexed:
        by_values.setdefault(values, index)
    groups = [tuple((value,) for value in values) for values in by_values]
    for dimension in range(len(_BENCH_FLAGS)):
        merged = {}
        for group in groups:
            key = group[:dimension] + group[dimension + 1:]
            merged.setdefault(key, []).extend(group[dimension])
        groups = [key[:dimension] + (tuple(sorted(values)),) + key[dimension:] for key, values in merged.items()]
    return [[by_values[values] for values in product(*group)] for group in groups]


class Tools:
    def __init__(self, params: dict, cancel: Event, data_dir: Path, log: Callable[[str], None]):
        self.params = params
        self.cancel = cancel
        self.data_dir = data_dir.resolve()
        self.log = log
        self.server = Path(params["server_path"])
        self.paths = {}
        self.options = {}
        self.info = {"server": None, "tools": {}, "runs": []}
        self.build = self._probe("llama-server", self.server)
        for name in _OPTIONS:
            self._probe(name, self.server.with_name(name + self.server.suffix))

        compatible = self.build and UPSTREAM_COMMIT.startswith(self.build[1])
        for name in ("server-bench", "moe-cache-tune"):
            available = bool(compatible)
            command = _script_command(name)
            if available:
                result = self._run(f"{name} --help", command + ["--help"], 15)
                expected = "--no-plots" if name == "server-bench" else "--max-mib"
                available = result.code == 0 and expected in result.output
            self.info["tools"][name] = {"available": available, "commit": UPSTREAM_COMMIT}
            if available:
                self.paths[name] = command
            else:
                self.log(f"{name}.py 不可用，将使用服务测试")

    def _check_cancel(self):
        if self.cancel.is_set():
            raise InterruptedError("自动调优已取消")

    def _run(self, label: str, argv: list[str], timeout: float, *, env=None, tree=False) -> _Run:
        self._check_cancel()
        start = time.monotonic()
        code = None
        expired = False
        try:
            self.data_dir.mkdir(parents=True, exist_ok=True)
            with TemporaryDirectory(prefix="autotune-tool-", dir=self.data_dir) as work:
                work = Path(work)
                startup = {}
                if os.name == "nt":
                    startup["creationflags"] = subprocess.CREATE_NO_WINDOW
                    if tree:
                        # MoE 服务用 CTRL_BREAK 写完跟踪文件，必须共享脚本的控制台。
                        config = subprocess.STARTUPINFO()
                        config.dwFlags |= subprocess.STARTF_USESHOWWINDOW
                        config.wShowWindow = subprocess.SW_HIDE
                        startup.update(startupinfo=config, creationflags=subprocess.CREATE_NEW_CONSOLE)
                else:
                    startup["start_new_session"] = True
                with (work / "stdout").open("w+b") as stdout, (work / "stderr").open("w+b") as stderr:
                    process = subprocess.Popen(
                        argv, cwd=work, stdin=subprocess.DEVNULL, stdout=stdout, stderr=stderr,
                        env=_tool_environment() if env is None else env, **startup,
                    )
                    close_job = None
                    try:
                        if tree and os.name == "nt":
                            close_job = _windows_job(process)
                        deadline = start + timeout
                        while process.poll() is None:
                            self._check_cancel()
                            left = deadline - time.monotonic()
                            if left <= 0:
                                expired = True
                                break
                            self.cancel.wait(min(0.1, left))
                    finally:
                        if close_job:
                            close_job()
                        elif os.name != "nt":
                            try:
                                os.killpg(process.pid, signal.SIGKILL)
                            except ProcessLookupError:
                                pass
                        elif process.poll() is None:
                            process.kill()
                        code = process.wait(timeout=10)
                    self._check_cancel()
                    stdout.seek(0)
                    stderr.seek(0)
                    result = _Run(stdout.read().decode("utf-8", errors="replace"),
                                  stderr.read().decode("utf-8", errors="replace"), code, expired)
        except InterruptedError:
            raise
        except (OSError, subprocess.SubprocessError) as exc:
            self.log(f"{label} 执行失败（{type(exc).__name__}），将使用服务测试")
            result = _Run()
        finally:
            self.info["runs"].append({"tool": label, "seconds": round(time.monotonic() - start, 3),
                                      "exit_code": code, "timeout": expired})
        if expired or result.code not in (0, None):
            reason = "超时" if expired else f"退出码 {result.code}"
            self.log(f"{label} {reason}，保留有效结果，缺失项交由服务测试")
        return result

    def _probe(self, name: str, path: Path) -> tuple[int, str] | None:
        self._check_cancel()
        if not path.is_absolute() or not path.is_file():
            self.log(f"{name} 未找到，将使用服务测试")
            self.info["tools"][name] = {"available": False}
            return None
        result = self._run(f"{name} --version", [str(path), "--version"], 10)
        build = _version(result.output + result.errors) if result.code == 0 else None
        help_result = self._run(f"{name} --help", [str(path), "--help"], 10) if build else _Run()
        help_text = help_result.output + help_result.errors
        flags = _flags(help_text)
        available = bool(build and help_result.code == 0)
        if name != "llama-server":
            available = bool(available and build == self.build and _OPTIONS[name] <= flags)
            if name in ("llama-bench", "llama-batched-bench"):
                available = available and "jsonl" in help_text
        info = {"available": available, "build": build[0] if build else None,
                "commit": build[1] if build else None, "flags": sorted(flags)}
        if name == "llama-server":
            self.info["server"] = info
        else:
            self.info["tools"][name] = info
        if available:
            self.paths[name] = str(path)
            self.options[name] = flags
        else:
            self.log(f"{name} 的构建或参数不兼容，将使用服务测试")
        return build

    def memory_estimate(self, params: dict) -> int | None:
        """只对单卡返回同一构建估计的自身开销，不用它代替实测最低余量。"""
        name = "llama-fit-params"
        if name not in self.paths or not _plain_text(params) or params.get("moe_cache_mib"):
            return None
        args = _common_args(params) + ["--fit-print", "on", "--log-jsonl"]
        if _layers(params) != "-1":
            args.extend(["-fit", "off"])
        if not _allowed(args, self.options[name]):
            return None
        result = self._run(name, [self.paths[name], *args], 60)
        if result.code == 0:
            for event in _json_rows(result.output + "\n" + result.errors):
                data = event.get("data")
                if not isinstance(data, dict):
                    continue
                rows = [r for r in data.get("rows", []) if isinstance(r, dict) and r.get("kind") == "device"]
                if len(rows) == 1 and type(rows[0].get("self")) is int and rows[0]["self"] > 0:
                    return rows[0]["self"]
        return None

    def fit(self, params=None) -> int | None:
        self._check_cancel()
        name = "llama-fit-params"
        params = params or self.params
        if name not in self.paths or not _plain_text(params):
            return None
        context = int(params.get("context_size", 4096))
        argv = _common_args(params, fit_layers=True) + ["-fitc", str(context)]
        if self.params.get("min_free_mib") is not None:
            argv += ["-fitt", str(self.params["min_free_mib"])]
        if context <= 0 or params.get("moe_cache_mib") or not _allowed(argv, self.options[name]):
            return None
        result = self._run(name, [self.paths[name], *argv], 120)
        if result.code != 0:
            return None
        for line in result.output.splitlines():
            match = re.fullmatch(r"\s*-c\s+(\d+)\s+-ngl\s+(-1|\d+)\s*", line)
            if match and int(match[1]) == context:
                if match[2] == "-1":
                    self.log("llama-fit-params 建议沿用自动卸载，无需额外尝试固定层数")
                    return None
                return int(match[2])
        self.log("llama-fit-params 未返回可完整回填的上下文及卸载建议")
        return None

    def _bench_args(self, configs: list[dict], scenario: str) -> tuple[list[str], tuple[int, int, int]]:
        params = configs[0]
        context = int(params.get("context_size", 4096))
        if scenario == "generate":
            generation = min(512, context // 2)
            depth = min(512, context - generation)
            depth, generation = self.params.get("bench_load", (depth, generation))
            prompt = 0
            workload = ["-p", "0", "-n", str(generation), "-d", str(depth)]
        else:
            generation = min(128, context // 4) if scenario == "long" else 0
            prompt = min(context - generation, 8192 if scenario == "long" else 2048)
            depth = 0
            prompt, generation = self.params.get("bench_load", (prompt, generation))
            workload = ["-p", str(prompt), "-n", "0"]
            if generation:
                workload = ["-p", "0", "-n", "0", "-pg", f"{prompt},{generation}"]
        args = ["-m", params["model_path"], "-o", "jsonl", "-r", "1", *workload,
                "-ngl", _layers(params), "-ctk", params.get("cache_type_k", "f16"),
                "-ctv", params.get("cache_type_v", "f16")]
        for key, flag, default in (("load_mode", "-lm", "auto"), ("n_cpu_moe", "-ncmoe", 0),
                                    ("no_kv_offload", "-nkvo", False), ("poll", "--poll", 50),
                                    ("act_type", "--act-type", "auto")):
            value = params.get(key)
            if value is not None and value != default:
                args += [flag, str(int(value) if isinstance(value, bool) else value)]
        if params.get("no_warmup"):
            args.append("--no-warmup")
        for flag, values in zip(_BENCH_FLAGS, zip(*map(_bench_tuple, configs))):
            if flag == "-t" and values[0] == -1:
                continue
            args += [flag, ",".join(map(str, dict.fromkeys(values)))]
        return args, (prompt, generation, depth)

    def _batched_args(self, params: dict):
        context = int(params.get("context_size", 4096))
        parallel = int(params.get("parallel", 1))
        per_slot = context // parallel if parallel else 0
        generation = min(64, per_slot // 4)
        prompts = sorted({min(per_slot - generation, n) for n in (128, 512)})
        if self.params.get("bench_load"):
            prompt, generation = self.params["bench_load"]
            prompts = [prompt]
        args = _common_args(params) + ["-fit", "off", "--output-format", "jsonl",
                                      "-npp", ",".join(map(str, prompts)), "-ntg", str(generation), "-npl", str(parallel)]
        return args, prompts if generation > 0 and parallel > 1 else [], generation, parallel

    def screen_groups(self, configs: list[dict], scenario: str) -> list[list[int]]:
        self._check_cancel()
        if scenario == "parallel":
            name = "llama-batched-bench"
            if name not in self.paths:
                return []
            eligible = []
            for index, params in enumerate(configs):
                if (not self._screen_supported(params) or params.get("no_warmup")
                        or _layers(params) == "-1"):
                    continue
                args, prompts, _, _ = self._batched_args(params)
                if prompts and _allowed(args, self.options[name]):
                    eligible.append([index])
            return eligible
        name = "llama-bench"
        if name not in self.paths or scenario not in ("chat", "long", "generate"):
            return []
        groups = {}
        for index, params in enumerate(configs):
            batch, ubatch, threads, fa = values = _bench_tuple(params)
            if (not self._screen_supported(params) or int(params.get("parallel", 1)) != 1
                    or params.get("threads_batch", -1) not in (-1, threads)
                    or params.get("kv_unified") is True or batch <= 0 or not 0 < ubatch <= batch
                    or fa not in _FA_VALUES):
                continue
            fixed = (params["model_path"], _layers(params), params.get("context_size", 4096),
                     params.get("load_mode", "auto"), params.get("n_cpu_moe", 0), params.get("no_kv_offload", False),
                     params.get("cache_type_k", "f16"), params.get("cache_type_v", "f16"),
                     params.get("act_type", "auto"), params.get("poll", 50), params.get("no_warmup", False),
                     threads == -1)
            groups.setdefault(fixed, []).append((index, values))
        eligible = []
        for indexed in groups.values():
            for group in _rectangles(indexed):
                if len(group) < 2:
                    continue
                candidates = [configs[index] for index in group]
                args, (prompt, _, depth) = self._bench_args(candidates, scenario)
                # 只限制本组有变化的批量维度，固定的逻辑批量不会掩盖物理批量差异。
                dimensions = [set(values) for values in zip(*map(_bench_tuple, candidates))]
                if any(len(values) > 1 and max(values) > max(prompt, depth) for values in dimensions[:2]):
                    continue
                if _allowed(args, self.options[name]):
                    eligible.append(group)
        return eligible

    def _screen_supported(self, params: dict) -> bool:
        return (_plain_text(params) and params.get("model_path") == self.params["model_path"]
                and params.get("server_path") == self.params["server_path"]
                and int(params.get("context_size", 4096)) >= 16
                and not (params.get("moe_cache_mib") or params.get("moe_cache_fit")
                         or params.get("moe_cache_cpu_share")))

    def screen(self, configs: list[dict], scenario: str) -> dict[int, float]:
        scores = {}
        for group in self.screen_groups(configs, scenario):
            if scenario == "parallel":
                index = group[0]
                score = self._screen_parallel(configs[index])
                if score is not None:
                    scores[index] = score
            else:
                scores.update(self._screen_single(configs, group, scenario))
        return scores

    def _screen_single(self, configs: list[dict], group: list[int], scenario: str) -> dict[int, float]:
        name = "llama-bench"
        args, workload = self._bench_args([configs[index] for index in group], scenario)
        result = self._run(name, [self.paths[name], *args], 180 + 60 * len(group))
        scores = {}
        for row in _json_rows(result.output):
            if tuple(row.get(key) for key in ("n_prompt", "n_gen", "n_depth")) != workload:
                continue
            score = _positive(row.get("avg_ts"))
            if score is None:
                continue
            for index in group:
                batch, ubatch, threads, fa = _bench_tuple(configs[index])
                if (row.get("n_batch") == batch and row.get("n_ubatch") == ubatch
                        and row.get("flash_attn") == _FA_VALUES[fa]
                        and (threads == -1 or row.get("n_threads") == threads)):
                    scores.setdefault(index, score)
        if len(scores) < len(group):
            self.log(f"{name} 返回 {len(scores)}/{len(group)} 组可比结果")
        return scores

    def _screen_parallel(self, params: dict) -> float | None:
        name = "llama-batched-bench"
        args, prompts, generation, parallel = self._batched_args(params)
        result = self._run(name, [self.paths[name], *args], 240)
        scores = {}
        for row in _json_rows(result.output):
            if (row.get("pp") not in prompts or row.get("tg") != generation or row.get("pl") != parallel
                    or row.get("is_pp_shared") != 0 or row.get("n_kv") != parallel * (row["pp"] + generation)
                    or row.get("n_kv_max", 0) < int(params.get("context_size", 4096))):
                continue
            duration = _positive(row.get("t"))
            if duration is not None:
                scores.setdefault(row["pp"], duration)
        if len(scores) != len(prompts):
            self.log(f"{name} 返回 {len(scores)}/{len(prompts)} 档可比负载")
            return None
        return len(prompts) * parallel * generation / sum(scores.values())

    def _pressure_load(self) -> tuple[int, int, int, int]:
        parallel = int(self.params.get("parallel", 1))
        context = int(self.params.get("context_size", 4096))
        per_slot = context // max(parallel, 1)
        return parallel, parallel * 4, min(256, per_slot - 32), 32

    def can_pressure(self, url: str) -> bool:
        self._check_cancel()
        if "server-bench" not in self.paths or not _plain_text(self.params):
            return False
        try:
            parsed = urlsplit(url.rstrip("/"))
            local = (parsed.scheme == "http" and parsed.hostname in {"127.0.0.1", "::1"}
                     and bool(parsed.port) and parsed.username is None and parsed.password is None
                     and not (parsed.path or parsed.query or parsed.fragment))
        except ValueError:
            return False
        parallel, _, prompt, _ = self._pressure_load()
        return bool(local and parallel >= 4 and prompt >= 128)

    def pressure(self, url: str, api_key: str = "") -> float | None:
        if not self.can_pressure(url):
            return None
        parallel, requests, prompt, generation = self._pressure_load()
        env = _tool_environment()
        env["LLAMA_ARG_N_PARALLEL"] = str(parallel)
        if api_key:
            env["LLM_LAUNCHER_BENCH_KEY"] = api_key
        args = self.paths["server-bench"] + [
            "--launcher-jsonl", "--path_server", url.rstrip("/"), "--prompt_source", f"rng-{prompt}-{prompt}",
            "--n_prompts", str(requests), "--n_predict", str(generation), "--n_predict_min", str(generation),
            "--seed_offset", "137",
        ]
        result = self._run("server-bench.py", args, 240, env=env)
        if result.code == 0:
            for row in _json_rows(result.output):
                if (row.get("requests") == requests and row.get("parallel") == parallel
                        and row.get("prompt_tokens") == requests * prompt
                        and row.get("generated_tokens") == requests * generation and _positive(row.get("duration"))):
                    return _positive(row.get("tokens_per_second"))
        self.log("server-bench.py 未返回完整请求和 token 计数，将使用内置客户端")
        return None

    def _moe_plan(self):
        name = "moe-cache-tune"
        params = self.params
        if (name not in self.paths or not {"--moe-cache-mib", "--moe-cache-cpu-share", "-fit", "--no-mmproj"}
                <= self.options.get("llama-server", set()) or not _plain_text(params)
                or int(params.get("moe_experts") or 0) <= 0 or int(params.get("n_cpu_moe") or 0) <= 0
                or int(params.get("context_size", 4096)) // max(int(params.get("parallel", 1)), 1) < 512
                or params.get("moe_cache_fit") or _layers(params) == "0"):
            return None
        reserve = max(512, int(params.get("min_free_mib") or 0))
        argv = _common_args(params) + ["-fit", "off", "--no-mmproj"]
        if params.get("no_warmup"):
            argv.append("--no-warmup")
        if not _allowed(argv, self.options["llama-server"]):
            return None
        command = [str(self.server), *argv]
        try:
            model = _model_identity(Path(params["model_path"]))
            engine = [self.server, *sorted(self.server.parent.glob("*.dll"))]
            binaries = []
            for path in engine:
                stat = path.stat()
                binaries.append((path.name, stat.st_size, stat.st_mtime_ns))
        except OSError:
            return None
        env_keys = ("CUDA_VISIBLE_DEVICES", "HIP_VISIBLE_DEVICES", "ROCR_VISIBLE_DEVICES",
                    "GGML_VK_VISIBLE_DEVICES", "ONEAPI_DEVICE_SELECTOR", "ZE_AFFINITY_MASK")
        identity = (str(self.server), self.build, UPSTREAM_COMMIT, model, binaries, command, reserve,
                    {key: os.environ.get(key) for key in env_keys}, params.get("device"), params.get("devices"))
        digest = sha256(json.dumps(identity, sort_keys=True, default=str).encode("utf-8")).hexdigest()
        return command, reserve, self.data_dir / "moe-calibration" / digest

    @staticmethod
    def _moe_cached_cap(directory: Path) -> int:
        try:
            cap = int(json.loads((directory / "launcher.json").read_text(encoding="utf-8"))["cap"])
            runs = list(directory.glob("run-*.json"))
            if cap < 128 or len(runs) != 6 or any(not path.with_suffix(".trace").is_file()
                                                  or not path.with_suffix(".log").is_file() for path in runs):
                return 0
            return cap
        except (OSError, ValueError, KeyError, TypeError):
            return 0

    def _moe_memory_cap(self, reserve: int) -> int:
        name = "llama-fit-params"
        if name not in self.paths:
            return 0
        args = _common_args(self.params) + ["--fit-print", "on", "--log-jsonl", "-fit", "off"]
        if not _allowed(args, self.options[name]):
            return 0
        result = self._run("llama-fit-params --fit-print", [self.paths[name], *args], 120)
        if result.code != 0:
            return 0
        for row in _json_rows(result.output):
            payload = row.get("data")
            if row.get("type") != "fit_memory_breakdown" or not isinstance(payload, dict):
                continue
            if payload.get("unit") != "MiB" or not isinstance(payload.get("rows"), list):
                continue
            devices = [r for r in payload["rows"] if isinstance(r, dict) and r.get("kind") == "device"]
            if devices and all(isinstance(r.get("free"), int) and isinstance(r.get("self"), int) for r in devices):
                return min(r["free"] - r["self"] for r in devices) - reserve
        return 0

    def moe_cost(self) -> int | None:
        self._check_cancel()
        plan = self._moe_plan()
        if plan is None:
            return None
        if self._moe_cached_cap(plan[2]):
            return 0
        if "llama-fit-params" in self.paths and {"--fit-print", "--log-jsonl"} <= self.options["llama-fit-params"]:
            return 6
        return None

    def _moe_result(self, command, reserve, directory, cap, calibration_budget):
        args = self.paths["moe-cache-tune"] + [
            "--launcher-jsonl", "--out", str(directory), "--max-mib", str(cap), "--reserve-mib", str(reserve),
            "--max-calibrations", str(calibration_budget), "--", *command,
        ]
        result = self._run("moe-cache-tune.py", args, 1800 if calibration_budget else 180, tree=True)
        if result.code == 0:
            for row in _json_rows(result.output):
                size = row.get("moe_cache_mib")
                share = row.get("moe_cache_cpu_share")
                error = row.get("fit_error")
                if (type(size) is int and 0 < size <= cap and isinstance(share, (int, float)) and 0 <= share <= 1
                        and isinstance(error, (int, float)) and 0 <= error <= 0.1
                        and _positive(row.get("predicted_tps"))):
                    return {"moe_cache_mib": size, "moe_cache_cpu_share": share}
        self.log("moe-cache-tune.py 没有通过拟合并满足容量的建议")
        return {}

    def moe(self) -> dict:
        self._check_cancel()
        plan = self._moe_plan()
        if plan is None:
            return {}
        command, reserve, directory = plan
        cap = self._moe_cached_cap(directory)
        if cap:
            self.info["moe_calibration_reused"] = True
            return self._moe_result(command, reserve, directory, cap, 0)
        cap = self._moe_memory_cap(reserve)
        if cap < 128:
            self.log("无法确认两档 MoE 校准缓存所需的显存余量，将直接测试服务")
            return {}
        try:
            directory.parent.mkdir(parents=True, exist_ok=True)
            with TemporaryDirectory(prefix="calibration-", dir=directory.parent) as staging:
                out = Path(staging) / "runs"
                result = self._moe_result(command, reserve, out, cap, 6)
                if result:
                    (out / "launcher.json").write_text(json.dumps({"cap": cap}), encoding="utf-8")
                    if not directory.exists():
                        out.rename(directory)
                return result
        except OSError as exc:
            if isinstance(exc, InterruptedError):
                raise
            self.log("MoE 校准记录不可写，将直接测试服务")
            return {}
