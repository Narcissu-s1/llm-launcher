"""后台采集系统资源，监控卡片只保留最近一段可见期间的采样。"""

import subprocess
from collections import deque
from threading import Event

import psutil
from PySide6.QtCore import QPointF, QRectF, Qt, QThread, Signal
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QApplication, QFrame, QGridLayout, QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget,
)


def _format_bytes(n: int) -> str:
    """将字节数格式化为人类可读字符串。"""
    if n >= 1024 ** 3:
        return f"{n / 1024 ** 3:.2f} GB"
    if n >= 1024 ** 2:
        return f"{n / 1024 ** 2:.2f} MB"
    if n >= 1024:
        return f"{n / 1024:.2f} KB"
    return f"{n} B"


def _gpu_stats(output: str) -> dict:
    """逐卡解析。利用率显示最忙的卡，显存仅在各卡读数齐全时合计。"""
    devices = []
    for line in output.splitlines():
        fields = [part.strip() for part in line.split(",")]
        if len(fields) != 3:
            continue
        util, used, total = (int(field) if field.isdecimal() else None for field in fields)
        if util is not None and util > 100:
            util = None
        if not total or used is None or used > total:
            used = total = None
        devices.append((util, used, total))

    if not devices:
        return {}
    stats = {"gpus": devices}
    utils = [util for util, _, _ in devices if util is not None]
    if utils:
        stats["gpu_util"] = max(utils)
    if all(total for _, _, total in devices):
        stats["vram_used_mb"] = sum(used for _, used, _ in devices)
        stats["vram_total_mb"] = sum(total for _, _, total in devices)
    return stats


