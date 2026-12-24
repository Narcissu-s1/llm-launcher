"""本机设备采样、文件身份和可中断的调优记录。"""

import json
import os
import platform
import re
import subprocess
import threading
import time
from pathlib import Path
from uuid import uuid4

import psutil


def files(params):
    """逐卷核对文件身份，同名模型、替换后的引擎及辅助模型不能复用结论。"""
    items = []
    for key in ("model_path", "server_path", "spec_draft_model", "mmproj_path", "chat_template_file"):
        if not params.get(key) or (key == "spec_draft_model" and params.get("spec_type") == "none"):
            continue
        path = Path(params[key]).resolve()
        match = re.fullmatch(r"(.+)-(\d{5})-of-(\d{5})\.gguf", path.name, re.I)
        paths = [path]
        if match:
            paths = [path.with_name(f"{match[1]}-{i:05d}-of-{match[3]}.gguf")
                     for i in range(1, int(match[3]) + 1)]
            if path not in paths or any(not p.is_file() for p in paths):
                raise ValueError("模型分卷缺失，无法核实模型身份")
        for part in paths:
            stat = part.stat()
            items.append([str(part), stat.st_size, stat.st_mtime_ns])
    return items


def check_environment():
    """正式启动继承环境变量。存在面板外的引擎参数时，不能证明调优命令可复现。"""
    isolated = {"LLAMA_ARG_HOST", "LLAMA_ARG_PORT", "LLAMA_ARG_API_KEY", "LLAMA_ARG_ALIAS"}
    overrides = [k for k, v in os.environ.items()
                 if v and k.upper().startswith("LLAMA_ARG_") and k.upper() not in isolated]
    if overrides:
        raise ValueError("启动环境含面板外参数 " + "、".join(sorted(overrides)) +
                         "。请在启动器进程中移除这些覆盖后重新调优。")


def _output(args):
    try:
        return subprocess.check_output(
            args, text=True, encoding="utf-8", errors="replace", stderr=subprocess.STDOUT,
            timeout=3, creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
    except (OSError, subprocess.SubprocessError):
        return ""


def devices():
    output = _output(["nvidia-smi", "--query-gpu=uuid,name,memory.total,memory.free,driver_version,pci.bus_id",
                      "--format=csv,noheader,nounits"])
    result = []
    for line in output.splitlines():
        fields = [field.strip() for field in line.split(",")]
        if len(fields) == 6 and fields[2].isdigit() and fields[3].isdigit():
            result.append(dict(uuid=fields[0], name=fields[1], total_mib=int(fields[2]),
                               free_mib=int(fields[3]), driver=fields[4], pci_bus_id=fields[5]))
    return result


def _pci_address(value):
    match = re.fullmatch(r"([0-9a-f]{4,8}):([0-9a-f]{2}):([0-9a-f]{2})\.([0-7])", str(value), re.I)
    return tuple(int(part, 16) for part in match.groups()) if match else None


def hardware(gpus):
    return {"cpu": platform.processor(), "logical_cores": psutil.cpu_count(),
            "gpu": [{k: v for k, v in g.items() if k != "free_mib"} for g in gpus]}


def engine_version(path):
    output = _output([path, "--version"])
    return next((s.strip() for s in output.splitlines() if "version:" in s.lower()), "版本未知")


def free_memory(gpus):
    return min((g["free_mib"] for g in gpus), default=None)


class MemorySampler:
    """按整卡采样。缺少计数器时保留未知值，不推测进程独占量。"""

    def __init__(self, gpus):
        self.gpus = hardware(gpus)["gpu"]
        self.minimum = None
        self.by_device = {}
        self.failed = False
        self._failed_devices = set()
        self._lock = threading.Lock()
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True)

    def sample(self):
        with self._lock:
            current = devices()
            identities = {gpu["uuid"]: gpu for gpu in hardware(current)["gpu"]}
            for gpu in self.gpus:
                uid = gpu["uuid"]
                if identities.get(uid) != gpu:
                    self._failed_devices.add(uid)
            self.failed |= bool(self._failed_devices) or len(identities) != len(self.gpus)
            for gpu in current:
                uid, value = gpu["uuid"], gpu["free_mib"]
                self.by_device[uid] = min(value, self.by_device.get(uid, value))
            free = free_memory(current)
            if free is not None:
                self.minimum = free if self.minimum is None else min(free, self.minimum)

    def minimum_for(self, effective):
        """按已确认参与推理的 PCI 设备取采样最低空闲量。"""
        addresses = effective.get("gpu_pci")
        if effective.get("unmapped_gpu") or not addresses:
            return None
        with self._lock:
            minima = []
            for address in addresses:
                pci = _pci_address(address)
                if pci is None:
                    return None
                matches = [gpu["uuid"] for gpu in self.gpus if _pci_address(gpu.get("pci_bus_id")) == pci]
                if len(matches) != 1 or matches[0] in self._failed_devices or matches[0] not in self.by_device:
                    return None
                minima.append(self.by_device[matches[0]])
            return min(minima)

    def _run(self):
        while not self.stop.wait(0.35):
            self.sample()

    def __enter__(self):
        if self.gpus:
            self.thread.start()
        return self

    def __exit__(self, *_):
        if self.gpus:
            self.stop.set()
            self.thread.join()


def _save(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
    tmp.replace(path)


class RunLog:
    def __init__(self, folder, environment, settings):
        folder = Path(folder)
        folder.mkdir(parents=True, exist_ok=True)
        self.path = folder / f"run-{time.strftime('%Y%m%d-%H%M%S')}-{uuid4().hex[:8]}.json"
        self.data = dict(status="running", pid=os.getpid(), started=time.time(), environment=environment,
                         settings=settings, trials=[], events=[], samples_version=2)
        self.costs = {}
        self.hints = {}
        for path in sorted(folder.glob("run-*.json"), reverse=True):
            try:
                old = json.loads(path.read_text(encoding="utf-8"))
                if not isinstance(old, dict):
                    continue
                if old.get("status") == "running" and not psutil.pid_exists(int(old["pid"])):
                    old["status"] = "interrupted"
                    _save(path, old)
                env = old.get("environment", {})
                if (old.get("samples_version") == 2 and isinstance(env, dict)
                        and env.get("version") == environment.get("version") and env.get("files") == environment["files"]
                        and env.get("hardware") == environment["hardware"]
                        and old.get("settings") == settings and isinstance(old.get("costs"), dict)):
                    for item in old.get("items", []):
                        if not isinstance(item, dict):
                            continue
                        gain = item.get("gain")
                        duration = item.get("elapsed_s")
                        if (type(gain) in (int, float) and type(duration) in (int, float)
                                and duration > 0 and gain > 0 and isinstance(item.get("parameter"), str)):
                            self.hints.setdefault(item["parameter"], gain / duration)
                    for name, seconds in old["costs"].items():
                        if type(seconds) in (float, int) and 0 < seconds < 86400:
                            self.costs.setdefault(name, seconds)
            except (ValueError, OSError, KeyError, TypeError, OverflowError):
                continue
        self.data["costs"] = self.costs
        self.save()

    def save(self):
        _save(self.path, self.data)
