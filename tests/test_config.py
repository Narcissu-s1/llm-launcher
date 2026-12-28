"""ConfigStore 单元测试。"""

from unittest.mock import patch

import pytest
import yaml

from core.config import DEFAULT_CONFIG, ConfigStore


def test_首次加载写入完整默认配置且只监听本机(tmp_path):
    path = tmp_path / "config.yaml"
    config = ConfigStore(str(path)).load()
    assert yaml.safe_load(path.read_text(encoding="utf-8")) == config == DEFAULT_CONFIG
    assert config["server"]["host"] == "127.0.0.1"
    assert config["server"]["port"] == 8080


def test_嵌套设置保存后可重读且不留临时文件(tmp_path):
    path = tmp_path / "config.yaml"
    store = ConfigStore(str(path))
    store.set("model.last_path", "D:/models/test.gguf")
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


def test_旧配置补全缺失字段并保留用户已有值(tmp_path):
    path = tmp_path / "config.yaml"
    path.write_text("server:\n  port: 9090\n  alias: my-model\n", encoding="utf-8")
    server = ConfigStore(str(path)).load()["server"]
    assert server == {**DEFAULT_CONFIG["server"], "port": 9090, "alias": "my-model"}
