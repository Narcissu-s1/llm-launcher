# tests/test_control_panel_io.py
"""ControlPanel 的导入/导出/模型专属预设 UI 测试

策略：mock QFileDialog 与 QMessageBox，避免打开真实对话框，
只验证 control_panel 的逻辑路径（数据流过 import_presets / export_presets）。
"""

import json
import os
import sys
import tempfile
from unittest.mock import MagicMock, patch

import pytest
from PySide6.QtWidgets import QApplication

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))


@pytest.fixture(scope="session")
def qt_app():
    """确保 QApplication 实例存在（PySide6 测试必备）"""
    return QApplication.instance() or QApplication(sys.argv)


@pytest.fixture
def config_path():
    """每个测试一个独立 config.yaml"""
    f = tempfile.NamedTemporaryFile(suffix=".yaml", delete=False)
    f.close()
    yield f.name
    if os.path.exists(f.name):
        os.unlink(f.name)


@pytest.fixture
def control(qt_app, config_path):
    """构造 ControlPanel（最小依赖：config + mock supervisor）"""
    from core.config import ConfigStore
    from ui.control_panel import ControlPanel

    config = ConfigStore(config_path)
    supervisor = MagicMock()
    return ControlPanel(config, supervisor)


def test_导出预设调用核心模块并写入文件(control, config_path):
    """_export_presets 应调 export_presets_to_file,内容包含已保存的 preset"""
    from core.config_preset import export_presets_to_file

    control._config.save_preset("code", {"temp": 0.2})

    out_path = config_path + ".export.json"
    with patch("ui.control_panel.QFileDialog.getSaveFileName",
               return_value=(out_path, "JSON (*.json)")):
        control._export_presets()

    assert os.path.exists(out_path)
    data = json.loads(open(out_path, encoding="utf-8").read())
    assert data["version"] == 1
    assert "code" in data["presets"]
    assert data["presets"]["code"]["temp"] == 0.2
    os.unlink(out_path)


def test_导出预设用户取消时不写文件(control):
    """QFileDialog 返回空路径（用户取消）应直接返回，不写文件"""
    import core.config_preset

    called = {"n": 0}
    original = core.config_preset.export_presets_to_file

    def spy(*a, **kw):
        called["n"] += 1
        return original(*a, **kw)

    with patch("ui.control_panel.QFileDialog.getSaveFileName",
               return_value=("", "")), \
         patch("core.config_preset.export_presets_to_file", side_effect=spy):
        control._export_presets()

    assert called["n"] == 0  # 没调到核心


def test_导入预设成功(control, config_path):
    """_import_presets 应从文件读取预设并写入 ConfigStore"""
    src_path = config_path + ".src.json"
    open(src_path, "w", encoding="utf-8").write(json.dumps({
        "version": 1,
        "presets": {"chat": {"temp": 0.7}},
        "model_presets": {"qwen-7b": {"temp": 0.3}},
    }, ensure_ascii=False))

    with patch("ui.control_panel.QFileDialog.getOpenFileName",
               return_value=(src_path, "JSON (*.json)")), \
         patch("ui.control_panel.QMessageBox.information") as mock_info, \
         patch("ui.control_panel.QMessageBox.warning") as mock_warn:
        control._import_presets()

    assert mock_warn.call_count == 0  # 没报错
    assert mock_info.call_count == 1  # 弹了成功框
    assert control._config.get_presets() == {"chat": {"temp": 0.7}}
    assert control._config.get_model_preset("qwen-7b") == {"temp": 0.3}

    # 文案包含通用和模型专属的数量
    info_text = mock_info.call_args.args[2]
    assert "1 个" in info_text  # 1 通用 + 1 模型

    os.unlink(src_path)


def test_导入预设用户取消时不调核心(control):
    """QFileDialog 返回空路径（用户取消）应直接返回"""
    with patch("ui.control_panel.QFileDialog.getOpenFileName",
               return_value=("", "")):
        control._import_presets()
    # 验证：ConfigStore 没新增预设
    assert control._config.get_presets() == {}


def test_导入预设格式错误弹警告(control, config_path):
    """无效 JSON 应弹警告框,不写入 ConfigStore"""
    bad_path = config_path + ".bad.json"
    open(bad_path, "w", encoding="utf-8").write("not a json")

    with patch("ui.control_panel.QFileDialog.getOpenFileName",
               return_value=(bad_path, "JSON (*.json)")), \
         patch("ui.control_panel.QMessageBox.warning") as mock_warn, \
         patch("ui.control_panel.QMessageBox.information") as mock_info:
        control._import_presets()

    assert mock_warn.call_count == 1
    assert mock_info.call_count == 0
    assert control._config.get_presets() == {}
    os.unlink(bad_path)


def test_save_model_preset_for_path_空路径弹警告(control):
    """空路径应弹警告,不调 save_model_preset"""
    with patch("ui.control_panel.QMessageBox.warning") as mock_warn, \
         patch.object(control._config, "save_model_preset") as mock_save:
        control.save_model_preset_for_path("")

    assert mock_warn.call_count == 1
    assert mock_save.call_count == 0


