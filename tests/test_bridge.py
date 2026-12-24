"""核对异步事件到 Qt 界面的信号及线程。"""

import sys
from threading import get_ident
from unittest.mock import Mock

import pytest

from core.events import EVENT_LOG_LINE, EVENT_STATS_UPDATE, EVENT_STATUS_CHANGED
from ui.bridge import AppBridge


def test_日志状态和监控数据映射到各自的信号(qapp, bus):
    bridge = AppBridge(bus)
    logs, statuses, stats = [], [], []
    bridge.log_line.connect(logs.append)
    bridge.status_changed.connect(statuses.append)
    bridge.stats_update.connect(stats.append)

    bus.emit(EVENT_LOG_LINE, line="hello")
    bus.emit(EVENT_STATUS_CHANGED, status="running", old_status="stopped")
    bus.emit(EVENT_STATS_UPDATE, cpu=12.5, memory=1024)
    bus.flush()
    qapp.processEvents()

    assert logs == ["hello"]
    assert statuses == ["running"]
    assert stats == [{"cpu": 12.5, "memory": 1024}]


@pytest.mark.skipif(sys.platform != "win32", reason="托盘依赖 Windows 注册表")
def test_普通回调走派发线程而托盘在界面线程更新(qapp, bus, monkeypatch):
    from ui.widgets.tray_icon import TrayIcon

    bridge = AppBridge(bus)
    monkeypatch.setattr(TrayIcon, "show", lambda self: None)
    tray = TrayIcon(None, Mock(), bridge)
    updates, callbacks = [], []
    monkeypatch.setattr(tray, "setToolTip", lambda text: updates.append((get_ident(), text)))
    bus.on(EVENT_STATUS_CHANGED, lambda **data: callbacks.append(get_ident()))
    try:
        bus.emit(EVENT_STATUS_CHANGED, status="running")
        bus.flush()
        assert len(callbacks) == 1 and callbacks[0] != get_ident()
        assert not updates
        qapp.processEvents()
        assert updates == [(get_ident(), "LLM Launcher — 运行中")]
    finally:
        tray.deleteLater()
