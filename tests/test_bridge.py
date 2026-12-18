"""tests/test_bridge.py — AppBridge 单元测试"""

import sys
import pytest
from PySide6.QtWidgets import QApplication


@pytest.fixture(scope="session")
def qt_app():
    app = QApplication.instance() or QApplication(sys.argv)
    return app


def test_bridge_emits_log_line(qt_app):
    from core.events import EventBus, EVENT_LOG_LINE
    from ui.bridge import AppBridge

    bus = EventBus()
    bridge = AppBridge(bus)
    received = []
    bridge.log_line.connect(received.append)
    bus.emit(EVENT_LOG_LINE, line="hello")
    bus.flush()
    qt_app.processEvents()
    assert received == ["hello"]


def test_bridge_emits_status_changed(qt_app):
    from core.events import EventBus, EVENT_STATUS_CHANGED
    from ui.bridge import AppBridge

    bus = EventBus()
    bridge = AppBridge(bus)
    received = []
    bridge.status_changed.connect(received.append)
    bus.emit(EVENT_STATUS_CHANGED, status="running", old_status="stopped")
    bus.flush()
    qt_app.processEvents()
    assert received == ["running"]


def test_bridge_emits_stats_update(qt_app):
    from core.events import EventBus, EVENT_STATS_UPDATE
    from ui.bridge import AppBridge

    bus = EventBus()
    bridge = AppBridge(bus)
    received = []
    bridge.stats_update.connect(received.append)
    bus.emit(EVENT_STATS_UPDATE, cpu=12.5, memory=1024)
    bus.flush()
    qt_app.processEvents()
    assert len(received) == 1
    assert received[0]["cpu"] == 12.5
    assert received[0]["memory"] == 1024


@pytest.mark.skipif(sys.platform != "win32", reason="托盘依赖 Windows 注册表")
def test_普通回调走派发线程而托盘在界面线程更新(qt_app, monkeypatch):
    from threading import get_ident
    from unittest.mock import Mock
    from core.events import EventBus, EVENT_STATUS_CHANGED
    from ui.bridge import AppBridge
    from ui.widgets.tray_icon import TrayIcon

    bus = EventBus()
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
        qt_app.processEvents()
        assert updates == [(get_ident(), "LLM Launcher — 运行中")]
    finally:
        bus.stop()
        tray.deleteLater()
