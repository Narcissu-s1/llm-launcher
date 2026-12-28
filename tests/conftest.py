import os
import sys
from pathlib import Path
from unittest.mock import Mock

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def pytest_configure(config):
    # pytest 只创建 basetemp 的末级目录，首次检出还没有 .pytest_cache。
    (Path(config.rootpath) / ".pytest_cache").mkdir(exist_ok=True)


@pytest.fixture(scope="session")
def qapp():
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


@pytest.fixture
def bus():
    from core.events import EventBus

    events = EventBus()
    yield events
    events.stop()


@pytest.fixture
def launcher_window(qapp, tmp_path, monkeypatch):
    """保留主窗口的真实信号和控件，隔离个人配置和外部服务。"""
    from PySide6.QtCore import QCoreApplication, QEvent
    from PySide6.QtWidgets import QWidget
    from ui import app

    monkeypatch.setattr(sys, "argv", [str(tmp_path / "main.py")])
    monkeypatch.setattr(app, "check_update_async", Mock())
    monkeypatch.setattr(app, "TrayIcon", Mock())
    monkeypatch.setattr(app, "MonitorPanel", lambda supervisor: QWidget())
    # 样式由专门的控件测试覆盖，信号测试无需反复为整棵控件树加载主题。
    monkeypatch.setattr(app.styles, "LIGHT_THEME", "")
    window = app.LlamaLauncherApp()
    yield window
    window._tuning.shutdown()
    window._bus.stop()
    window.deleteLater()
    QCoreApplication.sendPostedEvents(window, QEvent.Type.DeferredDelete)
