"""通过正式启动命令验证调优回填、撤销与预设复现。"""

from unittest.mock import MagicMock, patch

import pytest

from core.config import ConfigStore
from core.process_manager import ProcessSupervisor
from ui.control_panel import ControlPanel


@pytest.fixture
def control(qapp, tmp_path):
    panel = ControlPanel(ConfigStore(str(tmp_path / "config.yaml")), MagicMock())
    panel._model_path.setText(str(tmp_path / "测试模型.gguf"))
    yield panel
    panel.close()


def _target(control, **updates):
    return {**control.collect_params(), "server_path": "D:/引擎/llama-server.exe", **updates}


def _command(control, server_path):
    return ProcessSupervisor._build_command({**control.collect_params(), "server_path": server_path})


def test_禁用的参数组不会带入旧值且可完整撤销(control):
    inf, kv = control._inf_params, control._kv_params
    inf._threads_http.setValue(18)
    inf._keep.setValue(100)
    inf._context_shift.setChecked(True)
    inf._moe_cache_fit.setChecked(True)
    inf._moe_cache_mib.setValue(8192)
    kv._cache_ram.setValue(4096)
    original = control.collect_params()
    request = _target(control, n_gpu_layers=0, flash_attn="on", batch_size=1024, moe_cache_mib=0, moe_cache_cpu_share=0.0)
    snapshot = control.apply_tuning(request)

    command = _command(control, request["server_path"])
    assert command == ProcessSupervisor._build_command(request)
    assert {"--threads-http", "--keep", "--context-shift", "--cache-ram", "--moe-cache-fit"}.isdisjoint(command)
    assert not kv.isChecked()

    control.undo_tuning(snapshot)
    assert control.collect_params() == original
    assert inf._threads_http.value() == 18
    assert inf._context_shift.isChecked()
    assert inf._moe_cache_fit.isChecked()
    assert inf._moe_cache_mib.value() == 8192


def test_自动线程批量和缓存选项可清空(control):
    inf = control._inf_params
    inf.restore_params({"threads": 8, "threads_batch": 12, "batch_size": 4096, "ubatch_size": 1024,
                        "n_cpu_moe": 3, "moe_cache_mib": 512, "moe_cache_cpu_share": 0.5,
                        "no_warmup": True, "poll": 25})
    original = control.collect_params()
    request = _target(control)
    for key in ("threads", "threads_batch", "batch_size", "ubatch_size", "n_cpu_moe",
                "moe_cache_mib", "moe_cache_cpu_share", "poll"):
        del request[key]
    snapshot = control.apply_tuning(request)
    assert _command(control, request["server_path"]) == ProcessSupervisor._build_command(request)
    assert control.collect_params()["no_warmup"] is True
    control.undo_tuning(snapshot)
    assert control.collect_params() == original


def test_关闭投机解码时保留面板草稿设置且不传给引擎(control):
    spec = control._spec_params
    spec.restore_params({"spec_type": "draft-simple", "spec_draft_model": "D:/草稿.gguf", "spec_draft_n_max": 8})
    original = control.collect_params()
    request = _target(control, spec_type="none")
    snapshot = control.apply_tuning(request)
    params = control.collect_params()
    assert spec.isChecked()
    assert params["spec_draft_model"] == original["spec_draft_model"]
    assert params["spec_draft_n_max"] == 8
    assert "-md" not in _command(control, request["server_path"])
    assert "--spec-draft-n-max" not in _command(control, request["server_path"])
    control.undo_tuning(snapshot)
    assert control.collect_params() == original


def test_组合参数可精确回填且可撤销(control):
    original = control.collect_params()
    changes = dict(context_size=8192, parallel=4, load_mode="mmap", poll=0,
                   cache_type_k="q8_0", cache_type_v="q5_0", kv_unified=False,
                   no_kv_offload=False, cache_prompt=False, cache_ram=0)
    target = _target(control, **changes)
    snapshot = control.apply_tuning(target)
    actual = control.collect_params()
    assert {key: actual[key] for key in changes} == changes
    assert _command(control, target["server_path"]) == ProcessSupervisor._build_command(target)
    control.undo_tuning(snapshot)
    assert control.collect_params() == original


