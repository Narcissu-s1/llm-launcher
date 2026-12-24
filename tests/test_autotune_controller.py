"""按启动器真实信号链验证调优时的服务生命周期和回填。"""

from unittest.mock import MagicMock

import pytest
from PySide6.QtWidgets import QApplication, QMessageBox

from core.autotune.records import files
from core.process_manager import ProcessStatus
from ui import autotune_controller


HARDWARE = {"cpu": "测试 CPU", "logical_cores": 8, "gpu": []}


@pytest.fixture
def window(launcher_window, tmp_path, monkeypatch):
    monkeypatch.setattr(autotune_controller, "devices", lambda: [])
    monkeypatch.setattr(autotune_controller, "hardware", lambda _: HARDWARE)
    monkeypatch.setattr(autotune_controller, "engine_version", lambda _: "build")
    model = tmp_path / "demo.gguf"
    model.touch()
    (tmp_path / "llama-server.exe").touch()
    window = launcher_window
    window._control._server_path.setText(str(tmp_path))
    window._control._model_path.setText(str(model))
    window._right_tabs.setCurrentWidget(window._autotune)
    window._tuning.refresh_timer.stop()
    return window


def _finish(worker):
    assert worker.wait(3000)
    QApplication.processEvents()


def test_实际页面启动复测回填并撤销(window, monkeypatch):
    controller, panel = window._tuning, window._autotune
    controller.refresh()
    _finish(controller.probe)
    assert window._right_tabs.tabText(window._right_tabs.indexOf(panel)) == "自动调优"
    assert panel._start.isEnabled()
    assert "build" in panel._environment.text()
    base = window._control.collect_params()

    def run(task):
        task.identified = {"files": files(task.base), "hardware": HARDWARE}
        return dict(status="improved", changes={"ubatch_size": [512, 256]}, scenario="chat")
    monkeypatch.setattr(autotune_controller.Tuning, "run", run)
    panel._start.click()
    assert not window._control._btn_start.isEnabled()
    _finish(controller.worker)
    assert window._control._btn_start.isEnabled()
    assert base == window._control.collect_params()
    panel._apply.click()
    assert window._control.collect_params()["ubatch_size"] == 256
    panel._undo.click()
    assert base == window._control.collect_params()


def test_拒绝中断及取消后按启动快照恢复(window, monkeypatch):
    controller = window._tuning
    original = {**controller._params(), "port": 8888, "api_key": "key-at-launch"}
    supervisor = MagicMock(running_params=original)
    supervisor.status.return_value = ProcessStatus.RUNNING
    controller.supervisor = supervisor
    settings = dict(scenario="chat", capacity=0, budget="quick")
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.No)
    controller.start(settings)
    supervisor.stop.assert_not_called()
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.Yes)

    def run(task):
        assert task.cancel.wait(2)
        return dict(status="cancelled")
    monkeypatch.setattr(autotune_controller.Tuning, "run", run)
    controller.start(settings)
    supervisor.stop.assert_called_once()
    controller.cancel()
    _finish(controller.worker)
    supervisor.start.assert_called_once_with(original)
    assert controller.restoring
    warning = MagicMock()
    monkeypatch.setattr(QMessageBox, "warning", warning)
    window._bridge.status_changed.emit(ProcessStatus.CRASHED.value)
    warning.assert_called_once()
    assert controller.restore_params == original


def test_退出时清理且不恢复(window, monkeypatch):
    controller = window._tuning
    supervisor = MagicMock(running_params=controller._params())
    supervisor.status.return_value = ProcessStatus.RUNNING
    controller.supervisor = supervisor
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.Yes)
    monkeypatch.setattr(autotune_controller.Tuning, "run",
                        lambda task: task.cancel.wait(1) and dict(status="cancelled"))
    controller.start(dict(scenario="long", capacity=0, budget="quick"))
    controller.shutdown()
    QApplication.processEvents()
    supervisor.start.assert_not_called()


def test_无法暂停原服务不启动测试进程(window, monkeypatch):
    controller = window._tuning
    supervisor = window._supervisor
    proc = MagicMock(pid=12345)
    proc.poll.return_value = None
    proc.terminate.side_effect = PermissionError
    supervisor._process = proc
    supervisor._pid = proc.pid
    supervisor._status = ProcessStatus.RUNNING
    supervisor._running_params = controller._params()
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.Yes)
    warning = MagicMock()
    monkeypatch.setattr(QMessageBox, "warning", warning)
    controller.start(dict(scenario="long", capacity=0, budget="quick"))
    assert controller.worker is None
    assert supervisor.pid == proc.pid and supervisor.running_params
    assert supervisor.status() == ProcessStatus.RUNNING
    warning.assert_called_once()
    proc.poll.return_value = 0
    assert supervisor.stop()


def test_扩容和增加并发可在本次调优内寻找起点(window, monkeypatch):
    controller = window._tuning
    window._control._ctx.setCurrentText("2048")
    settings = dict(scenario="parallel", budget="quick", capacity=4096, lanes=2, mode="sequential",
                    parameters=["context_size", "parallel"], input_tokens=1024, output_tokens=512)
    warning = MagicMock()
    monkeypatch.setattr(QMessageBox, "warning", warning)
    monkeypatch.setattr(autotune_controller.Tuning, "run", lambda task: dict(status="cancelled"))
    controller.start(settings)
    assert controller.worker is not None
    _finish(controller.worker)
    warning.assert_not_called()
    controller.start({**settings, "locks": ["context_size"]})
    assert controller.worker is None
    warning.assert_called_once()


def test_应用降精度和另存均需要确认且文件更改使结果失效(window, monkeypatch, tmp_path):
    controller = window._tuning
    base = controller._params()
    draft = tmp_path / "draft.gguf"
    draft.touch()
    changes = {"cache_type_k": ["f16", "q8_0"], "spec_draft_model": [None, str(draft)]}

    def run(task):
        task.identified = {"files": files(base), "hardware": HARDWARE}
        task.identified_target = {"files": files({**base, "spec_draft_model": str(draft)}), "hardware": HARDWARE}
        return dict(status="improved", changes=changes, quality_warning="K 缓存精度下降，输出质量未验证。")

    monkeypatch.setattr(autotune_controller.Tuning, "run", run)
    controller.start(dict(scenario="chat", capacity=0, budget="quick"))
    _finish(controller.worker)
    confirm = MagicMock(return_value=QMessageBox.No)
    monkeypatch.setattr(QMessageBox, "question", confirm)
    save = MagicMock()
    monkeypatch.setattr(controller.control, "save_tuning", save)
    controller.apply()
    controller.save()
    assert confirm.call_count == 2
    assert controller._params() == base
    save.assert_not_called()
    confirm.return_value = QMessageBox.Yes
    controller.apply()
    assert controller._params()["cache_type_k"] == "q8_0"
    controller.save()
    assert confirm.call_count == 4
    save.assert_called_once_with(controller.target)
    controller.undo()
    draft.write_bytes(b"changed")
    monkeypatch.setattr(QMessageBox, "warning", warning := MagicMock())
    controller.apply()
    warning.assert_called_once()
    assert controller._params() == base
