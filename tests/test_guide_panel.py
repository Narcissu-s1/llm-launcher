"""内置参数指南内容测试"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))


def _guide_text() -> str:
    from ui.widgets.guide_panel import _SECTIONS

    parts = []
    for title, rows in _SECTIONS:
        parts.append(title)
        for row in rows:
            parts.extend(row)
    return "\n".join(parts)


def test_内置参数说明覆盖当前可调参数():
    """参数指南应覆盖 UI 中已有的可调启动参数"""
    text = _guide_text()

    for flag in [
        "--n-cpu-moe",
        "--moe-cache-fit",
        "-cdisk / --cache-disk",
        "--kv-unified-preempt / --no-kv-unified-preempt",
        "--spec-type",
        "--spec-draft-n-max",
        "--spec-draft-n-min",
        "--spec-draft-p-split",
        "--spec-draft-p-min",
        "-md",
        "--chat-template-file",
        "--jinja",
        "--no-jinja",
        "--reasoning",
        "--reasoning-format",
        "--mmproj-auto",
        "--no-mmproj",
        "--mmproj-offload",
        "--no-mmproj-offload",
        "--load-mode",
        "--alias",
        "--embedding",
        "--embeddings",
        "--pooling",
    ]:
        assert flag in text


def test_slots说明默认值与UI一致():
    """Slots UI 默认勾选,指南默认值也应写为开启"""
    text = _guide_text()

    assert "Slots 端点  --slots" in text
    assert "Slots 端点  --slots\n开启" in text


def test_n_gpu_layers说明默认值与参数指南一致():
    """GPU 层数默认值应为 auto,不再使用旧的 -1=全部语义"""
    text = _guide_text()

    assert "GPU 层数  --n-gpu-layers\nauto" in text
    assert "-1 = 全部卸载" not in text


def test_模型加载模式说明默认值与UI一致():
    """load_mode 默认 auto，内置指南应说明全部可选值。"""
    from ui.parameter_options import LOAD_MODES

    text = _guide_text()

    assert "模型加载模式  -lm / --load-mode\nauto" in text
    for mode, explanation in LOAD_MODES.items():
        assert f"{mode} = {explanation}" in text


def test_使用指南按步骤数量渲染并区分浏览器开关和监控指标():
    from PySide6.QtWidgets import QApplication, QLabel
    from ui.widgets.usage_guide_panel import UsageGuidePanel, _STEPS

    app = QApplication.instance() or QApplication([])
    panel = UsageGuidePanel()
    text = "\n".join(label.text() for label in panel.findChildren(QLabel))
    assert f"{len(_STEPS)} 个步骤" in text
    assert "勾选「启动后打开浏览器」" in text
    assert "CPU、内存、GPU 和显存" in text
    assert "活跃请求数" not in text
    panel.close()


def test_n_cpu_moe说明使用模型层数上限():
    """CPU MoE 层数应说明 0 默认值和模型层数上限"""
    text = _guide_text()

    assert "CPU MoE 层数  --n-cpu-moe\n0（不传参），范围 0 ~ 模型层数" in text
    assert "范围 -1 ~ 256" not in text


def test_内置指南说明同步后的默认和特殊取值():
    text = _guide_text()
    for value in ["draft-dflash", "draft-dspark", "draft-dflash2", "draft-lilicorr", "f8_e4m3", "iq4_nl", "bf16", "无上限", "0 = 禁用",
                  "-1 = 保留全部", "3600 秒（默认）", "关闭（与上游默认一致）"]:
        assert value in text
    assert "--kv-unified-preempt" in text and "暂停最新请求" in text
    assert "空闲 Slot 复活" not in text
    assert "思考内容保持未解析状态并留在 message.content" in text
    assert "不在响应中输出思考内容" not in text
