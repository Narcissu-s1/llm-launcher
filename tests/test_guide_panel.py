"""核对内置指南与启动器支持的设置，允许调整说明文字和排版。"""

from PySide6.QtWidgets import QLabel

from ui.parameter_options import LOAD_MODES, SERVER_DEFAULTS
from ui.widgets.guide_panel import _SECTIONS
from ui.widgets.usage_guide_panel import UsageGuidePanel, _STEPS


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
        "--alias", "--embedding", "--pooling",
    }
    assert required <= entries.keys()
    assert entries["--n-gpu-layers"][0] == SERVER_DEFAULTS["n_gpu_layers"]
    assert entries["--slots"][0] == ("开启" if SERVER_DEFAULTS["slots"] else "关闭")
    assert "模型层数" in entries["--n-cpu-moe"][0]
    default, modes = entries["--load-mode"]
    assert default == SERVER_DEFAULTS["load_mode"]
    for mode in LOAD_MODES:
        assert mode in modes


def test_使用指南显示步骤总数和自动调优入口(qapp):
    panel = UsageGuidePanel()
    text = "\n".join(label.text() for label in panel.findChildren(QLabel))
    assert f"{len(_STEPS)} 个步骤" in text
    assert "自动调优" in text
    panel.close()
