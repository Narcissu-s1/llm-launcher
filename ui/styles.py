"""
中央样式常量模块 - LLM Launcher UI 优化
所有 QSS 定义集中于此，便于统一管理和维护
"""

from pathlib import Path


_ASSET_DIR = Path(__file__).resolve().parents[1] / "assets"
_SPINBOX_UP_ARROW = (_ASSET_DIR / "spinbox-up.svg").as_posix()
_SPINBOX_DOWN_ARROW = (_ASSET_DIR / "spinbox-down.svg").as_posix()
_SPINBOX_UP_ARROW_HOVER = (_ASSET_DIR / "spinbox-up-hover.svg").as_posix()
_SPINBOX_DOWN_ARROW_HOVER = (_ASSET_DIR / "spinbox-down-hover.svg").as_posix()

# ============================================================================
# 配色方案
# ============================================================================
COLORS = {
    # 主色系
    "primary": "#2563eb",
    "primary_hover": "#1d4ed8",
    "primary_light": "#63b3ed",
    "primary_bg": "#eff6ff",

    # 背景
    "bg_main": "#f2f5fa",
    "bg_card": "#ffffff",
    "bg_hover": "#edf2f7",

    # 边框
    "border": "#e2e8f0",
    "border_hover": "#90cdf4",

    # 文字
    "text_primary": "#1c304b",
    "text_secondary": "#53647a",
    "text_muted": "#a0aec0",

    # 状态色
    "status_running": "#098260",
    "status_starting": "#d69e2e",
    "status_stopped": "#718096",
    "status_error": "#e53e3e",
}

