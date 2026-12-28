"""核对主窗口实际注册的后台回调与状态栏链接。"""

from threading import Thread

import pytest

from core.updater import UpdateInfo
from ui import app


@pytest.mark.integration
def test_后台通知经主线程显示更新链接(launcher_window, qapp):
    label = launcher_window._update_label
    callback = app.check_update_async.call_args.args[0]
    callback(UpdateInfo(False, "1.0", "1.0", ""))
    assert label.isHidden() and not label.text()

    url = "https://example.org/release?a=1&b=2"
    worker = Thread(target=callback, args=(UpdateInfo(True, "1.0", "2.0", url),))
    worker.start()
    worker.join(timeout=2)
    assert not worker.is_alive()
    assert label.isHidden()
    qapp.processEvents()
    assert not label.isHidden() and label.openExternalLinks()
    assert "v2.0" in label.text()
    assert '<a href="https://example.org/release?a=1&amp;b=2">' in label.text()
