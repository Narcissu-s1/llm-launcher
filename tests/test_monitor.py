from subprocess import TimeoutExpired
from threading import Event
from unittest.mock import Mock, patch

import psutil
from PySide6.QtCore import Qt

from ui.widgets.monitor_panel import MonitorPanel, _MonitorWorker, _gpu_stats


def test_GPU检测失败时不崩溃():
    """找不到驱动工具后停止反复创建进程，超时则在下次采样重试。"""
    worker = _MonitorWorker(lambda: None)
    with patch("subprocess.check_output", side_effect=[
        TimeoutExpired("nvidia-smi", 2), b"0, 6144, 24576", FileNotFoundError,
    ]) as query:
        assert "gpu_util" not in worker._collect()
        assert worker._collect()["gpu_util"] == 0
        for _ in range(2):
            stats = worker._collect()
            assert "gpu_util" not in stats
            assert "vram_used_mb" not in stats
        assert query.call_count == 3


def test_多卡取最忙利用率且显存读数完整才合计():
    stats = _gpu_stats("12, 1024, 8192\r\n83, 1536, 16384\r\n")
    assert stats["gpu_util"] == 83
    assert stats["vram_used_mb"] == 2560
    assert stats["vram_total_mb"] == 24576

    partial = _gpu_stats("N/A, 512, 4096\n24, N/A, 8192")
    assert partial["gpu_util"] == 24
    assert "vram_used_mb" not in partial and "vram_total_mb" not in partial
    assert partial["gpus"] == [(None, 512, 4096), (24, None, None)]
    assert _gpu_stats("bad input") == {}


def test_复用进程计时基准且切换PID后首样本不显示假零():
    pid = 42
    worker = _MonitorWorker(lambda: pid)
    first = Mock(pid=pid)
    first.cpu_percent.side_effect = [0, 160]
    first.memory_info.return_value.rss = 400 * 1024**2
    second = Mock(pid=55)
    second.cpu_percent.side_effect = [0, psutil.NoSuchProcess(55)]
    second.memory_info.return_value.rss = 800 * 1024**2
    with (
        patch("psutil.Process", side_effect=[first, second]) as process,
        patch("psutil.cpu_count", return_value=8),
        patch("subprocess.check_output", side_effect=FileNotFoundError),
    ):
        initial = worker._collect()
        assert "cpu_proc" not in initial and initial["mem_proc_mb"] == 400
        assert worker._collect()["cpu_proc"] == 20
        pid = 55
        changed = worker._collect()
        assert "cpu_proc" not in changed and changed["mem_proc_mb"] == 800
        assert "cpu_proc" not in worker._collect()
        assert process.call_count == 2


def test_监控卡片保留有限历史并区分缺测和真实零值(qapp):
    panel = MonitorPanel(Mock(pid=None))
    stats = dict(cpu_sys=20, cpu_proc=1.2, mem_used_gb=12, mem_total_gb=32,
                 mem_proc_mb=320, gpu_util=0, vram_used_mb=2048, vram_total_mb=8192)
    for _ in range(60):
        panel._update(stats)
    assert "进程 1.2%" in panel._cpu_card._sub.text()
    assert "320 MB" in panel._ram_card._sub.text()
    assert panel._gpu_card._val.text() == "0%"
    assert len(panel._cpu_card._trend.history) == 48
    assert panel._vram_card._trend.history[-1] == 25
    assert "可用 6.0 GB" in panel._vram_card._sub.text()
    panel._update(_gpu_stats("12, 1024, 8192\n83, 1536, 16384"))
    assert "GPU 1" in panel._gpu_card.toolTip()
    assert "合计可用" in panel._vram_card._sub.text()
    panel._update({"cpu_sys": 0})
    for card in (panel._gpu_card, panel._vram_card):
        assert card._val.text() == "—"
        assert not card._trend.history
    panel.close()


def test_监控窗口窄屏换行且隐藏暂停关闭退出(qapp):
    panel = MonitorPanel(Mock(pid=None))
    worker = panel._worker
    sampled = Event()

    # 等统计结果已经发往界面再处理事件，避免采集函数返回前就检查空卡片。
    worker.stats_ready.connect(lambda _: sampled.set(), Qt.ConnectionType.DirectConnection)
    with patch.object(worker, "_collect", return_value={"cpu_sys": 45}):
        try:
            assert not worker.isRunning()
            panel.resize(760, 120)
            panel.show()
            assert sampled.wait(2)
            qapp.processEvents()
            assert panel._cpu_card._val.text() == "45.0%"
            assert panel._cpu_card.y() == panel._gpu_card.y()
            panel.resize(500, 220)
            qapp.processEvents()
            assert panel._cpu_card.y() < panel._gpu_card.y()
            panel.hide()
            assert not worker._visible.is_set()
            panel.show()
            assert worker._visible.is_set()
        finally:
            panel.close()
        assert not worker.isRunning()
