"""核对内置指南与启动器支持的设置，允许调整说明文字和排版。"""

import pytest

from ui.parameter_options import ACT_TYPES, LOAD_MODES, SERVER_DEFAULTS
from ui.widgets.guide_panel import GuidePanel, _SECTIONS
from ui.widgets.usage_guide_panel import UsageGuidePanel


@pytest.mark.integration
def test_指南首次点击才创建且切换后复用原页面(launcher_window):
    window = launcher_window
    tabs = window._right_tabs
    usage = window._guide_buttons["使用指南"]
    guide = window._guide_buttons["参数指南"]
    initial_count = tabs.count()
    assert not window._guides
    guide.click()
    page = tabs.currentWidget()
    assert isinstance(page, GuidePanel)
    assert guide.isChecked()
    usage.click()
    assert isinstance(tabs.currentWidget(), UsageGuidePanel)
    assert tabs.count() == initial_count + 1
    assert not guide.isChecked() and usage.isChecked()
    tabs.setCurrentWidget(window._chat)
    assert not usage.isChecked()
    guide.click()
    assert tabs.currentWidget() is page and tabs.count() == initial_count + 1
    guide.click()
    assert tabs.currentWidget() is window._log_panel and tabs.count() == initial_count


def test_内置指南保留参数入口和默认值():
    entries = {
        flag: (default, description)
        for _, section in _SECTIONS
        for label, default, description in section
        for flag in label.split() if flag.startswith("-")
    }
    required = {
        "--n-cpu-moe", "--moe-cache-fit", "--cache-disk", "--kv-unified-preempt",
        "--spec-type", "--spec-draft-n-max", "--spec-draft-n-min", "--spec-draft-p-split",
        "--spec-draft-p-min", "-md", "--chat-template-file", "--jinja", "--reasoning",
        "--reasoning-format", "--mmproj-auto", "--mmproj-offload", "--load-mode",
        "--alias", "--embedding", "--pooling", "--act-type",
    }
    assert required <= entries.keys()
    assert entries["--n-gpu-layers"][0] == SERVER_DEFAULTS["n_gpu_layers"]
    assert entries["--slots"][0] == ("开启" if SERVER_DEFAULTS["slots"] else "关闭")
    assert "模型层数" in entries["--n-cpu-moe"][0]
    default, description = entries["--act-type"]
    assert default == SERVER_DEFAULTS["act_type"]
    assert all(value in description for value in ACT_TYPES)
    default, modes = entries["--load-mode"]
    assert default == SERVER_DEFAULTS["load_mode"]
    for mode in LOAD_MODES:
        assert mode in modes
