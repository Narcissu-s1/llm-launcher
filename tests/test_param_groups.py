"""高级参数组 UI 测试。"""

import pytest

from ui.widgets.param_groups import (
    InferenceParams,
    KVCacheParams,
    MultimodalParams,
    ReasoningParams,
    SamplingParams,
)


@pytest.mark.parametrize(("group_class", "preset"), [
    pytest.param(
        SamplingParams, {"presence_penalty": 0.3, "frequency_penalty": 0.4}, id="采样惩罚",
    ),
    pytest.param(ReasoningParams, {
        "chat_template_file": "D:/templates/chat.jinja",
        "jinja": False, "reasoning": "on", "reasoning_format": "deepseek",
    }, id="聊天模板与推理"),
    pytest.param(KVCacheParams, {"cache_ram": -1, "kvu": False}, id="不限缓存并关闭统一KV"),
    pytest.param(
        MultimodalParams, {"mmproj_auto": False, "mmproj_offload": False}, id="多模态开关",
    ),
])
def test_高级参数按预设值回填(qapp, group_class, preset):
    group = group_class()
    group.restore_params(preset)
    params = group.collect_params()
    assert {key: params[key] for key in preset} == preset


def test_滑动窗口和全部前缀可回填(qapp):
    group = InferenceParams()
    group.setChecked(True)
    assert group.collect_params()["context_shift"] is False
    group.restore_params({"context_shift": True, "keep": -1, "poll": 0})
    params = group.collect_params()
    assert params["context_shift"] is True
    assert params["keep"] == -1
    assert params["poll"] == 0