# ============================================================================
# QSS 样式字符串
# ============================================================================
LIGHT_THEME = f"""
/* === 全局基础 === */
QWidget {{
    font-family: "Segoe UI", "Microsoft YaHei", system-ui, sans-serif;
    font-size: 13px;
    color: {COLORS["text_primary"]};
}}

/* === 主窗口背景 === */
QMainWindow {{
    background: {COLORS["bg_main"]};
}}
QStatusBar {{
    background: white;
    border-top: 1px solid {COLORS["border"]};
    padding: 3px 10px;
}}
QStatusBar::item {{
    border: none;
}}
QStatusBar QPushButton {{
    color: {COLORS["primary"]};
    padding: 2px 8px;
}}

/* === 按钮层级 === */
/* Primary: 启动/确认等主要操作 */
QPushButton#btnPrimary {{
    background: {COLORS["primary"]};
    color: white;
    border: none;
    border-radius: 6px;
    padding: 8px 20px;
    font-weight: 600;
    font-size: 14px;
}}
QPushButton#btnPrimary:hover {{
    background: {COLORS["primary_hover"]};
}}
QPushButton#btnPrimary:pressed {{
    background: {COLORS["primary_hover"]};
    border-radius: 6px;
}}
QPushButton#btnPrimary:disabled {{
    background: {COLORS["text_muted"]};
}}

/* Stop: 停止操作 */
QPushButton#btnStop {{
    background: {COLORS["status_error"]};
    color: white;
    border: none;
    border-radius: 6px;
    padding: 8px 20px;
    font-weight: 600;
    font-size: 14px;
}}
QPushButton#btnStop:hover {{
    background: #c53030;
}}
QPushButton#btnStop:pressed {{
    background: #c53030;
}}

/* Default: 一般按钮 */
QPushButton {{
    background: {COLORS["bg_card"]};
    color: {COLORS["text_primary"]};
    border: 1px solid {COLORS["border"]};
    border-radius: 6px;
    padding: 6px 8px;
    min-width: 40px;
}}
QPushButton:hover {{
    background: {COLORS["primary_bg"]};
    border-color: {COLORS["border_hover"]};
}}
QPushButton:pressed {{
    background: {COLORS["bg_hover"]};
}}
QPushButton:checked {{
    background: {COLORS["primary_bg"]};
    color: {COLORS["primary_hover"]};
    border-color: {COLORS["border_hover"]};
}}
QPushButton:disabled {{
    color: {COLORS["text_muted"]};
}}

/* === GroupBox === */
QGroupBox {{
    font-size: 12px;
    font-weight: 600;
    color: {COLORS["text_primary"]};
    border: 1px solid {COLORS["border"]};
    border-radius: 8px;
    padding: 6px 4px 4px;
    margin-top: 8px;
    background: {COLORS["bg_card"]};
}}
QGroupBox::title {{
    subcontrol-origin: margin;
    left: 8px;
    padding: 0 4px;
}}

QGroupBox:checked {{
    border-color: {COLORS["border_hover"]};
}}
QGroupBox::title:checked {{
    color: {COLORS["primary_hover"]};
}}
QLabel#searchHint {{
    color: {COLORS["text_secondary"]};
    font-size: 12px;
    padding: 2px 0;
}}

/* === 输入控件 === */
QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox {{
    background: {COLORS["bg_card"]};
    border: 1px solid {COLORS["border"]};
    border-radius: 6px;
    padding: 6px 10px;
    color: {COLORS["text_primary"]};
}}
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus {{
    border-color: {COLORS["primary"]};
    background: {COLORS["bg_main"]};
}}
QLineEdit:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled, QComboBox:disabled {{
    background: {COLORS["bg_main"]};
    border-color: {COLORS["border"]};
    color: {COLORS["text_muted"]};
}}
QComboBox {{
    padding-right: 22px;
}}
QComboBox::drop-down {{
    border: none;
    width: 24px;
}}
QComboBox::down-arrow {{
    image: url({_SPINBOX_DOWN_ARROW});
    width: 10px;
    height: 10px;
}}
QWidget#parameterContent QLineEdit, QWidget#parameterContent QComboBox,
QWidget#parameterContent QSpinBox, QWidget#parameterContent QDoubleSpinBox {{
    padding-top: 4px;
    padding-bottom: 4px;
}}
QWidget#parameterContent QPushButton {{
    min-width: 0;
    padding: 4px 8px;
}}
QSpinBox, QDoubleSpinBox {{
    padding-right: 26px;
}}
QSpinBox::up-button, QDoubleSpinBox::up-button {{
    subcontrol-origin: border;
    subcontrol-position: top right;
    width: 22px;
    border-left: 1px solid {COLORS["border"]};
    border-bottom: 1px solid {COLORS["border"]};
    border-top-right-radius: 6px;
    background: {COLORS["bg_card"]};
}}
QSpinBox::down-button, QDoubleSpinBox::down-button {{
    subcontrol-origin: border;
    subcontrol-position: bottom right;
    width: 22px;
    border-left: 1px solid {COLORS["border"]};
    border-bottom-right-radius: 6px;
    background: {COLORS["bg_card"]};
}}
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {{
    width: 10px;
    height: 10px;
    image: url({_SPINBOX_UP_ARROW});
}}
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {{
    width: 10px;
    height: 10px;
    image: url({_SPINBOX_DOWN_ARROW});
}}
QSpinBox::up-button:hover, QSpinBox::down-button:hover,
QDoubleSpinBox::up-button:hover, QDoubleSpinBox::down-button:hover {{
    background: {COLORS["primary_bg"]};
}}
QSpinBox::up-button:hover::up-arrow, QDoubleSpinBox::up-button:hover::up-arrow {{
    image: url({_SPINBOX_UP_ARROW_HOVER});
}}
QSpinBox::down-button:hover::down-arrow, QDoubleSpinBox::down-button:hover::down-arrow {{
    image: url({_SPINBOX_DOWN_ARROW_HOVER});
}}

/* === 复选框禁用状态 === */
QCheckBox:disabled {{
    color: {COLORS["text_muted"]};
}}

/* === TabWidget === */
QTabWidget::pane {{
    border: 1px solid {COLORS["border"]};
    border-radius: 0 0 8px 8px;
    background: {COLORS["bg_card"]};
    top: -1px;
}}
QTabBar::tab {{
    background: {COLORS["bg_main"]};
    color: {COLORS["text_secondary"]};
    padding: 12px 16px;
    border: none;
    border-bottom: 3px solid transparent;
    margin-right: 2px;
}}
QTabBar::tab:selected {{
    background: {COLORS["bg_main"]};
    color: {COLORS["primary"]};
    font-weight: 600;
    border-bottom-color: {COLORS["primary"]};
}}
QTabBar::tab:hover:!selected {{
    background: {COLORS["primary_bg"]};
}}

/* === 滚动条 === */
QScrollBar:vertical {{
    background: {COLORS["bg_main"]};
    width: 8px;
    border-radius: 4px;
}}
QScrollBar::handle:vertical {{
    background: {COLORS["text_muted"]};
    border-radius: 4px;
    min-height: 30px;
}}
QScrollBar::handle:hover {{
    background: {COLORS["text_secondary"]};
}}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
    height: 0px;
}}

/* === 状态卡片 === */
QFrame#statusLine {{
    background: {COLORS["text_muted"]};
}}

/* === 分隔线 === */
QFrame[frameShape="4"] {{
    color: {COLORS["border"]};
}}

/* === 面板间距 === */
QWidget#leftPanel, QWidget#parameterContent {{
    background: {COLORS["bg_main"]};
}}

/* === TextEdit / LogPanel === */
QTextEdit {{
    background: {COLORS["bg_card"]};
    border: 1px solid {COLORS["border"]};
    border-radius: 6px;
    padding: 8px;
    font-family: "DM Mono", "Consolas", monospace;
    font-size: 12px;
}}

/* === 进度条 === */
QProgressBar {{
    background: {COLORS["bg_main"]};
    border: none;
    border-radius: 4px;
    height: 8px;
    text-align: center;
}}
QProgressBar::chunk {{
    background: {COLORS["primary"]};
    border-radius: 4px;
}}
"""

# ============================================================================
# 监控卡片样式（单独提取，用于动态应用）
# ============================================================================
STAT_CARD_QSS = f"""
QFrame#statCard {{
    background: {COLORS["bg_card"]};
    border: 1px solid {COLORS["border"]};
    border-radius: 10px;
    padding: 10px 8px 10px 8px;
}}
"""

# ============================================================================
# 状态线样式模板
# ============================================================================
def get_status_line_qss(color: str) -> str:
    """生成状态线颜色样式"""
    return f"""
    QFrame#statusLine {{
        background: {color};
    }}
    """


# ============================================================================
# 按钮样式ID
# ============================================================================
BTN_PRIMARY_ID = "btnPrimary"
BTN_STOP_ID = "btnStop"
