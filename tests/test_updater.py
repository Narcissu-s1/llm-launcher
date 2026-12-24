"""只替换 HTTP 传输，版本判断、错误处理和异步回调均走真实代码。"""

from io import BytesIO
from urllib.error import URLError
from unittest.mock import Mock

import pytest

from core import updater


@pytest.mark.parametrize("tag, current, expected", [
    ("v1.0.1", "1.0.0", True),
    ("v1.9.9", "1.10.0", False),
    ("  v2.0  ", "1.9.9", True),
    ("v2.0.0", "2.0", False),
    ("1.0.0-rc1", "1.0.0", False),
])
def test_发布版本与当前版本比较(monkeypatch, tag, current, expected):
    data = f'{{"tag_name":"{tag}", "html_url":"https://example.org/release"}}'.encode()
    monkeypatch.setattr(updater.urllib.request, "urlopen", Mock(return_value=BytesIO(data)))
    info = updater.check_update(current=current)
    assert info.error is None
    assert info.has_update is expected
    assert info.release_url == "https://example.org/release"


def test_离线时异步通知失败且捕获回调异常(monkeypatch, caplog):
    monkeypatch.setattr(updater.urllib.request, "urlopen", Mock(side_effect=URLError("offline")))
    callback = Mock(side_effect=RuntimeError("callback failed"))
    worker = updater.check_update_async(callback, current="1.0.0")
    worker.join(timeout=2)

    assert not worker.is_alive()
    callback.assert_called_once()
    info = callback.call_args.args[0]
    assert not info.has_update and not info.release_url
    assert "offline" in info.error
    assert "callback failed" in caplog.text
