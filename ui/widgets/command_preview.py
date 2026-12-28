"""只读预览下次启动时传给 llama-server 的命令。"""

import subprocess

from PySide6.QtWidgets import (
    QApplication, QDialog, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QVBoxLayout,
)

from core.model_resolver import ModelResolver
from core.process_manager import ProcessSupervisor


class CommandPreview(QDialog):
    def __init__(self, params, llama_dir, parent=None):
        super().__init__(parent)
        self.setWindowTitle("启动命令预览")
        self.resize(680, 320)
        args = params.copy()
        notes = []
        try:
            args["server_path"] = ModelResolver(llama_dir).resolve()
        except FileNotFoundError:
            args["server_path"] = "llama-server.exe"
            notes.append("未找到引擎，暂用文件名")
        source = "models_dir" if args["router_mode"] else "model_path"
        if not args[source]:
            name = "模型目录" if args["router_mode"] else "模型文件"
            args[source] = "模型目录" if args["router_mode"] else "模型文件.gguf"
            notes.append(f"未选择{name}")
        if args.get("api_key"):
            args["api_key"] = "******"
            notes.append("API Key 已隐藏")
        command = subprocess.list2cmdline(ProcessSupervisor._build_command(args))

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(12)
        heading = QLabel("下次启动  ·  Windows 命令行")
        heading.setStyleSheet("font-size:16px; font-weight:600;")
        layout.addWidget(heading)
        preview = QPlainTextEdit(readOnly=True)
        preview.setStyleSheet(
            "background:#101d31; color:#d9e4f3; border:0; border-radius:8px;"
            "font-family:Consolas,'Microsoft YaHei'; font-size:14px; padding:12px;"
        )
        preview.setPlainText(command)
        layout.addWidget(preview, 1)
        if notes:
            note = QLabel(" · ".join(notes))
            note.setWordWrap(True)
            note.setStyleSheet("color:#995509;")
            layout.addWidget(note)
        footer = QHBoxLayout()
        footer.addWidget(QLabel("根据当前面板生成，未执行。"))
        footer.addStretch()
        close = QPushButton("关闭")
        close.clicked.connect(self.accept)
        footer.addWidget(close)
        copy = QPushButton("复制命令")
        copy.setObjectName("btnPrimary")
        copy.clicked.connect(lambda: QApplication.clipboard().setText(command))
        copy.clicked.connect(lambda: copy.setText("已复制"))
        footer.addWidget(copy)
        layout.addLayout(footer)