def test_save_model_preset_for_path_新预设直接保存(control):
    """无现有专属预设 → 直接 save_model_preset + 弹成功框"""
    test_path = "D:/models/qwen2.5-7b-instruct-q4_k_m.gguf"

    with patch("ui.control_panel.QMessageBox.information") as mock_info, \
         patch("ui.control_panel.QMessageBox.warning") as mock_warn, \
         patch("ui.confirm_dialog.ConfirmDialog.exec", return_value=True):
        control.save_model_preset_for_path(test_path)

    assert mock_warn.call_count == 0
    assert mock_info.call_count == 1
    saved = control._config.get_model_preset("qwen2.5-7b-instruct-q4_k_m")
    assert saved is not None
    # 关键：model_path 字段被剔除（专属预设不存 model_path）
    assert "model_path" not in saved


def test_save_model_preset_for_path_覆盖已存在的预设需确认(control):
    """已有同名专属预设 → 弹 ConfirmDialog,确认后覆盖"""
    control._config.save_model_preset("qwen-7b", {"old": True})

    with patch("ui.confirm_dialog.ConfirmDialog.exec", return_value=True) as mock_exec, \
         patch("ui.control_panel.QMessageBox.information"):
        control.save_model_preset_for_path("/some/path/qwen-7b.gguf")

    assert mock_exec.call_count == 1
    saved = control._config.get_model_preset("qwen-7b")
    # 新参数生效,旧参数被覆盖
    assert "old" not in saved


def test_save_model_preset_for_path_取消覆盖(control):
    """ConfirmDialog 取消 → 不写入"""
    control._config.save_model_preset("qwen-7b", {"old": True})

    with patch("ui.confirm_dialog.ConfirmDialog.exec", return_value=False), \
         patch("ui.control_panel.QMessageBox.information") as mock_info:
        control.save_model_preset_for_path("/some/path/qwen-7b.gguf")

    assert mock_info.call_count == 0
    assert control._config.get_model_preset("qwen-7b") == {"old": True}


def test_gpu层数默认auto且不超过模型层数(control):
    """GPU 层数默认 auto，选择模型后最大值应来自 GGUF block_count"""
    from core.model_library import ModelInfo

    info = ModelInfo(
        path="D:/models/test.gguf",
        name="test",
        file_size=1,
        context_length=0,
        block_count=48,
    )

    with patch("core.model_library._parse_gguf", return_value=info):
        control._update_ctx_for_model("D:/models/test.gguf")

    assert control._ngl.minimum() == -1
    assert control._ngl.maximum() == 48
    assert control._ngl.value() == -1
    assert control.collect_params()["n_gpu_layers"] == "auto"

    control._ngl.setValue(99)
    assert control._ngl.value() == 48
    assert control.collect_params()["n_gpu_layers"] == 48


def test_加载模式可收集并随预设回填(control):
    """load_mode 应保存在预设并回填到基础参数下拉框。"""
    control._load_mode.setCurrentText("mmap+mlock")
    assert control.collect_params()["load_mode"] == "mmap+mlock"

    control._restore_from_preset({"load_mode": "dio"})
    assert control._load_mode.currentText() == "dio"


