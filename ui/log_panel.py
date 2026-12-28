"""服务日志。整批追加纯文本，单独着色，保留原始命令和缩进。"""

from collections import deque
from datetime import datetime

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import (
    QColor, QKeySequence, QShortcut, QSyntaxHighlighter, QTextCursor, QTextDocument,
)
from PySide6.QtWidgets import (
    QApplication, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit,
    QPushButton, QToolButton, QVBoxLayout, QWidget,
)

_MAX_LINES = 5000


class _LogColors(QSyntaxHighlighter):
    def highlightBlock(self, text):
        # QTextDocument 的位置按 UTF-16 计数，不能用 Python 字符数截断含表情的行。
        self.setFormat(0, 8, QColor("#8298b6"))
        line = text[9:].lower()
        if line.startswith((">>> ", "    ")):
            color = "#88baff"
        elif any(word in line for word in ("error", "failed", "oom", "out of memory", "killed")):
            color = "#ff969b"
        elif "warn" in line:
            color = "#ffca7a"
        elif any(word in line for word in ("loaded", "listening", "success", "ready")):
            color = "#61debe"
        else:
            return
        self.setFormat(9, self.currentBlock().length() - 10, QColor(color))


class LogPanel(QWidget):
    def __init__(self):
        super().__init__()
        self._pending = deque(maxlen=_MAX_LINES)
        self._timer = QTimer(self, singleShot=True, interval=33)
        self._timer.timeout.connect(self._flush)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 12)
        layout.setSpacing(10)
        header = QHBoxLayout()
        header.setSpacing(6)
        self._search = QLineEdit()
        self._search.setPlaceholderText("查找日志    Ctrl+F")
        self._search.setClearButtonEnabled(True)
        self._search.textChanged.connect(lambda: self._find(restart=True))
        self._search.returnPressed.connect(self._find)
        header.addWidget(self._search, 1)
        self._miss = QLabel("未找到")
        self._miss.setStyleSheet("color:#b45309;")
        self._miss.hide()
        header.addWidget(self._miss)
        for arrow, tip, backwards in (("↑", "上一处  Shift+Enter", True), ("↓", "下一处  Enter", False)):
            button = QToolButton()
            button.setText(arrow)
            button.setFixedSize(28, 28)
            button.setToolTip(tip)
            button.setAccessibleName(tip)
            button.setStyleSheet(
                "QToolButton {color:#475569; border:none; border-radius:5px; font-size:17px; padding:4px 7px;}"
                "QToolButton:hover {color:#2563eb; background:#eff6ff;}"
            )
            button.clicked.connect(lambda checked=False, back=backwards: self._find(back))
            header.addWidget(button)
        self._latest = QPushButton("回到底部")
        self._latest.setStyleSheet(
            "QPushButton {color:#2563eb; background:#eff6ff; border-color:#bfdbfe;}"
            "QPushButton:disabled {color:#8799af; background:#f8fafc; border-color:#e2e8f0;}"
        )
        self._latest.setEnabled(False)
        self._latest.clicked.connect(self._scroll_to_bottom)
        header.addWidget(self._latest)
        copy = QPushButton("复制")
        copy.setToolTip("复制全部日志")
        copy.clicked.connect(self.copy_all)
        header.addWidget(copy)
        clear = QPushButton("清空")
        clear.clicked.connect(self.clear)
        header.addWidget(clear)
        layout.addLayout(header)

        self._log = QPlainTextEdit()
        self._log.setReadOnly(True)
        self._log.setMaximumBlockCount(_MAX_LINES)
        self._log.setStyleSheet("""
            QPlainTextEdit {
                background:#101d31; color:#d9e4f3; border:none; border-radius:8px;
                font-family:Consolas, 'Microsoft YaHei'; font-size:13px; padding:10px;
                selection-background-color:#ffda7e; selection-color:#101d31;
            }
            QScrollBar:vertical {background:#101d31;}
            QScrollBar::handle:vertical {background:#415875;}
            QScrollBar::handle:vertical:hover {background:#607da1;}
        """)
        self._colors = _LogColors(self._log.document())
        self._scroll = self._log.verticalScrollBar()
        self._scroll.valueChanged.connect(self._update_latest)
        self._scroll.rangeChanged.connect(self._update_latest)
        layout.addWidget(self._log)

        self._empty = QLabel(
            '<p style="color:#79afff;font:600 26px Consolas;">&gt;_</p>'
            '<p style="color:#dae7f8;font-size:16px;font-weight:600;">等待日志输出</p>'
            '<span style="color:#9aafc9;">启动服务后，可在这里查看启动命令和运行日志</span>'
        )
        self._empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._empty.setWordWrap(True)
        self._empty.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        QVBoxLayout(self._log.viewport()).addWidget(self._empty)
        QShortcut(QKeySequence.StandardKey.Find, self, self._focus_search)
        for key in ("Shift+Return", "Shift+Enter"):
            shortcut = QShortcut(QKeySequence(key), self._search, lambda: self._find(True))
            shortcut.setContext(Qt.ShortcutContext.WidgetShortcut)
        escape = QShortcut(QKeySequence("Esc"), self, self._end_search)
        escape.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)

    def add_line(self, line: str):
        self._pending.append(f"{datetime.now():%H:%M:%S} {line}")
        if not self._timer.isActive():
            self._timer.start()

    def _flush(self):
        if not self._pending:
            return
        self._timer.stop()
        self._empty.hide()
        follow = self._scroll.value() == self._scroll.maximum()
        if not follow:
            # 批量淘汰旧行时，Qt 只会自动补偿一行。用首个可见段落保留阅读位置和折行偏移。
            anchor = QTextCursor(self._log.firstVisibleBlock())
            offset = self._scroll.value() - anchor.block().firstLineNumber()
        batch = "\n".join(self._pending)
        self._pending.clear()
        self._log.appendPlainText(batch)
        if not self._miss.isHidden() and self._search.text().casefold() in batch.casefold():
            self._miss.hide()
        if follow:
            self._scroll_to_bottom()
        else:
            self._scroll.setValue(anchor.block().firstLineNumber() + offset)

    def _scroll_to_bottom(self):
        self._scroll.setValue(self._scroll.maximum())

    def _update_latest(self):
        self._latest.setEnabled(self._scroll.value() < self._scroll.maximum())

    def _focus_search(self):
        self._search.setFocus()
        self._search.selectAll()

    def _end_search(self):
        self._search.clear()
        self._log.setFocus()

    def _find(self, backwards=False, *, restart=False):
        self._flush()
        text = self._search.text()
        cursor = self._log.textCursor()
        self._miss.hide()
        if text:
            flags = QTextDocument.FindFlag.FindBackward if backwards else QTextDocument.FindFlag(0)
            document = self._log.document()
            match = document.find(text, 0 if restart else cursor, flags)
            if match.isNull() and not restart:
                # 搜索到头后从另一端继续。
                match = document.find(text, document.characterCount() - 1 if backwards else 0, flags)
            if not match.isNull():
                self._log.setTextCursor(match)
                return
            self._miss.show()
        cursor.clearSelection()
        self._log.setTextCursor(cursor)

    def clear(self):
        self._timer.stop()
        self._pending.clear()
        self._log.clear()
        self._search.clear()
        self._empty.show()

    def copy_all(self):
        self._flush()
        QApplication.clipboard().setText(self._log.toPlainText())
