"""ControlPanel 的预设、参数与启动入口测试。"""

from unittest.mock import MagicMock, patch

import pytest

from core.config import DEFAULT_CONFIG, ConfigStore
from core.model_library import ModelInfo
from core.process_manager import ProcessSupervisor
from ui.control_panel import ControlPanel
from ui.parameter_options import (
    ACT_TYPES,
    CACHE_TYPES,
    CONTEXT_SIZES,
    LOAD_MODES,
    PARALLEL_OPTIONS,
    POOLING_MODES,
    ROUTER_EXTRA_SIZES,
)


@pytest.fixture
def config_path(tmp_path):
    return str(tmp_path / "config.yaml")


@pytest.fixture
def control(qapp, config_path):
    return ControlPanel(ConfigStore(config_path), MagicMock())


def test_参数搜索仅改变显示并保留联动和分组状态(control, qapp):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from ui.styles import LIGHT_THEME

    control.setStyleSheet(LIGHT_THEME)
    control.resize(400, 600)
    control.show()
    qapp.processEvents()
    try:
        kv = control._kv_params
        assert kv._cache_disk.isHidden()
        control._port.setFocus()
        QTest.keyClick(control._port, Qt.Key.Key_K, Qt.KeyboardModifier.ControlModifier)
        assert control._search.hasFocus()
        original = control.collect_params()
        control._search.setText("--act-type")
        assert control._act_type.isVisible() and not control._flash_attn.isVisible()
        control._search.setText("--cache-disk")
        assert kv._cache_disk.isVisible() and kv._browse_disk.isVisible()
        assert not kv._cache_disk.isEnabled() and not kv._ctk.isVisible()
        assert control.collect_params() == original
        kv.setChecked(True)
        assert kv._cache_disk.isEnabled()
        kv._cache_ram.setValue(0)
        control._search.setText("磁盘缓存")
        assert not kv._cache_disk.isEnabled() and not kv._browse_disk.isEnabled()
        control._search.setText("MoE CPU 比例")
        assert control._inf_params._moe_cache_cpu_share.isVisible()
        assert not control._inf_params.isChecked()
        control._search.setText("-t")
        assert control._inf_params._threads.isVisible()
        assert not control._inf_params._threads_batch.isVisible()
        assert not control._samp_params.isVisible()
        control._search.setText("没有这个选项")
        assert not any(group.isVisible() for group in control._sections)
        assert control._btn_start.isVisible() and control._btn_stop.isVisible()
        QTest.keyClick(control._search, Qt.Key.Key_Escape)
        assert not control._search.text()
        assert kv.isChecked() and kv._ctk.isVisible()
        assert control._inf_params._threads.isHidden()
        assert control.collect_params()["cache_ram"] == 0
    finally:
        control.close()


def test_切换普通预设时仅启用本次包含的分组(control):
    control._restore_from_preset({
        "host": "0.0.0.0", "api_key": "old",
        "chat_template_file": "old.jinja", "spec_draft_model": "old.gguf",
        "threads": 8, "temp": 0.1,
    })
    original = ProcessSupervisor._build_command(control.collect_params())
    assert original[original.index("--host") + 1] == "0.0.0.0"
    assert original[original.index("--api-key") + 1] == "old"
    control._restore_from_preset({"model_path": "new.gguf", "timeout": 240, "flash_attn": False})
    assert [group for group in control._parameter_groups if group.isChecked()] == [control._sec_params]
    command = ProcessSupervisor._build_command(control.collect_params())
    assert command[command.index("--host") + 1] == "127.0.0.1"
    assert command[command.index("--timeout") + 1] == "240"
    assert command[command.index("-fa") + 1] == "off"
    assert {"--api-key", "--chat-template-file", "-md", "--temp", "-t"}.isdisjoint(command)


def test_命令预览保留Windows路径和路由语义并隐藏密钥(control):
    import subprocess
    from PySide6.QtWidgets import QPlainTextEdit, QPushButton
    from ui.widgets.command_preview import CommandPreview

    control._router_mode.setChecked(True)
    control._models_dir.setText("D:/模型 目录")
    control._sec_params.setChecked(True)
    control._sec_params._api_key.setText("secret-value")
    params = control.collect_params()
    engine = "D:/llama dir/llama-server.exe"
    shown = []
    with (
        patch("core.model_resolver.ModelResolver.resolve", return_value=engine),
        patch.object(CommandPreview, "exec", lambda dialog: shown.append(dialog)),
        patch.object(control, "collect_params", return_value=params),
    ):
        control._preview.click()
    dialog, = shown
    command = dialog.findChild(QPlainTextEdit).toPlainText()
    expected = ProcessSupervisor._build_command(dict(params, server_path=engine, api_key="******"))
    assert command == subprocess.list2cmdline(expected)
    assert '--models-dir "D:/模型 目录"' in command and "secret-value" not in command
    with patch("ui.widgets.command_preview.QApplication.clipboard") as clipboard:
        dialog.findChild(QPushButton, "btnPrimary").click()
        clipboard.return_value.setText.assert_called_once_with(command)
    assert params == control.collect_params() and params["api_key"] == "secret-value"
    control._supervisor.start.assert_not_called()


