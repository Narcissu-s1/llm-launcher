"""自动调优界面的输入传递、运行控制和推荐结果测试。"""

import pytest
from PySide6.QtWidgets import QVBoxLayout, QWidget

from core.autotune.search import DEFAULT_PARAMETERS, LABELS
from ui.styles import LIGHT_THEME
from ui.widgets.autotune_panel import AutoTunePanel


@pytest.fixture
def panel(qapp):
    panel = AutoTunePanel()
    yield panel
    panel.close()


def test_读取默认场景及明确设置的限制(panel):
    inputs = []
    panel.start_requested.connect(inputs.append)
    assert not panel._start.isEnabled()

    panel.set_environment("模型 <测试>.gguf", "Q4_K_M · CUDA · 余量未知")
    panel._start.click()
    assert inputs == [{
        "scenario": "generate", "workload": "auto", "budget": "standard",
        "mode": "sequential", "parameters": [key for key in LABELS if key in DEFAULT_PARAMETERS],
        "locks": [], "capacity": 0, "lanes": 0, "reserve_mib": 0, "latency_ms": 0,
        "time_limit_s": 0, "kv_precision": "keep", "input_tokens": 0, "output_tokens": 0, "text": "",
    }]

    panel._scenario.setCurrentIndex(panel._scenario.findData("parallel"))
    panel._workload.setCurrentIndex(panel._workload.findData("code"))
    panel._budget.setCurrentIndex(panel._budget.findData("quick"))
    panel._mode.setCurrentIndex(panel._mode.findData("single"))
    panel._parameter.setCurrentIndex(panel._parameter.findData("cache_type_k"))
    panel._kv_precision.setCurrentIndex(panel._kv_precision.findData("q8"))
    panel._locks["flash_attn"].setChecked(True)
    panel._locks["moe_cache_mib"].setChecked(True)
    panel._capacity.setValue(8192)
    panel._lanes.setValue(2)
    panel._reserve.setValue(512)
    panel._latency.setValue(2000)
    panel._time_limit.setValue(180)
    panel._input_tokens.setValue(512)
    panel._output_tokens.setValue(128)
    panel._text.setPlainText("先总结\n  再解释")
    panel._start.click()
    assert inputs[-1] == {
        "scenario": "parallel", "workload": "code", "budget": "quick",
        "mode": "single", "parameters": ["cache_type_k"], "locks": ["flash_attn", "moe_cache_mib"],
        "capacity": 8192, "lanes": 2, "reserve_mib": 512, "latency_ms": 2000,
        "time_limit_s": 180, "kv_precision": "q8", "input_tokens": 512, "output_tokens": 128,
        "text": "先总结\n  再解释",
    }


def test_依次调优全选和锁定且单项选择互不覆盖(panel):
    panel.set_environment("模型.gguf", "")
    panel._parameter_button.click()
    panel._select_none.click()
    assert not panel._start.isEnabled()
    panel._select_all.click()
    assert panel._selected_parameters() == list(LABELS)
    panel._locks["flash_attn"].click()
    panel._mode.setCurrentIndex(panel._mode.findData("single"))
    panel._parameter.setCurrentIndex(panel._parameter.findData("flash_attn"))
    assert panel._selected_parameters() == ["flash_attn"]
    assert not panel._start.isEnabled()
    panel._mode.setCurrentIndex(panel._mode.findData("sequential"))
    assert panel._selected_parameters() == list(LABELS)


def test_当前容量和路数提示及整卡显存双向换算(panel):
    panel.set_environment("模型.gguf", "")
    panel.set_capacity(4096)
    panel.set_limits(2, 16384)
    assert panel._capacity.text() == "沿用（4096）"
    assert panel._lanes.text() == "沿用（2）"
    assert panel._used.value() == 16384
    panel._reserve.setValue(512)
    assert panel._used.value() == 15872
    panel._used.setValue(15360)
    assert panel._reserve.value() == 1024
    panel.set_limits(2, 0)
    assert not panel._used.isEnabled()
    assert panel._reserve.value() == 1024
    panel._capacity.setValue(7)
    assert not panel._start.isEnabled()
    panel._capacity.setValue(0)
    assert panel._start.isEnabled()
    panel._input_tokens.setValue(4096)
    panel._output_tokens.setValue(128)
    assert not panel._start.isEnabled()
    assert "超过每路容量" in panel._settings_hint.text()
    panel._scenario.setCurrentIndex(panel._scenario.findData("chat"))
    assert not panel._input_tokens.isEnabled()
    assert panel._start.isEnabled()
    panel._input_tokens.setValue(512)
    panel.set_limits(1, 0)
    panel._scenario.setCurrentIndex(panel._scenario.findData("parallel"))
    assert not panel._start.isEnabled()
    assert "至少同时测试两路" in panel._settings_hint.text()
    panel._lanes.setValue(2)
    assert panel._start.isEnabled()


