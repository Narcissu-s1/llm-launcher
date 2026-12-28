"""验证日志批量显示、原文查找和回看。"""

from unittest.mock import patch

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QSignalSpy, QTest

from ui.log_panel import LogPanel


@pytest.fixture
def panel(qapp):
    view = LogPanel()
    view.resize(560, 260)
    view.show()
    qapp.processEvents()
    yield view
    view.close()
    view.deleteLater()


def test_日志合批保留原文并在复制前刷新(panel):
    changes = QSignalSpy(panel._log.textChanged)
    lines = [">>> 启动命令:", "    --alias", "    A & B  <think>  中文🙂", "error: out of memory"]
    for line in lines:
        panel.add_line(line)
    assert changes.count() == 0
    assert changes.wait(1000)
    assert changes.count() == 1
    assert [row[9:] for row in panel._log.toPlainText().splitlines()] == lines
    assert panel._empty.isHidden()

    panel.add_line("last")
    with patch("ui.log_panel.QApplication.clipboard") as clipboard:
        panel.copy_all()
        copied, = clipboard.return_value.setText.call_args.args
        assert copied == panel._log.toPlainText()
        assert copied.endswith(" last")


def test_日志截断旧行和清空待刷内容(panel):
    for i in range(5001):
        panel.add_line(str(i))
    panel._flush()
    panel.add_line("5001")
    panel._flush()
    assert panel._log.blockCount() == 5000
    assert panel._log.document().firstBlock().text()[9:] == "2"
    panel._log.verticalScrollBar().setValue(100)
    first_visible = panel._log.firstVisibleBlock().text()
    for i in range(25):
        panel.add_line(f"新增 {i}")
    panel._flush()
    assert panel._log.firstVisibleBlock().text() == first_visible
    panel.add_line("清空前最后一条")
    panel.clear()
    panel._flush()
    assert not panel._timer.isActive()
    assert panel._log.toPlainText() == ""
    assert panel._empty.isVisible()


def test_回看日志时不抢滚动位置并可恢复跟随(panel):
    for i in range(100):
        panel.add_line(str(i))
    panel._flush()
    scroll = panel._log.verticalScrollBar()
    assert scroll.value() == scroll.maximum() > 0
    previous = scroll.maximum() - 1
    scroll.setValue(previous)
    panel.add_line("不打断回看")
    panel._flush()
    assert scroll.value() == previous
    assert panel._latest.isEnabled()
    panel._latest.click()
    panel.add_line("继续跟随")
    panel._flush()
    assert scroll.value() == scroll.maximum()
    assert not panel._latest.isEnabled()


def test_查找支持双向循环和退出(panel):
    panel.add_line("info")
    panel.add_line("Error: first")
    panel.add_line("error: second")
    panel._log.setFocus()
    QTest.keyClick(panel._log, Qt.Key.Key_F, Qt.KeyboardModifier.ControlModifier)
    assert panel._search.hasFocus()
    panel._search.setText("error")
    assert panel._log.textCursor().selectedText() == "Error"
    QTest.keyClick(panel._search, Qt.Key.Key_Return)
    assert panel._log.textCursor().selectedText() == "error"
    QTest.keyClick(panel._search, Qt.Key.Key_Return)
    assert panel._log.textCursor().selectedText() == "Error"
    QTest.keyClick(panel._search, Qt.Key.Key_Return, Qt.KeyboardModifier.ShiftModifier)
    assert panel._log.textCursor().selectedText() == "error"
    panel._search.setText("没有这条日志")
    assert panel._miss.isVisible()
    panel.add_line("没有这条日志")
    panel._flush()
    assert panel._miss.isHidden()
    QTest.keyClick(panel._search, Qt.Key.Key_Return)
    assert panel._log.textCursor().selectedText() == "没有这条日志"
    QTest.keyClick(panel._search, Qt.Key.Key_Escape)
    assert not panel._search.text()
    assert not panel._log.textCursor().hasSelection()
    assert panel._log.hasFocus()