def test_导出预设用户取消时不写文件(control):
    with (
        patch("ui.control_panel.QFileDialog.getSaveFileName", return_value=("", "")),
        patch("core.config_preset.export_presets_to_file") as export,
    ):
        control._export_presets()

    export.assert_not_called()


@pytest.mark.parametrize("invalid_file", [False, True], ids=["取消选择", "格式无效"])
def test_取消导入或文件无效时保留原预设(control, tmp_path, invalid_file):
    existing = {"chat": {"temp": 0.7}}
    control._config.save_preset("chat", existing["chat"])
    src_path = tmp_path / "invalid.json"
    src_path.write_text("not a json", encoding="utf-8")

    with (
        patch("ui.control_panel.QFileDialog.getOpenFileName",
              return_value=(str(src_path) if invalid_file else "", "JSON (*.json)")),
        patch("ui.control_panel.QMessageBox.warning") as warn,
        patch("ui.control_panel.QMessageBox.information") as info,
    ):
        control._import_presets()

    assert warn.call_count == int(invalid_file)
    info.assert_not_called()
    assert control._config.get_presets() == existing


@pytest.mark.parametrize("confirmed", [True, False], ids=["确认覆盖", "取消覆盖"])
def test_覆盖同名模型预设需要确认(control, confirmed):
    existing = {"old": True}
    control._config.save_model_preset("qwen-7b", existing)
    control._alias.setText("new model")
    with (
        patch("ui.confirm_dialog.ConfirmDialog.exec", return_value=confirmed) as confirm,
        patch("ui.control_panel.QMessageBox.information") as info,
    ):
        control.save_model_preset_for_path("/some/path/qwen-7b.gguf")

    confirm.assert_called_once()
    saved = control._config.get_model_preset("qwen-7b")
    if confirmed:
        info.assert_called_once()
        assert saved["alias"] == "new model"
        assert "old" not in saved
    else:
        info.assert_not_called()
        assert saved == existing


def test_基础选项和高级分组默认值与配置一致(control):
    for combo, values in [
        (control._load_mode, LOAD_MODES), (control._pooling, POOLING_MODES),
        (control._np, PARALLEL_OPTIONS), (control._act_type, ACT_TYPES),
        (control._kv_params._ctk, CACHE_TYPES), (control._kv_params._ctv, CACHE_TYPES),
    ]:
        assert [combo.itemText(i) for i in range(combo.count())] == list(values)

    spec = control._spec_params._spec_type
    assert {"draft-dflash", "draft-dspark", "draft-dflash2", "draft-lilicorr"} <= {
        spec.itemText(i) for i in range(spec.count())
    }

    defaults = DEFAULT_CONFIG["server"]
    params = control.collect_params()
    for key in ("port", "context_size", "load_mode", "pooling", "act_type", "parallel", "host"):
        assert params[key] == defaults[key]
    assert {"temp", "cache_ram", "timeout"}.isdisjoint(params)
    for group in (control._kv_params, control._samp_params, control._sec_params):
        group.setChecked(True)
    params = control.collect_params()
    for key in ("cache_type_k", "cache_type_v", "cache_ram", "timeout", "temp",
                "top_k", "top_p", "min_p", "repeat_penalty", "presence_penalty", "frequency_penalty"):
        assert params[key] == defaults[key]


def test_恢复路由模式时上下文选项仅扩展一次(qapp, config_path):
    config = ConfigStore(config_path)
    config.set("app.router_mode", True)
    config.set("server.context_size", 131072)
    control = ControlPanel(config, MagicMock())
    options = [control._ctx.itemText(i) for i in range(control._ctx.count())]
    assert options == list(CONTEXT_SIZES + ROUTER_EXTRA_SIZES)
    assert control.collect_params()["context_size"] == 131072


def test_仅勾选启动后打开浏览器时访问服务(control):
    control._model_path.setText("test.gguf")
    assert not control._auto_browser.isChecked()
    with patch("core.model_resolver.ModelResolver.resolve", return_value="llama-server.exe"), \
            patch("webbrowser.open") as open_url:
        control._start()
        open_url.assert_not_called()
        control._auto_browser.setChecked(True)
        control._port.setValue(8123)
        control._start()
        open_url.assert_called_once_with("http://127.0.0.1:8123")