def test_基础和高级控件与配置及指南共用选项(control):
    from core.config import DEFAULT_CONFIG
    from ui.parameter_options import CACHE_TYPES, LOAD_MODES, PARALLEL_OPTIONS, POOLING_MODES

    for combo, values in [
        (control._load_mode, LOAD_MODES), (control._pooling, POOLING_MODES),
        (control._np, PARALLEL_OPTIONS), (control._kv_params._ctk, CACHE_TYPES),
        (control._kv_params._ctv, CACHE_TYPES),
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


def test_恢复路由模式时上下文选项仅扩展一次(qt_app, config_path):
    from core.config import ConfigStore
    from ui.control_panel import ControlPanel
    from ui.parameter_options import CONTEXT_SIZES, ROUTER_EXTRA_SIZES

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


@pytest.mark.parametrize("spec_type", ["draft-dflash2", "draft-lilicorr"])
def test_新投机类型和缓存预设传入命令(control, spec_type):
    from core.events import EventBus
    from core.process_manager import ProcessSupervisor

    supervisor = ProcessSupervisor(EventBus())
    assert "--cache-ram" not in supervisor._build_command({"model_path": "model.gguf"})
    control._restore_from_preset({
        "cache_type_k": "f8_e4m3", "cache_type_v": "f8_e4m3",
        "cache_ram": 8192, "spec_type": spec_type,
    })
    cmd = supervisor._build_command(control.collect_params())
    for flag, value in [("-ctk", "f8_e4m3"), ("-ctv", "f8_e4m3"),
                        ("--cache-ram", "8192"), ("--spec-type", spec_type)]:
        assert cmd[cmd.index(flag) + 1] == value


def test_同步后的高级预设能够回填并生成命令(control):
    from core.events import EventBus
    from core.process_manager import ProcessSupervisor

    preset = {
        "cache_type_k": "bf16", "cache_type_v": "iq4_nl", "kv_unified": True,
        "cache_ram": 0, "reasoning_format": "none", "spec_type": "draft-dflash",
        "timeout": 1200, "context_shift": True, "keep": -1,
    }
    control._restore_from_preset(preset)
    params = control.collect_params()
    for key, value in preset.items():
        assert params[key] == value
    cmd = ProcessSupervisor(EventBus())._build_command(params)
    for flag, value in [("-ctk", "bf16"), ("-ctv", "iq4_nl"), ("--cache-ram", "0"),
                        ("--reasoning-format", "none"), ("--spec-type", "draft-dflash"),
                        ("--timeout", "1200"), ("--keep", "-1")]:
        assert cmd[cmd.index(flag) + 1] == value
    assert "--kv-unified" in cmd
    assert "--context-shift" in cmd


def test_嵌入服务完整示例可回填并生成命令(control):
    """预设中的基础参数和物理批大小应一起传到启动命令。"""
    from core.events import EventBus
    from core.process_manager import ProcessSupervisor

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

    cmd = ProcessSupervisor(EventBus())._build_command(params)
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
    from core.config import ConfigStore
    from ui.control_panel import ControlPanel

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
    from core.config import ConfigStore
    from core.events import EventBus
    from core.process_manager import ProcessSupervisor

    control._restore_from_preset({
        "alias": "embeddinggemma2", "embeddings": True, "pooling": "mean",
    })
    control._restore_from_preset({"model_path": "chat.gguf", "temp": 0.7})
    params = control.collect_params()
    assert params["alias"] == ""
    assert params["embeddings"] is False
    assert params["pooling"] == "auto"
    cmd = ProcessSupervisor(EventBus())._build_command(params)
    assert "--alias" not in cmd
    assert "--embeddings" not in cmd
    assert "--pooling" not in cmd
    config = ConfigStore(config_path)
    assert config.get("server.alias") == ""
    assert config.get("server.embeddings") is False
    assert config.get("server.pooling") == "auto"


@pytest.mark.parametrize("model_preset", [False, True], ids=["通用", "模型专属"])
def test_嵌入预设保存导出导入后可以回填(control, tmp_path, model_preset):
    """通用和模型专属预设都应经过真实保存路径保留嵌入字段。"""
    from core.config import ConfigStore
    from core.config_preset import export_presets, import_presets
    from ui.control_panel import ControlPanel

    model_path = "D:/models/embeddinggemma.gguf"
    expected = {"alias": "embeddinggemma2", "embeddings": True, "pooling": "mean"}
    control._restore_from_preset({"model_path": model_path, **expected})
    if model_preset:
        with patch("ui.control_panel.QMessageBox.information"):
            control.save_model_preset_for_path(model_path)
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


def test_cpu_moe层数范围按模型层数限制(control):
    """CPU MoE 层数范围应按 GGUF block_count 限制为 0..模型层数"""
    from core.model_library import ModelInfo

    info = ModelInfo(
        path="D:/models/moe.gguf",
        name="moe",
        file_size=1,
        context_length=0,
        block_count=64,
    )

    with patch("core.model_library._parse_gguf", return_value=info):
        control._update_ctx_for_model("D:/models/moe.gguf")

    n_cpu_moe = control._inf_params._n_cpu_moe
    assert n_cpu_moe.minimum() == 0
    assert n_cpu_moe.maximum() == 64
    assert n_cpu_moe.value() == 0

    control._inf_params.setChecked(True)
    n_cpu_moe.setValue(99)
    assert n_cpu_moe.value() == 64
    assert control.collect_params()["n_cpu_moe"] == 64


def test_恢复已有模型路径时更新参数上限(qt_app, config_path):
    """启动恢复已有模型路径时也应按 GGUF metadata 更新层数上限"""
    from core.config import ConfigStore
    from core.model_library import ModelInfo
    from ui.control_panel import ControlPanel

    config = ConfigStore(config_path)
    data = config.load()
    data["model"]["last_path"] = "D:/models/restored.gguf"
    config.save(data)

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
    from core.model_library import ModelInfo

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
    from core.events import EventBus
    from core.process_manager import ProcessSupervisor

    supervisor = ProcessSupervisor(EventBus())
    kv = control._kv_params
    kv.setChecked(True)
    control._inf_params.setChecked(True)
    control._inf_params._moe_cache_fit.setChecked(True)
    kv._cache_disk.setText("D:/缓存 目录")
    kv._preempt.setCurrentText("开启" if enabled else "关闭")
    control._config.save_preset("cache", control.collect_params())
    control._restore_from_preset({"model_path": "old.gguf"})
    old = supervisor._build_command(control.collect_params())
    assert not {"--moe-cache-fit", "--cache-disk", "--kv-unified-preempt",
                "--no-kv-unified-preempt"}.intersection(old)

    control._restore_from_preset(control._config.get_presets()["cache"])
    cmd = supervisor._build_command(control.collect_params())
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
    cmd = supervisor._build_command(control.collect_params())
    assert not {"--cache-disk", "--kv-unified-preempt", "--no-kv-unified-preempt"}.intersection(cmd)
