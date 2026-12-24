"""高级参数组 UI 测试。"""

import pytest

from ui.widgets.param_groups import (
    InferenceParams,
    KVCacheParams,
    MultimodalParams,
    ReasoningParams,
    SamplingParams,
    SecurityParams,
    SpeculativeParams,
)


@pytest.mark.parametrize(("group_class", "preset"), [
    pytest.param(
        SamplingParams, {"presence_penalty": 0.3, "frequency_penalty": 0.4}, id="采样惩罚",
    ),
    pytest.param(ReasoningParams, {
        "chat_template_file": "D:/templates/chat.jinja",
        "jinja": False, "reasoning": "on", "reasoning_format": "deepseek",
    }, id="聊天模板与推理"),
    pytest.param(ReasoningParams, {"reasoning_format": "none"}, id="明确关闭推理格式"),
    pytest.param(
        MultimodalParams, {"mmproj_auto": False, "mmproj_offload": False}, id="多模态开关",
    ),
])
def test_高级参数按预设值回填(qapp, group_class, preset):
    group = group_class()
    group.restore_params(preset)
    params = group.collect_params()
    assert {key: params[key] for key in preset} == preset


@pytest.mark.parametrize("cache_type", [
    "f32", "f16", "bf16", "f8_e4m3", "q8_0", "q4_0", "q4_1", "iq4_nl", "q5_0", "q5_1",
])
def test_K和V缓存类型均可回填(qapp, cache_type):
    group = KVCacheParams()
    group.restore_params({"ctk": cache_type, "ctv": cache_type})
    params = group.collect_params()
    assert params["ctk"] == params["ctv"] == cache_type


@pytest.mark.parametrize("cache_ram", [-1, 0, 8192])
def test_缓存容量特殊值与关闭统一KV可回填(qapp, cache_ram):
    group = KVCacheParams()
    group.restore_params({"cache_ram": cache_ram, "kvu": False})
    params = group.collect_params()
    assert params["cache_ram"] == cache_ram
    assert params["kvu"] is False


@pytest.mark.parametrize("spec_type", ["draft-dflash", "draft-dspark", "draft-dflash2", "draft-lilicorr"])
def test_新增投机类型回填(qapp, spec_type):
    group = SpeculativeParams()
    group.restore_params({"spec_type": spec_type})
    assert group.collect_params()["spec_type"] == spec_type


def test_滑动窗口和全部前缀可回填(qapp):
    group = InferenceParams()
    group.setChecked(True)
    assert group.collect_params()["context_shift"] is False
    group.restore_params({"context_shift": True, "keep": -1, "poll": 0})
    params = group.collect_params()
    assert params["context_shift"] is True
    assert params["keep"] == -1
    assert params["poll"] == 0


def test_读写超时默认值与旧预设回填(qapp):
    group = SecurityParams()
    group.setChecked(True)
    assert group.collect_params()["timeout"] == 3600
    group.restore_params({"timeout": 1200})
    assert group.collect_params()["timeout"] == 1200