def test_恢复未设置不影响同组参数且完整撤销(control):
    kv = control._kv_params
    kv.restore_params({"kvu": False, "cache_ram": 512, "ctk": "q8_0"})
    kv._preempt.setCurrentText("开启")
    original = control.collect_params()
    target = _target(control)
    del target["kv_unified"], target["cache_ram"]
    snapshot = control.apply_tuning(target)
    command = _command(control, target["server_path"])
    assert command == ProcessSupervisor._build_command(target)
    assert {"--kv-unified", "--no-kv-unified", "--cache-ram"}.isdisjoint(command)
    assert control.collect_params()["cache_type_k"] == "q8_0"
    control.undo_tuning(snapshot)
    assert control.collect_params() == original
    assert kv._preempt.currentData() is True


def test_无法精确再现时回滚已修改的控件(control):
    control._ngl.setMaximum(40)
    original = control.collect_params()
    with pytest.raises(ValueError, match="复测命令不一致"):
        control.apply_tuning(_target(control, flash_attn="off", batch_size=1024, n_gpu_layers=97))
    assert control.collect_params() == original
    assert not control._inf_params.isChecked()


def test_另存预设不会修改当前设置且载入可复现正式启动(control, tmp_path):
    engine_dir = tmp_path / "调优引擎"
    engine_dir.mkdir()
    engine = engine_dir / "llama-server.exe"
    engine.touch()
    draft = tmp_path / "候选草稿.gguf"
    draft.touch()
    control._kv_params._cache_ram.setValue(512)
    control._sec_params.setChecked(True)
    control._sec_params._timeout.setValue(1200)
    original = control.collect_params()
    request = _target(control, server_path=str(engine), flash_attn="off", threads=8, moe_cache_cpu_share=0.0,
                      spec_type="draft-simple", spec_draft_model=str(draft), spec_draft_n_min=2,
                      spec_draft_n_max=12, spec_draft_p_min=0.25, spec_draft_p_split=0.2)

    with patch("ui.control_panel.QInputDialog.getText", return_value=("已调优", True)):
        control.save_tuning(request)
    assert control.collect_params() == original

    control._kv_params.setChecked(True)
    control._kv_params._cache_ram.setValue(1234)
    control._sec_params._api_key.setText("旧密钥")
    control._rea_params.setChecked(True)
    control._rea_params._chat_template_file.setText("旧模板.jinja")
    control._model_path.setText("另一个目录/测试模型.gguf")
    control._preset_combo.setCurrentText("已调优")
    control._load_preset()
    control._start()
    normal_start = control._supervisor.start.call_args.args[0]
    assert ProcessSupervisor._build_command(normal_start) == ProcessSupervisor._build_command(request)
    assert not control._kv_params.isChecked()
    assert not control._rea_params.isChecked()
    assert "api_key" not in normal_start


def test_拒绝覆盖旧预设时不写入新推荐(control):
    control._config.save_preset("手动设置", {"batch_size": 1024})
    with patch("ui.control_panel.QInputDialog.getText", return_value=("手动设置", True)), \
         patch("ui.control_panel.ConfirmDialog.exec", return_value=False) as confirm:
        control.save_tuning(_target(control, batch_size=512))
    confirm.assert_called_once_with()
    assert control._config.get_presets() == {"手动设置": {"batch_size": 1024}}


def test_旧预设的布尔值可以独立恢复闪存注意力(control):
    control._restore_from_preset({"flash_attn": False})
    assert control.collect_params()["flash_attn"] == "off"
    assert not control._kv_params.isChecked()


def test_调优预设原引擎缺失时不换用其他引擎(control, tmp_path):
    original = control.collect_params()
    with patch("ui.control_panel.QMessageBox.warning") as warning:
        control._restore_from_preset(dict(_autotune=True, server_path=str(tmp_path / "旧引擎.exe"), port=1234))
    warning.assert_called_once()
    assert control.collect_params() == original


def test_调优预设禁止静默缩减层数或容量(control, tmp_path):
    model = tmp_path / "model.gguf"
    model.touch()
    with patch("core.model_library._parse_gguf", return_value=MagicMock(context_length=4096, block_count=32)):
        for params in [dict(context_size=8192), dict(context_size=4096, n_gpu_layers=48)]:
            with pytest.raises(ValueError, match="无法精确复现"):
                control.save_tuning(_target(control, model_path=str(model), **params))