class _MonitorWorker(QThread):
    stats_ready = Signal(dict)

    def __init__(self, pid_getter):
        super().__init__()
        self._pid_getter = pid_getter
        self._process = None
        self._visible = Event()
        self._stopped = Event()
        self._gpu_available = True

    def resume(self):
        self._visible.set()
        if not self.isRunning():
            self._stopped.clear()
            self.start()

    def pause(self):
        self._visible.clear()

    def run(self):
        while not self._stopped.is_set():
            self._visible.wait()
            if self._stopped.is_set():
                break
            # 重新显示窗口时重建采样基准，排除托盘隐藏期间的平均占用。
            self._process = None
            psutil.cpu_percent(interval=None)
            self._stopped.wait(0.1)
            while self._visible.is_set() and not self._stopped.is_set():
                stats = self._collect()
                if self._visible.is_set() and not self._stopped.is_set():
                    self.stats_ready.emit(stats)
                self._stopped.wait(1)

    def stop(self):
        self._stopped.set()
        self._visible.set()
        self.wait()

    def _collect(self) -> dict:
        stats = {"cpu_sys": psutil.cpu_percent(interval=None)}
        pid = self._pid_getter()
        if not pid:
            self._process = None
        else:
            try:
                # 每次新建 Process 会丢失 CPU 计时基准，首个样本只用于初始化。
                first = self._process is None or self._process.pid != pid
                if first:
                    self._process = psutil.Process(pid)
                usage = self._process.cpu_percent(interval=None)
                if not first:
                    stats["cpu_proc"] = usage / (psutil.cpu_count() or 1)
                stats["mem_proc_mb"] = self._process.memory_info().rss / 1024**2
            except psutil.Error:
                self._process = None

        vm = psutil.virtual_memory()
        stats["mem_used_gb"] = vm.used / 1024**3
        stats["mem_total_gb"] = vm.total / 1024**3
        stats["mem_available_gb"] = vm.available / 1024**3
        stats["mem_pct"] = vm.percent
        if self._gpu_available:
            try:
                output = subprocess.check_output(
                    ["nvidia-smi", "--query-gpu=utilization.gpu,memory.used,memory.total",
                     "--format=csv,noheader,nounits"],
                    timeout=2, stderr=subprocess.DEVNULL,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                stats.update(_gpu_stats(output.decode(errors="replace")))
            except FileNotFoundError:
                self._gpu_available = False
            except (OSError, subprocess.SubprocessError):
                pass
        return stats


class _Trend(QWidget):
    """固定 0–100% 纵轴，末点和底部占用条都表示本次读数。"""

    def __init__(self, accent: str):
        super().__init__()
        self.history = deque(maxlen=48)
        self._accent = QColor(accent)
        self.setMinimumHeight(22)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def add_sample(self, pct):
        if pct is None:
            self.history.clear()
        else:
            self.history.append(max(0, min(100, pct)))
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#e8eef6"))
        bar = QRectF(0, self.height() - 3, self.width(), 3)
        painter.drawRoundedRect(bar, 1.5, 1.5)
        if not self.history:
            return

        current = self.history[-1]
        bar.setWidth(bar.width() * current / 100)
        painter.setBrush(QColor("#dc5252") if current >= 80 else self._accent)
        painter.drawRoundedRect(bar, 1.5, 1.5)

        baseline = self.height() - 10
        step = (self.width() - 6) / max(7, len(self.history) - 1)
        start = self.width() - 3 - step * (len(self.history) - 1)
        path = QPainterPath()
        for index, pct in enumerate(self.history):
            point = QPointF(start + step * index, baseline - (baseline - 3) * pct / 100)
            if index == 0:
                path.moveTo(point)
            else:
                path.lineTo(point)
        area = QPainterPath(path)
        area.lineTo(point.x(), baseline)
        area.lineTo(start, baseline)
        gradient = QLinearGradient(0, 0, 0, baseline)
        tint = QColor(self._accent)
        tint.setAlpha(65)
        gradient.setColorAt(0, tint)
        tint.setAlpha(8)
        gradient.setColorAt(1, tint)
        painter.fillPath(area, gradient)
        painter.strokePath(path, QPen(self._accent, 1.7))
        painter.setBrush(self._accent)
        painter.drawEllipse(point, 2.4, 2.4)


class _StatCard(QFrame):
    def __init__(self, label: str, accent: str):
        super().__init__()
        self.setObjectName("statCard")
        self.setStyleSheet(
            "QFrame#statCard { background: #fff; border: 1px solid #dfe7f1; border-radius: 8px; }"
        )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(11, 7, 11, 8)
        layout.setSpacing(3)
        header = QHBoxLayout()
        name = QLabel(label)
        name.setStyleSheet(f"font-size: 12px; font-weight: 700; color: {accent};")
        self._val = QLabel("—")
        self._val.setStyleSheet("font-size: 19px; font-weight: 700; color: #142641;")
        self._val.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self._val.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        header.addWidget(name)
        header.addWidget(self._val, 1)
        layout.addLayout(header)
        self._sub = QLabel("等待采样")
        self._sub.setStyleSheet("font-size: 11px; color: #53647a;")
        self._sub.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        layout.addWidget(self._sub)
        self._trend = _Trend(accent)
        layout.addWidget(self._trend)

    def set_reading(self, text: str, pct, detail: str = "", tooltip: str = ""):
        self._val.setText(text)
        self._trend.add_sample(pct)
        if not detail and self._trend.history:
            detail = f"近期峰值 {max(self._trend.history):.0f}%"
        self._sub.setText(detail)
        self.setToolTip(tooltip or detail)


class MonitorPanel(QWidget):
    def __init__(self, supervisor):
        super().__init__()
        self._grid = QGridLayout(self)
        self._grid.setContentsMargins(12, 8, 12, 8)
        self._grid.setSpacing(8)
        self._cpu_card = _StatCard("CPU", "#2563eb")
        self._ram_card = _StatCard("RAM", "#2563eb")
        self._gpu_card = _StatCard("GPU", "#0d9488")
        self._vram_card = _StatCard("VRAM", "#0d9488")
        self._cards = (self._cpu_card, self._ram_card, self._gpu_card, self._vram_card)
        self._columns = 0
        self._arrange(4)

        self._worker = _MonitorWorker(lambda: supervisor.pid)
        self._worker.setParent(self)
        self._worker.stats_ready.connect(self._update)
        self.destroyed.connect(self._worker.stop)
        QApplication.instance().aboutToQuit.connect(self._worker.stop)

    def _arrange(self, columns):
        if self._columns == columns:
            return
        self._columns = columns
        for index, card in enumerate(self._cards):
            self._grid.addWidget(card, index // columns, index % columns)
        for col in range(4):
            self._grid.setColumnStretch(col, int(col < columns))

    def resizeEvent(self, event):
        self._arrange(2 if self.width() < 680 else 4)
        super().resizeEvent(event)

    def showEvent(self, event):
        self._worker.resume()
        super().showEvent(event)

    def hideEvent(self, event):
        self._worker.pause()
        for card in self._cards:
            card._trend.add_sample(None)
        super().hideEvent(event)

    def closeEvent(self, event):
        self._worker.stop()
        super().closeEvent(event)

    def _update(self, stats: dict):
        cpu = stats.get("cpu_sys")
        proc = stats.get("cpu_proc")
        cpu_detail = f"进程 {proc:.1f}%" if proc is not None else ""
        self._cpu_card.set_reading(f"{cpu:.1f}%" if cpu is not None else "—", cpu, cpu_detail)

        used = stats.get("mem_used_gb")
        total = stats.get("mem_total_gb")
        if used is not None and total:
            available = stats.get("mem_available_gb", total - used)
            pct = stats.get("mem_pct", used / total * 100)
            detail = f"可用 {available:.1f} GB"
            proc_mb = stats.get("mem_proc_mb")
            if proc_mb is not None:
                memory = f"{proc_mb:.0f} MB" if proc_mb < 1024 else f"{proc_mb / 1024:.1f} GB"
                detail += f" · 进程 {memory}"
            self._ram_card.set_reading(
                f"{used:.1f} GB", pct, detail, f"内存 {used:.1f} / {total:.1f} GB（{pct:.1f}%）\n{detail}"
            )
        else:
            self._ram_card.set_reading("—", None, "暂无内存读数")

        devices = stats.get("gpus", [])
        lines = []
        for index, (util, used_mb, total_mb) in enumerate(devices):
            level = f"{util}%" if util is not None else "—"
            memory = f"{used_mb / 1024:.1f} / {total_mb / 1024:.1f} GB" if total_mb else "—"
            lines.append(f"GPU {index}    {level}    显存 {memory}")
        tooltip = "\n".join(lines)
        gpu = stats.get("gpu_util")
        if gpu is not None:
            detail = f"{len(devices)} 张卡 · 最高读数" if len(devices) > 1 else ""
            self._gpu_card.set_reading(f"{gpu}%", gpu, detail, tooltip)
        else:
            self._gpu_card.set_reading("—", None, "暂无 GPU 读数", tooltip)

        if stats.get("vram_used_mb") is not None and stats.get("vram_total_mb"):
            used = stats["vram_used_mb"] / 1024
            total = stats["vram_total_mb"] / 1024
            prefix = "合计可用" if len(devices) > 1 else "可用"
            detail = f"{prefix} {total - used:.1f} GB · 共 {total:.1f} GB"
            self._vram_card.set_reading(f"{used:.1f} GB", used / total * 100, detail, tooltip)
        else:
            self._vram_card.set_reading("—", None, "暂无显存读数", tooltip)
