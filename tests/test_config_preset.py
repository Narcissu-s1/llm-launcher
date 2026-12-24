"""预设交换格式和存储行为测试。"""

import json

import pytest

from core.config import ConfigStore
from core.config_preset import PresetFormatError, export_presets, import_presets
from core.model_library import model_name_from_path


@pytest.fixture
def store(tmp_path):
    return ConfigStore(str(tmp_path / "config.yaml"))


def test_导出导入保留通用和模型专属预设(store, tmp_path):
    embedding_params = {
        "alias": "embeddinggemma2", "embeddings": True, "pooling": "mean",
        "context_size": 2048, "batch_size": 2048, "ubatch_size": 2048,
    }
    presets = {"code": {"temp": 0.2, "top_p": 0.9}, "向量": embedding_params}
    model_presets = {
        "code": {"temp": 0.3, "n_gpu_layers": 20},
        "embeddinggemma": embedding_params,
    }
    for name, params in presets.items():
        store.save_preset(name, params)
    for name, params in model_presets.items():
        store.save_model_preset(name, params)

    dest = ConfigStore(str(tmp_path / "imported.yaml"))
    result = import_presets(dest, export_presets(store))

    assert set(result["presets_added"]) == set(presets)
    assert set(result["model_presets_added"]) == set(model_presets)
    assert dest.get_presets() == presets
    assert {name: dest.get_model_preset(name) for name in model_presets} == model_presets
    assert dest.get_model_preset("向量") == {}


def test_空配置导出完整交换结构(store):
    assert json.loads(export_presets(store)) == {
        "version": 1, "presets": {}, "model_presets": {},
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
    }))

    assert set(result["presets_added"]) == {"replace", "added"}
    assert store.get_presets() == {
        "replace": {"new": True}, "keep": {"temp": 0.5}, "added": {"temp": 0.7},
    }


@pytest.mark.parametrize(("path", "name"), [
    ("D:/models/qwen2.5-7b-instruct-q4_k_m.gguf", "qwen2.5-7b-instruct-q4_k_m"),
    (r"C:\models\sub\llama-3.1-8b.Q8_0.gguf", "llama-3.1-8b.Q8_0"),
    ("a.gguf", "a"),
    ("/no/dir/", ""),
])
def test_模型路径转换为预设名(path, name):
    assert model_name_from_path(path) == name
