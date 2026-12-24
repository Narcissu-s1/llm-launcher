"""ControlPanel 的预设、参数与启动入口测试。"""

import json
from unittest.mock import MagicMock, patch

import pytest

from core.config import DEFAULT_CONFIG, ConfigStore
from core.config_preset import export_presets, import_presets
from core.model_library import ModelInfo
from core.process_manager import ProcessSupervisor
from ui.control_panel import ControlPanel
from ui.parameter_options import (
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


def test_导出预设到用户选择的文件(control, tmp_path):
    control._config.save_preset("code", {"temp": 0.2})
    out_path = tmp_path / "export.json"

    with patch("ui.control_panel.QFileDialog.getSaveFileName",
               return_value=(str(out_path), "JSON (*.json)")):
        control._export_presets()

    assert json.loads(out_path.read_text(encoding="utf-8"))["presets"] == {"code": {"temp": 0.2}}


def test_导出预设用户取消时不写文件(control):
    with (
        patch("ui.control_panel.QFileDialog.getSaveFileName", return_value=("", "")),
        patch("core.config_preset.export_presets_to_file") as export,
    ):
        control._export_presets()

    export.assert_not_called()


def test_导入预设成功(control, tmp_path):
    src_path = tmp_path / "preset.json"
    src_path.write_text(json.dumps({
        "version": 1,
        "presets": {"chat": {"temp": 0.7}},
        "model_presets": {"qwen-7b": {"temp": 0.3}},
    }), encoding="utf-8")
    with (
        patch("ui.control_panel.QFileDialog.getOpenFileName",
              return_value=(str(src_path), "JSON (*.json)")),
        patch("ui.control_panel.QMessageBox.information") as info,
        patch("ui.control_panel.QMessageBox.warning") as warn,
    ):
        control._import_presets()

    warn.assert_not_called()
    info.assert_called_once()
    assert control._config.get_presets() == {"chat": {"temp": 0.7}}
    assert control._config.get_model_preset("qwen-7b") == {"temp": 0.3}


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


def test_空模型路径不能保存专属预设(control):
    with patch("ui.control_panel.QMessageBox.warning") as warn:
        control.save_model_preset_for_path("")

    warn.assert_called_once()
    assert not control._config.load().get("model_presets")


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


def test_GPU和CPU_MoE层数不超过模型层数(control):
    info = ModelInfo(
        path="D:/models/test.gguf",
        name="test",
        file_size=1,
        context_length=0,
        block_count=48,
    )

    with patch("core.model_library._parse_gguf", return_value=info):
        control._update_ctx_for_model("D:/models/test.gguf")

    gpu = control._ngl
    cpu_moe = control._inf_params._n_cpu_moe
    assert (gpu.minimum(), gpu.maximum(), gpu.value()) == (-1, 48, -1)
    assert (cpu_moe.minimum(), cpu_moe.maximum(), cpu_moe.value()) == (0, 48, 0)
    assert control.collect_params()["n_gpu_layers"] == "auto"

    control._inf_params.setChecked(True)
    gpu.setValue(99)
    cpu_moe.setValue(99)
    params = control.collect_params()
    assert params["n_gpu_layers"] == params["n_cpu_moe"] == 48


def test_加载模式可收集并随预设回填(control):
    """load_mode 应保存在预设并回填到基础参数下拉框。"""
    control._load_mode.setCurrentText("mmap+mlock")
    assert control.collect_params()["load_mode"] == "mmap+mlock"

    control._restore_from_preset({"load_mode": "dio"})
    assert control._load_mode.currentText() == "dio"


def test_基础选项和高级分组默认值与配置一致(control):
    for combo, values in [
        (control._load_mode, LOAD_MODES), (control._pooling, POOLING_MODES),
        (control._np, PARALLEL_OPTIONS),
    ]:
        assert [combo.itemText(i) for i in range(combo.count())] == list(values)

    defaults = DEFAULT_CONFIG["server"]
    params = control.collect_params()
    for key in ("port", "context_size", "load_mode", "pooling", "parallel", "host"):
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
        "timeout": 1200, "context_shift": True, "keep": -1,
    }
    control._restore_from_preset(preset)
    params = control.collect_params()
    for key, value in preset.items():
        assert params[key] == value
    cmd = ProcessSupervisor._build_command(params)
    for flag, value in [("-ctk", "f8_e4m3"), ("-ctv", "iq4_nl"), ("--cache-ram", "0"),
                        ("--reasoning-format", "none"), ("--spec-type", "draft-lilicorr"),
                        ("--timeout", "1200"), ("--keep", "-1")]:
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


@pytest.mark.parametrize("model_preset", [False, True], ids=["通用", "模型专属"])
def test_嵌入预设保存导出导入后可以回填(control, tmp_path, model_preset):
    """通用和模型专属预设都应经过真实保存路径保留嵌入字段。"""
    model_path = "D:/models/embeddinggemma.gguf"
    expected = {"alias": "embeddinggemma2", "embeddings": True, "pooling": "mean"}
    control._restore_from_preset({"model_path": model_path, **expected})
    if model_preset:
        with (
            patch("ui.control_panel.QMessageBox.information") as info,
            patch("ui.confirm_dialog.ConfirmDialog.exec") as confirm,
        ):
            control.save_model_preset_for_path(model_path)
        info.assert_called_once()
        confirm.assert_not_called()
    else:
        with patch("ui.control_panel.QInputDialog.getText", return_value=("向量", True)):
            control._save_preset()

    config = ConfigStore(str(tmp_path / "imported.yaml"))
    import_presets(config, export_presets(control._config))
    preset = (config.get_model_preset("embeddinggemma") if model_preset
              else config.get_presets()["向量"])
    for key, value in expected.items():
        assert preset[key] == value
    if model_preset:
        assert "model_path" not in preset
    else:
        assert preset["model_path"] == model_path
    restored = ControlPanel(config, MagicMock())
    restored._restore_from_preset(preset)
    params = restored.collect_params()
    for key, value in expected.items():
        assert params[key] == value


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

    assert control._ngl.maximum() == 72
    assert control._inf_params._n_cpu_moe.maximum() == 72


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
