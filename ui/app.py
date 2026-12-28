import logging
import os
import sys
from pathlib import Path
from PySide6.QtWidgets import (
    QMainWindow, QWidget, QHBoxLayout, QVBoxLayout, QSplitter,
    QApplication, QTabWidget, QFrame, QLabel, QPushButton, QSizePolicy
)
from PySide6.QtCore import Qt, QByteArray, Signal
from PySide6.QtGui import QIcon

from core.config import ConfigStore
from ui import styles
from core.events import EventBus
from core.process_manager import ProcessSupervisor, ProcessStatus
from core.updater import check_update_async, UpdateInfo
from ui.bridge import AppBridge
from ui.control_panel import ControlPanel
from ui.log_panel import LogPanel
from ui.widgets.monitor_panel import MonitorPanel
from ui.widgets.model_library_panel import ModelLibraryPanel
from ui.widgets.download_panel import DownloadPanel
from ui.widgets.chat_panel import ChatPanel
from ui.widgets.guide_panel import GuidePanel
from ui.widgets.usage_guide_panel import UsageGuidePanel
from ui.autotune_controller import AutoTuneController
from ui.widgets.autotune_panel import AutoTunePanel
from ui.widgets.tray_icon import TrayIcon

logger = logging.getLogger(__name__)


class LlamaLauncherApp(QMainWindow):
    # 后台线程 → 主线程：更新检查结果（PySide Signal 跨线程自动 queued marshalling）
    update_info_received = Signal(object)
    def __init__(self):
        super().__init__()
        self.setWindowTitle("LLM Launcher")
        self.resize(1200, 800)

        _base = os.path.dirname(os.path.abspath(sys.argv[0]))
        self.setWindowIcon(QIcon(os.path.join(_base, "assets", "icon.png")))
        self._config = ConfigStore(os.path.join(_base, "config.yaml"))
        self._bus = EventBus()
        self._supervisor = ProcessSupervisor(self._bus)
        self._bridge = AppBridge(self._bus)
        # 状态栏更新提示 label：先占位,_build_ui 会构造并赋值真正的 QLabel
        self._update_label = None

        self._build_ui()
        self._connect_signals()
        self._restore_geometry()
        self._tray = TrayIcon(self, self._supervisor, self._bridge)
        self._tuning = AutoTuneController(self, Path(_base) / "autotune_history")

        # 启动后台检查更新（不阻塞 UI）
        check_update_async(self._on_update_info)

        # 应用全局样式
        self.setStyleSheet(styles.LIGHT_THEME)

    def _build_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        root = QHBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # 左侧状态线 (3px)
        self._status_line = QFrame()
        self._status_line.setFixedWidth(3)
        self._status_line.setObjectName("statusLine")
        self._status_line.setStyleSheet(styles.get_status_line_qss(styles.COLORS["status_stopped"]))
        root.addWidget(self._status_line)

        # 左侧面板：只有控制面板
        self._control = ControlPanel(self._config, self._supervisor)
        self._control.setFixedWidth(400)
        root.addWidget(self._control)

        # 右侧工作区，底部预留运行监控
        right_splitter = QSplitter(Qt.Orientation.Vertical)

        self._right_tabs = QTabWidget()
        self._log_panel = LogPanel()
        self._library = ModelLibraryPanel(self._config)
        self._download = DownloadPanel(self._config)
        self._chat = ChatPanel(self._config)
        self._autotune = AutoTunePanel()
        self._right_tabs.addTab(self._log_panel, "日志")
        self._right_tabs.addTab(self._library, "模型库")
        self._right_tabs.addTab(self._download, "下载")
        self._right_tabs.addTab(self._chat, "聊天")
        self._right_tabs.addTab(self._autotune, "自动调优")
        self._right_tabs.tabBar().setExpanding(False)

        # 两份长指南首次打开时再创建，切换后保留各自的阅读位置。
        corner = QWidget()
        buttons = QHBoxLayout(corner)
        buttons.setContentsMargins(0, 0, 10, 0)
        buttons.setSpacing(6)
        self._guides = {}
        self._guide_buttons = {}
        for title, factory in (("使用指南", UsageGuidePanel), ("参数指南", GuidePanel)):
            button = QPushButton(title, checkable=True)
            button.clicked.connect(lambda checked, key=title, make=factory: self._toggle_guide(key, make))
            buttons.addWidget(button)
            self._guide_buttons[title] = button
        self._right_tabs.setCornerWidget(corner, Qt.Corner.TopRightCorner)
        self._right_tabs.currentChanged.connect(self._sync_guide_buttons)

        self._monitor = MonitorPanel(self._supervisor)
        right_splitter.addWidget(self._right_tabs)
        right_splitter.addWidget(self._monitor)
        right_splitter.setStretchFactor(0, 1)
        right_splitter.setStretchFactor(1, 0)
        right_splitter.setSizes([660, 120])
        right_splitter.setChildrenCollapsible(False)
        right_splitter.setHandleWidth(4)
        right_splitter.setStyleSheet("QSplitter > QSplitter { border: none; } QSplitter::handle { background: transparent; }")
        root.addWidget(right_splitter, stretch=1)

        # 状态栏
        self._status_label = QLabel("已停止")
        self._status_label.setStyleSheet("color:#718096; font-weight:bold;")
        self.statusBar().addWidget(self._status_label)
        self._running_model = QLabel()
        self._running_model.setTextFormat(Qt.TextFormat.PlainText)
        self._running_model.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.statusBar().addWidget(self._running_model, 1)
        self._port_label = QLabel("")
        self._port_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.statusBar().addPermanentWidget(self._port_label)
        self._copy_api = QPushButton("复制 API 地址")
        self._copy_api.hide()
        self._copy_api.clicked.connect(self._copy_api_address)
        self.statusBar().addPermanentWidget(self._copy_api)
        self._update_label = QLabel("")
        self._update_label.setStyleSheet("color:#1a9e6e; padding:0 8px;")
        self._update_label.setVisible(False)
        # 富文本模式 + 自动打开外部链接（替代 mousePressEvent 重写）
        self._update_label.setTextFormat(Qt.TextFormat.RichText)
        self._update_label.setOpenExternalLinks(True)
        self._update_label.setCursor(Qt.CursorShape.PointingHandCursor)
        self.statusBar().addPermanentWidget(self._update_label)

    def _toggle_guide(self, title, factory):
        tabs = self._right_tabs
        if title not in self._guides:
            self._guides[title] = factory()
        page = self._guides[title]
        close = tabs.currentWidget() is page
        for guide in self._guides.values():
            index = tabs.indexOf(guide)
            if index >= 0:
                tabs.removeTab(index)
        if not close:
            tabs.insertTab(0, page, title)
            tabs.setCurrentWidget(page)

    def _sync_guide_buttons(self):
        for title, button in self._guide_buttons.items():
            button.setChecked(self._right_tabs.currentWidget() is self._guides.get(title))

    def _connect_signals(self):
        self._bridge.status_changed.connect(self._on_status_changed)
        self._bridge.log_line.connect(self._log_panel.add_line)
        self._library.switch_model.connect(self._control.on_switch_model)
        self._library.request_model_preset_save.connect(
            self._control.save_model_preset_for_path
        )
        self._control.started.connect(self._chat.update_model_info)
        # 后台更新检查完成 → 切到主线程应用
        self.update_info_received.connect(self._apply_update_info)

    def _on_status_changed(self, status_value: str):
        try:
            status = ProcessStatus(status_value)
        except ValueError:
            return
        colors = {
            ProcessStatus.RUNNING:  styles.COLORS["status_running"],
            ProcessStatus.STOPPED:  styles.COLORS["status_stopped"],
            ProcessStatus.STARTING: styles.COLORS["status_starting"],
            ProcessStatus.CRASHED:  styles.COLORS["status_error"],
        }
        color = colors.get(status, styles.COLORS["status_stopped"])
        self._status_line.setStyleSheet(styles.get_status_line_qss(color))
        labels = {
            ProcessStatus.RUNNING:  "运行中",
            ProcessStatus.STOPPED:  "已停止",
            ProcessStatus.STARTING: "启动中...",
            ProcessStatus.CRASHED:  "异常退出",
        }
        self._status_label.setText(labels.get(status, ""))
        self._status_label.setStyleSheet(f"color:{color}; font-weight:bold;")
        # 用户可能正在编辑下一次启动的参数。当前服务信息只读已启动的快照。
        running = self._supervisor.running_params if status == ProcessStatus.RUNNING else None
        model = address = ""
        if running:
            model = "多模型路由" if running.get("router_mode") else os.path.basename(running["model_path"])
            model += f"    ·    上下文 {running.get('context_size', 4096):,}    ·    并发 {running.get('parallel', 1)}"
            address = f"http://127.0.0.1:{running.get('port', 8080)}/v1"
        self._running_model.setText(model)
        self._running_model.setToolTip(model)
        self._port_label.setText(address)
        self._copy_api.setVisible(bool(address))

    def _copy_api_address(self):
        QApplication.clipboard().setText(self._port_label.text())
        self.statusBar().showMessage("已复制本机 API 地址", 1600)

    def _on_update_info(self, info: UpdateInfo):
        """更新检查回调（运行在后台线程）—— emit Signal 让 Qt 自动排到主线程"""
        try:
            self.update_info_received.emit(info)
        except RuntimeError:
            # 对象已被销毁（应用关闭），静默忽略
            pass

    def _apply_update_info(self, info: UpdateInfo):
        """主线程：把更新信息写到状态栏(富文本链接 + setOpenExternalLinks)"""
        if not info.has_update or not self._update_label:
            return
        # HTML 转义 URL 防止注入（release_url 来自 GitHub API,理论上安全但习惯性转义）
        from html import escape
        url = escape(info.release_url, quote=True)
        self._update_label.setText(
            f'🆕 新版本 v{info.latest} → <a href="{url}">查看</a>'
        )
        self._update_label.setVisible(True)

    def _restore_geometry(self):
        geo = self._config.get("app.window_geometry") or ""
        if geo:
            self.restoreGeometry(QByteArray.fromBase64(geo.encode()))

    def closeEvent(self, event):
        geo_b64 = bytes(self.saveGeometry().toBase64()).decode()
        self._config.set("app.window_geometry", geo_b64)
        if self._tray.isVisible():
            self.hide()
            event.ignore()
        else:
            self._supervisor.stop()
            # 等待进程释放端口（最多 5 秒），避免重启时端口冲突
            import time
            for _ in range(50):
                if self._supervisor.pid is None:
                    break
                time.sleep(0.1)
            event.accept()