def test_高级预设能够通过面板回填并生成命令(control):
    preset = {
        "cache_type_k": "f8_e4m3", "cache_type_v": "iq4_nl", "kv_unified": True,
        "cache_ram": 0, "reasoning_format": "none", "spec_type": "draft-lilicorr",
        "timeout": 1200, "context_shift": True, "keep": -1, "load_mode": "dio",
    }
    control._restore_from_preset(preset)
    params = control.collect_params()
    for key, value in preset.items():
        assert params[key] == value
    cmd = ProcessSupervisor._build_command(params)
    for flag, value in [("-ctk", "f8_e4m3"), ("-ctv", "iq4_nl"), ("--cache-ram", "0"),
                        ("--reasoning-format", "none"), ("--spec-type", "draft-lilicorr"),
                        ("--timeout", "1200"), ("--keep", "-1"), ("--load-mode", "dio")]:
        assert cmd[cmd.index(flag) + 1] == value
    assert "--kv-unified" in cmd
    assert "--context-shift" in cmd


def test_嵌入服务完整示例可回填并生成命令(control):
    """预设中的基础参数和物理批大小应一起传到启动命令。"""
    preset = {
        "model_path": "D:/models/embedding gemma.gguf",
        "alias": "embeddinggemma2", "embeddings": True, "pooling": "mean",
        "context_size": 2048, "batch_size": 2048, "ubatch_size": 2048,
        "parallel": 1, "host": "127.0.0.1", "port": 8080,
    }
    control._restore_from_preset(preset)
    params = control.collect_params()
    for key, value in preset.items():
        if key != "batch_size":
            assert params[key] == value
    # 逻辑批 2048 与服务器默认值一致，收集时可以省略。
    assert control._inf_params._batch.value() == 2048
    assert params.get("batch_size", 2048) == 2048

    cmd = ProcessSupervisor._build_command(params)
    for flag, value in [
        ("-m", preset["model_path"]), ("--alias", "embeddinggemma2"),
        ("--pooling", "mean"), ("-c", "2048"), ("-ub", "2048"),
        ("-np", "1"), ("--host", "127.0.0.1"), ("--port", "8080"),
    ]:
        assert cmd[cmd.index(flag) + 1] == value
    assert "--embeddings" in cmd
    assert "-b" not in cmd


def test_激活精度保存恢复且旧预设不残留显式精度(control, config_path):
    control._act_type.setCurrentText("bf16")
    restored = ControlPanel(ConfigStore(config_path), MagicMock())
    cmd = ProcessSupervisor._build_command(restored.collect_params())
    assert cmd.count("--act-type") == 1
    assert cmd[cmd.index("--act-type") + 1] == "bf16"
    restored._restore_from_preset({"act_type": "f32"})
    cmd = ProcessSupervisor._build_command(restored.collect_params())
    assert cmd[cmd.index("--act-type") + 1] == "f32"
    restored._restore_from_preset({"model_path": "old.gguf"})
    assert "--act-type" not in ProcessSupervisor._build_command(restored.collect_params())
    assert ConfigStore(config_path).get("server.act_type") == "auto"


def test_嵌入控件修改后保存并在新面板恢复(control, config_path):
    """直接修改控件后，从磁盘重建配置和面板仍应保留设置。"""
    control._alias.setText("  embedding gemma  ")
    control._embeddings.setChecked(True)
    control._pooling.setCurrentText("mean")

    config = ConfigStore(config_path)
    assert config.get("server.alias") == "embedding gemma"
    assert config.get("server.embeddings") is True
    assert config.get("server.pooling") == "mean"
    restored = ControlPanel(config, MagicMock())
    params = restored.collect_params()
    assert params["alias"] == "embedding gemma"
    assert params["embeddings"] is True
    assert params["pooling"] == "mean"


def test_旧聊天预设清除残留嵌入设置(control, config_path):
    """缺少新字段的旧预设应清除嵌入模式，并保存清理结果。"""
    control._restore_from_preset({
        "alias": "embeddinggemma2", "embeddings": True, "pooling": "mean",
    })
    control._restore_from_preset({"model_path": "chat.gguf", "temp": 0.7})
    params = control.collect_params()
    assert params["alias"] == ""
    assert params["embeddings"] is False
    assert params["pooling"] == "auto"
    config = ConfigStore(config_path)
    assert config.get("server.alias") == ""
    assert config.get("server.embeddings") is False
    assert config.get("server.pooling") == "auto"


