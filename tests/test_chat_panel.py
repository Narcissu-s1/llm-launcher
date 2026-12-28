"""聊天面板 Markdown 渲染和流式请求测试。"""

from io import BytesIO
from unittest.mock import patch

import pytest
from PySide6.QtGui import QFont
from PySide6.QtTest import QSignalSpy


@pytest.fixture
def panel(qapp, tmp_path):
    from core.config import ConfigStore
    from ui.widgets.chat_panel import ChatPanel

    return ChatPanel(ConfigStore(str(tmp_path / "config.yaml")))


def test_助手消息以基础markdown渲染(panel):
    """标题、加粗、列表和行内代码应由 QTextEdit 渲染为富文本。"""
    panel._display_messages = [
        ("用户", "请列出要点"),
        ("助手", "# 标题\n\n**加粗**\n\n- 条目\n\n`code`"),
    ]

    panel._render_display()

    document = panel._display.document()
    assert document.find("加粗").charFormat().fontWeight() >= QFont.Weight.Bold
    assert document.find("条目").currentList() is not None
    assert "code" in panel._display.toPlainText()


def test_首片立即显示且连续分片每个窗口只重绘一次(panel):
    panel._display_messages = [("用户", "问题"), ("助手", "")]
    changes = QSignalSpy(panel._display.textChanged)
    panel._append_token("首片")
    assert "首片" in panel._display.toPlainText()
    for _ in range(100):
        panel._append_token("字")
    assert changes.count() == 1
    assert changes.wait(1000)
    assert "首片" + "字" * 100 in panel._display.toPlainText()
    panel._finish_assistant_message()
    assert changes.count() == 2


def test_滚动查看历史时保留位置和选区并可恢复跟随(panel, qapp):
    panel.resize(760, 350)
    panel.show()
    panel._display_messages = [("用户", "旧记录\n\n" * 40), ("助手", "")]
    panel._render_display()
    qapp.processEvents()
    display = panel._display
    scroll = display.verticalScrollBar()
    display.setTextCursor(display.document().find("旧记录"))
    offset = scroll.maximum() // 3
    assert offset > 0
    scroll.setValue(offset)
    panel._append_token("新回答\n\n" * 10)
    assert scroll.value() == offset
    assert display.textCursor().selectedText() == "旧记录"
    scroll.setValue(scroll.maximum())
    panel._append_token("后续内容\n\n" * 10)
    panel._finish_assistant_message()
    assert scroll.value() == scroll.maximum()
    panel.close()


@pytest.mark.parametrize("failed", [False, True])
def test_后台请求结束或出错都显示尚未刷新的尾段(panel, qapp, failed):
    data = (
        b'data: {"choices":[{"delta":{"content":"**bo"}}]}\n'
        b'data: {"choices":[{"delta":{"content":"ld**"}}]}\n'
    )
    if failed:
        data += b'data: {}\n'
    else:
        data += b'data: {"choices":[{"delta":{},"finish_reason":"stop"}],"timings":{"predicted_n":2}}\n'
    panel._input.setText("问题")
    with patch("urllib.request.urlopen", return_value=BytesIO(data)):
        panel._send()
        assert panel._active_worker.wait(2000)
        qapp.processEvents()

    assert not panel._render_timer.isActive()
    assert not panel._workers and panel._btn_send.isEnabled()
    visible = panel._display.toPlainText()
    assert "bold" in visible and "**bold**" not in visible
    if failed:
        assert panel._display_messages[-1][0] == "错误"
        assert panel._messages == [{"role": "user", "content": "问题"}]
    else:
        assert panel._messages[-1] == {"role": "assistant", "content": "**bold**"}
        assert "生成 2 tok" in panel._stats.text()
        panel._btn_clear.click()
        assert not panel._messages and not panel._display.toPlainText()
        assert panel._stats.isHidden()


@pytest.mark.parametrize("clear", [False, True])
def test_生成中回车不重复发送且停止或清空后忽略旧请求(panel, clear):
    with patch("ui.widgets.chat_panel._ChatWorker.start"):
        panel._input.setText("第一问")
        panel._send()
        old = panel._active_worker
        old.token.emit("第一")
        old.token.emit("答")
        panel._input.setText("第二问")
        panel._input.returnPressed.emit()
        assert panel._input.text() == "第二问"
        assert panel._workers == [old]
        if clear:
            panel._btn_clear.click()
            assert not panel._messages and not panel._display.toPlainText()
            assert not panel._display_messages and not panel._assistant_buffer
        else:
            panel._btn_stop.click()
            assert panel._messages[-1]["content"] == "第一答"
        assert old._stopped and not panel._render_timer.isActive()
        panel._send()
        current = panel._active_worker
        current.token.emit("第二答")
        old.token.emit("已过期")
        old.timings.emit({"gen_n": 100})
        old.error_message = "旧错误"
        old.finished.emit()
        assert panel._workers == [current] and not panel._btn_send.isEnabled()
        assert panel._stats.isHidden()
        current.finished.emit()
        assert panel._display_messages[-1] == ("助手", "第二答")
        assert panel._messages[-1]["content"] == "第二答"
        assert len(panel._messages) == (2 if clear else 4)