def test_运行中可提前复测且取消不重复发信号(panel):
    actions = []
    panel.finish_requested.connect(lambda: actions.append("finish"))
    panel.cancel_requested.connect(lambda: actions.append("cancel"))
    panel.set_running(True)
    assert panel._progress.isVisibleTo(panel) and not panel._setup.isVisibleTo(panel)
    assert not panel._finish.isEnabled()
    panel.update_progress({
        "stage": "逐项尝试", "tried": 4, "limit": 10,
        "parameter": "n_gpu_layers", "step": 2, "steps": 3, "value": "28",
        "best": {"tps": 25.7},
    })
    assert LABELS["n_gpu_layers"] in panel._counts.text()
    assert "2/3" in panel._counts.text()
    assert "25.7 token/s" in panel._best.text()
    panel._finish.click()
    panel._finish.click()
    panel._cancel.click()
    panel._cancel.click()
    assert actions == ["finish", "cancel"]
    panel.update_progress({"stage": "独立复测", "tried": 4, "limit": 10})
    assert panel._stage.text() == "正在取消"
    assert not panel._finish.isEnabled()


def test_只有验证通过且存在改动才显示应用和另存(panel):
    for status in ("keep", "none", "cancelled", "unverified", "error"):
        panel.show_result({"status": status, "changes": {"batch_size": [None, 2048]}})
        assert not panel._apply.isVisibleTo(panel), status
        assert not panel._save.isVisibleTo(panel), status

    panel.show_result({"status": "improved", "changes": {}})
    assert not panel._apply.isEnabled()
    assert not panel._save.isEnabled()
    panel._back.click()
    assert panel._setup.isVisibleTo(panel)

    actions = []
    panel.apply_requested.connect(lambda: actions.append("apply"))
    panel.save_requested.connect(lambda: actions.append("save"))
    for status in ("improved", "viable", "tradeoff"):
        panel.show_result({"status": status, "changes": {"batch_size": [None, 2048]}})
        assert panel._apply.isVisibleTo(panel), status
        assert panel._save.isVisibleTo(panel), status
    panel._apply.click()
    panel._save.click()
    assert actions == ["apply", "save"]


def test_显示降精度提示(panel):
    panel.show_result({
        "status": "tradeoff", "changes": {"cache_type_k": ["f16", "q8_0"]},
        "quality_warning": "缓存精度降低，质量尚未验证。",
    })
    assert panel._quality.isVisibleTo(panel)
    assert panel._apply.toolTip() == "缓存精度降低，质量尚未验证。"


def test_标准窗口和紧凑视图无需横向滚动(qapp):
    window = QWidget()
    window.setStyleSheet(LIGHT_THEME)
    layout = QVBoxLayout(window)
    layout.setContentsMargins(0, 0, 0, 0)
    panel = AutoTunePanel(window)
    layout.addWidget(panel)
    panel.set_environment("Windows 本地测试模型.gguf", "量化 Q4_K_M，CUDA，引擎版本未知")
    window.resize(780, 560)
    window.show()
    try:
        for width, height in ((780, 560), (455, 440)):
            window.resize(width, height)
            qapp.processEvents()
            assert panel.width() <= width
            assert panel._scroll.horizontalScrollBar().maximum() == 0
            assert panel._start.isVisible()
    finally:
        window.close()


def test_只选缓存精度时先明确许可(panel):
    panel.set_environment("模型", "设备")
    panel._mode.setCurrentIndex(panel._mode.findData("single"))
    panel._parameter.setCurrentIndex(panel._parameter.findData("cache_type_k"))
    assert not panel._start.isEnabled()
    assert "精度许可" in panel._settings_hint.text()
    panel._kv_precision.setCurrentIndex(panel._kv_precision.findData("q8"))
    assert panel._start.isEnabled()
