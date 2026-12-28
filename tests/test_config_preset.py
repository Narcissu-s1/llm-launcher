"""预设交换格式和存储行为测试。"""

import json

import pytest

from core.config import ConfigStore
from core.config_preset import PresetFormatError, export_presets, import_presets
from core.model_library import model_name_from_path


@pytest.fixture
def store(tmp_path):
    return ConfigStore(str(tmp_path / "config.yaml"))


def test_导出格式区分同名的通用和模型专属预设(tmp_path):
    path = str(tmp_path / "config.yaml")
    store = ConfigStore(path)
    store.save_model_preset("代码", {"temp": 0.3})
    store.save_preset("代码", {"temp": 0.2})
    assert json.loads(export_presets(ConfigStore(path))) == {
        "version": 1,
        "presets": {"代码": {"temp": 0.2}},
        "model_presets": {"代码": {"temp": 0.3}},
    }


@pytest.mark.parametrize(("preset_text", "message"), [
    pytest.param('{"version": 999}', "version", id="不支持的版本"),
    pytest.param("not a json", "JSON", id="无效JSON"),
])
def test_无效预设格式抛异常(store, preset_text, message):
    with pytest.raises(PresetFormatError, match=message):
        import_presets(store, preset_text)


def test_导入仅替换同名预设并跳过非法项(store):
    store.save_preset("replace", {"old": True})
    store.save_preset("keep", {"temp": 0.5})
    result = import_presets(store, json.dumps({
        "version": 1,
        "presets": {"bad": "not a dict", "replace": {"new": True}, "added": {"temp": 0.7}},
        "model_presets": {"qwen": {"threads": 4}},
    }))

    assert set(result["presets_added"]) == {"replace", "added"}
    assert result["model_presets_added"] == ["qwen"]
    assert store.get_model_preset("qwen") == {"threads": 4}
    assert store.get_presets() == {
        "replace": {"new": True}, "keep": {"temp": 0.5}, "added": {"temp": 0.7},
    }


@pytest.mark.parametrize(("path", "name"), [
    ("D:/models/qwen2.5-7b-instruct-q4_k_m.gguf", "qwen2.5-7b-instruct-q4_k_m"),
    (r"C:\models\sub\llama-3.1-8b.Q8_0.gguf", "llama-3.1-8b.Q8_0"),
])
def test_模型路径转换为预设名(path, name):
    assert model_name_from_path(path) == name
