"""固定各搜索位置，不依赖开发机是否安装了 llama-server。"""

from unittest.mock import Mock

import pytest

from core.model_resolver import ModelResolver


def test_按配置目录搜索目录和环境变量依次回退(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    configured = tmp_path / "configured"
    extra = tmp_path / "extra"
    for folder in (configured, extra):
        folder.mkdir()
        (folder / "llama-server.exe").touch()
    monkeypatch.setattr("shutil.which", Mock(return_value="from-path"))

    resolver = ModelResolver(str(configured), [str(extra)])
    assert resolver.resolve() == str(configured / "llama-server.exe")
    assert ModelResolver("", [str(extra)]).resolve() == str(extra / "llama-server.exe")
    assert ModelResolver(str(tmp_path / "missing")).resolve() == "from-path"


def test_没有可用引擎时报告错误(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("shutil.which", Mock(return_value=None))
    with pytest.raises(FileNotFoundError, match="llama-server"):
        ModelResolver().resolve()
