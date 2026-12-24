"""ConfigStore 单元测试。"""

from unittest.mock import patch

import pytest

from core.config import ConfigStore


def test_文件不存在时返回默认值(tmp_path):
    config = ConfigStore(str(tmp_path / "config.yaml")).load()
    assert config["model"]["last_path"] == ""
    assert config["model"]["mmproj_path"] == ""
    expected = {
        "port": 8080, "host": "127.0.0.1",
        "alias": "", "embeddings": False, "pooling": "auto",
        "cache_type_k": "f16", "cache_type_v": "f16", "kv_unified": True,
        "no_kv_offload": False, "flash_attn": "auto", "cache_prompt": True,
        "cache_idle_slots": True,
        "threads": -1, "threads_batch": -1, "batch_size": 2048,
        "ubatch_size": 512, "threads_http": -1, "no_warmup": False,
        "n_gpu_layers": "auto", "load_mode": "auto",
        "temp": 0.6, "top_k": 40, "top_p": 0.9, "min_p": 0.05,
        "repeat_penalty": 1.1, "presence_penalty": 0.0, "frequency_penalty": 0.0,
        "seed": -1, "n_predict": -1, "chat_template_file": "",
        "reasoning": "auto", "reasoning_format": "auto", "reasoning_budget": -1,
        "mmproj_auto": True, "mmproj_offload": True, "image_min_tokens": 0,
        "image_max_tokens": 0,
        "api_key": "", "timeout": 3600, "metrics": False, "slots": True,
    }
    assert {key: config["server"][key] for key in expected} == expected


def test_嵌套设置保存后可重读且不留临时文件(tmp_path):
    path = tmp_path / "config.yaml"
    store = ConfigStore(str(path))
    store.set("model.last_path", "D:/models/test.gguf")
    assert store.get("server.port") == 8080
    store.set("server.port", 7777)

    reloaded = ConfigStore(str(path))
    assert reloaded.get("model.last_path") == "D:/models/test.gguf"
    assert reloaded.get("server.port") == 7777
    assert list(tmp_path.iterdir()) == [path]


def test_损坏文件自动恢复(tmp_path):
    path = tmp_path / "config.yaml"
    damaged = "::: 这不是合法的 YAML :::"
    path.write_text(damaged, encoding="utf-8")

    config = ConfigStore(str(path)).load()

    assert config["server"]["port"] == 8080
    backup, = tmp_path.glob("config.yaml.broken-*")
    assert backup.read_text(encoding="utf-8") == damaged


@pytest.mark.parametrize("failure", ["yaml.safe_dump", "os.replace"])
def test_原子写失败保留原文件并清理临时文件(tmp_path, failure):
    path = tmp_path / "config.yaml"
    original = b"server:\n  port: 8081\n"
    path.write_bytes(original)
    store = ConfigStore(str(path))
    with patch("core.config." + failure, side_effect=OSError("写入中断")):
        with pytest.raises(OSError, match="写入中断"):
            store.set("server.port", 9000)
    assert path.read_bytes() == original
    assert list(tmp_path.iterdir()) == [path]


@pytest.mark.parametrize(("settings", "expected"), [
    pytest.param("", ("", False, "auto"), id="补全缺失字段"),
    pytest.param(
        "  alias: embeddinggemma2\n  embeddings: true\n  pooling: mean\n",
        ("embeddinggemma2", True, "mean"),
        id="保留已有值",
    ),
])
def test_旧配置补全嵌入默认且保留已有值(tmp_path, settings, expected):
    path = tmp_path / "config.yaml"
    path.write_text("server:\n  port: 9090\n" + settings, encoding="utf-8")

    server = ConfigStore(str(path)).load()["server"]

    assert (server["alias"], server["embeddings"], server["pooling"]) == expected
    assert server["port"] == 9090