def test_通用和模型专属预设通过文件交换并按各自入口恢复(control, tmp_path):
    model = tmp_path / "embeddinggemma.gguf"
    model.touch()
    path = str(model)
    exported = str(tmp_path / "预设.json")
    control._restore_from_preset({
        "model_path": path, "alias": "通用", "embeddings": True, "pooling": "mean", "act_type": "bf16",
    })
    with patch("ui.control_panel.QInputDialog.getText", return_value=("向量", True)):
        control._btn_preset_save.click()
    control._alias.setText("专属")
    control._act_type.setCurrentText("f32")
    with patch("ui.control_panel.QMessageBox.information"):
        control.save_model_preset_for_path(path)
    with patch("ui.control_panel.QFileDialog.getSaveFileName", return_value=(exported, "")):
        control._btn_preset_export.click()

    config = ConfigStore(str(tmp_path / "imported.yaml"))
    restored = ControlPanel(config, MagicMock())
    with (
        patch("ui.control_panel.QFileDialog.getOpenFileName", return_value=(exported, "")),
        patch("ui.control_panel.QMessageBox.information"),
        patch("ui.control_panel.QMessageBox.warning") as warn,
    ):
        restored._btn_preset_import.click()
    warn.assert_not_called()
    assert restored._preset_combo.currentText() == "向量"
    restored._btn_preset_load.click()
    params = restored.collect_params()
    assert params["model_path"] == path and params["alias"] == "通用"
    assert params["act_type"] == "bf16"
    assert params["embeddings"] and params["pooling"] == "mean"

    assert "model_path" not in config.get_model_preset(model.stem)
    restored._restore_from_preset({"model_path": "other.gguf"})
    restored.on_switch_model(path)
    params = restored.collect_params()
    assert params["model_path"] == path and params["alias"] == "专属"
    assert params["act_type"] == "f32"
    assert params["embeddings"] and params["pooling"] == "mean"


def test_恢复已有模型路径时更新参数上限(qapp, config_path):
    """启动恢复已有模型路径时也应按 GGUF metadata 更新层数上限"""
    config = ConfigStore(config_path)
    config.set("model.last_path", "D:/models/restored.gguf")
    info = ModelInfo(
        path="D:/models/restored.gguf",
        name="restored",
        file_size=1,
        context_length=0,
        block_count=40,
    )

    with patch("core.model_library._parse_gguf", return_value=info):
        control = ControlPanel(config, MagicMock())

    assert control._ngl.maximum() == 40
    assert control._inf_params._n_cpu_moe.maximum() == 40


def test_浏览选择模型后更新参数上限(control):
    """通过浏览按钮选择模型后应立即按 GGUF metadata 更新层数上限"""
    info = ModelInfo(
        path="D:/models/browsed.gguf",
        name="browsed",
        file_size=1,
        context_length=0,
        block_count=72,
    )

    with patch("ui.control_panel.QFileDialog.getOpenFileName",
               return_value=("D:/models/browsed.gguf", "GGUF Files (*.gguf)")), \
         patch("core.model_library._parse_gguf", return_value=info):
        control._browse_model()

    gpu = control._ngl
    cpu_moe = control._inf_params._n_cpu_moe
    assert (gpu.minimum(), gpu.maximum()) == (-1, 72)
    assert (cpu_moe.minimum(), cpu_moe.maximum()) == (0, 72)
    assert control.collect_params()["n_gpu_layers"] == "auto"
    control._inf_params.setChecked(True)
    gpu.setValue(99)
    cpu_moe.setValue(99)
    params = control.collect_params()
    assert params["n_gpu_layers"] == params["n_cpu_moe"] == 72


@pytest.mark.parametrize("enabled", [True, False])
def test_缓存控制预设和命令(control, enabled):
    kv = control._kv_params
    kv.setChecked(True)
    control._inf_params.setChecked(True)
    control._inf_params._moe_cache_fit.setChecked(True)
    kv._cache_disk.setText("D:/缓存 目录")
    kv._preempt.setCurrentText("开启" if enabled else "关闭")
    control._config.save_preset("cache", control.collect_params())
    control._restore_from_preset({"model_path": "old.gguf"})
    old = ProcessSupervisor._build_command(control.collect_params())
    assert not {"--moe-cache-fit", "--cache-disk", "--kv-unified-preempt",
                "--no-kv-unified-preempt"}.intersection(old)

    control._restore_from_preset(control._config.get_presets()["cache"])
    cmd = ProcessSupervisor._build_command(control.collect_params())
    assert "--moe-cache-fit" in cmd
    assert cmd[cmd.index("--cache-disk") + 1] == "D:/缓存 目录"
    assert ("--kv-unified-preempt" in cmd) == enabled
    assert ("--no-kv-unified-preempt" in cmd) != enabled

    kv._cache_ram.setValue(0)
    kv._kvu.setChecked(False)
    kv.setChecked(False)
    kv.setChecked(True)
    assert not kv._preempt.isEnabled()
    assert not kv._cache_disk.isEnabled() and not kv._browse_disk.isEnabled()
    cmd = ProcessSupervisor._build_command(control.collect_params())
    assert not {"--cache-disk", "--kv-unified-preempt", "--no-kv-unified-preempt"}.intersection(cmd)
