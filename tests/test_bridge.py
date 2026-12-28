"""核对异步事件到 Qt 界面的信号及线程。"""

import sys
from threading import get_ident
from unittest.mock import Mock, patch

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


@pytest.mark.integration
def test_状态栏显示已启动的模型和本机接口地址(launcher_window):
    window = launcher_window
    window._supervisor._pid = 123
    window._supervisor._running_params = dict(
        model_path="D:/模型/example.gguf", host="0.0.0.0", port=8222, context_size=8192, parallel=2)
    window._control._port.setValue(8000)
    window._bridge.status_changed.emit("running")
    assert "example.gguf" in window._running_model.text()
    assert "8,192" in window._running_model.text()
    with patch("ui.app.QApplication.clipboard") as clipboard:
        window._copy_api.click()
        clipboard.return_value.setText.assert_called_once_with("http://127.0.0.1:8222/v1")
    window._bridge.status_changed.emit("stopped")
    assert not window._port_label.text() and window._copy_api.isHidden()
    window._supervisor._pid = None
