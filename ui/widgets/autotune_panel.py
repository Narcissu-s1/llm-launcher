"""自动调优的设置、进度与结果视图。"""

import time

from PySide6.QtCore import Qt, QSignalBlocker, QTimer, Signal
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFrame, QGridLayout, QHBoxLayout, QLabel,
    QPlainTextEdit, QProgressBar, QPushButton, QScrollArea, QSizePolicy, QSpinBox,
    QVBoxLayout, QWidget,
)

from core.autotune.search import BUDGETS, DEFAULT_PARAMETERS, LABELS, PRIMARY, display_value
from ui.styles import COLORS


_SCENARIOS = {
    "generate": ("持续生成速度", "比较稳定生成时每秒输出的 token 数。"),
    "chat": ("首段正文等待", "比较日常对话中看到第一段正文所需的时间。"),
    "long": ("整次请求耗时", "比较处理长输入并完成回答的总时间。"),
    "parallel": ("并发总吞吐", "比较同时处理多路请求时每秒输出的 token 总数。"),
}
_BUDGET_NAMES = {"quick": "快速", "standard": "标准", "deep": "深入"}
_RESULTS = {
    "improved": "建议应用",
    "keep": "建议保留当前配置",
    "viable": "找到可运行配置",
    "tradeoff": "更快但有代价",
    "none": "没有配置达到要求",
    "cancelled": "已取消",
    "unverified": "未验证",
    "error": "调优未完成",
}
_METRICS = {
    "first_ms": ("首段正文等待", "ms", 0),
    "reasoning_first_ms": ("首段推理等待", "ms", 0),
    "elapsed_ms": ("完成时间", "ms", 0),
    "tps": ("生成速度", "token/s", 1),
    "total_tps": ("并发总吞吐", "token/s", 1),
    "slowest_tps": ("最慢一路生成速度", "token/s", 1),
    "free_mib": ("采样最低空闲显存", "MiB", 0),
    "acceptance": ("草稿接受率", "%", 1),
    "draft_n": ("草稿提议", "token", 1),
    "draft_n_accepted": ("采纳草稿", "token", 1),
    "cold_first_ms": ("冷请求首个片段", "ms", 1),
    "revisit_first_ms": ("重访首个片段", "ms", 1),
    "ram_restores": ("内存缓存恢复", "次", 1),
}


def _label(text="", style="", selectable=False):
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    if style:
        label.setObjectName(style)
    if selectable:
        label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    return label


def _card():
    frame = QFrame()
    frame.setObjectName("tuneCard")
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(14, 11, 14, 11)
    layout.setSpacing(7)
    return frame, layout


def _disclosure(title, layout, content, description=None):
    button = QPushButton()
    button.setCheckable(True)
    button.setAccessibleName(title)

    def toggle(opened):
        button.setText(f"{'收起' if opened else '展开'}{title}")
        content.setVisible(opened)

    button.toggled.connect(toggle)
    toggle(False)
    layout.addWidget(button, alignment=Qt.AlignmentFlag.AlignLeft)
    if description is not None:
        layout.addWidget(description)
    layout.addWidget(content)
    return button


def _duration(seconds):
    minutes, seconds = divmod(max(0, round(seconds)), 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours} 小时 {minutes} 分钟"
    if minutes:
        return f"{minutes} 分 {seconds} 秒"
    return f"{seconds} 秒"


def _param_value(value):
    if value is None or value == "":
        return "引擎默认"
    if isinstance(value, bool):
        return "开启" if value else "关闭"
    return str(value)


def _metric_value(key, value):
    if value is None:
        return "未知"
    if key == "acceptance":
        return f"{value:.1%}"
    _, unit, digits = _METRICS[key]
    return f"{value:,.{digits}f} {unit}"


class AutoTunePanel(QWidget):
    start_requested = Signal(dict)
    cancel_requested = Signal()
    finish_requested = Signal()
    apply_requested = Signal()
    save_requested = Signal()
    undo_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("autoTunePanel")
        self.setStyleSheet(f"""
            QWidget#tuneSurface {{ background: {COLORS['bg_main']}; }}
            QFrame#tuneCard, QFrame#tuneFooter {{
                background: {COLORS['bg_card']};
                border: 1px solid {COLORS['border']};
                border-radius: 8px;
            }}
            QLabel#tuneTitle {{ font-size: 18px; font-weight: 600; }}
            QLabel#tuneHeading {{ font-weight: 600; }}
            QLabel#tuneHint {{ color: {COLORS['text_secondary']}; }}
            QLabel#tuneAccent {{ color: {COLORS['primary_hover']}; font-weight: 600; }}
            QLabel#tuneTradeoff {{ color: #8a5216; font-weight: 600; }}
            QPlainTextEdit {{
                border: 1px solid {COLORS['border']}; border-radius: 6px;
                background: {COLORS['bg_card']}; padding: 5px;
            }}
        """)
        self._model_available = False
        self._lane_capacity = 0
        self._base_lanes = 0
        self._device_total = 0
        self._clock = QTimer(self, interval=1000)
        self._clock.timeout.connect(self._refresh_clock)
        self._undo_available = False
        self._can_apply = False
        self._running = False
        self._state = "setup"
        self._pending_action = ""

        root = QVBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        root.setSpacing(8)
        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        surface = QWidget()
        surface.setObjectName("tuneSurface")
        surface.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self._scroll.setWidget(surface)
        root.addWidget(self._scroll, 1)
        body = QVBoxLayout(surface)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(8)

        environment, layout = _card()
        layout.addWidget(_label("当前环境", "tuneAccent"))
        self._model = _label("尚未选择模型", "tuneTitle", selectable=True)
        self._environment = _label("在启动面板选择模型和引擎后即可调优。", "tuneHint", selectable=True)
        layout.addWidget(self._model)
        layout.addWidget(self._environment)
        body.addWidget(environment)

        self._setup = self._setup_view()
        self._progress = self._progress_view()
        self._result = self._result_view()
        for page in (self._setup, self._progress, self._result):
            body.addWidget(page)
        body.addStretch(1)
        root.addWidget(self._footer())
        self._sync_parameters()
        self._sync_view()

    def _setup_view(self):
        setup = QWidget()
        layout = QVBoxLayout(setup)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        task, task_layout = _card()
        task_grid = QGridLayout()
        task_grid.setHorizontalSpacing(14)
        task_grid.setVerticalSpacing(5)
        self._scenario = QComboBox()
        for key, (name, _) in _SCENARIOS.items():
            self._scenario.addItem(name, key)
        self._workload = QComboBox()
        for key, name in (("auto", "按目标选用"), ("chat", "对话"), ("long", "长文"), ("code", "代码")):
            self._workload.addItem(name, key)
        for column, (title, combo) in enumerate((("优化目标", self._scenario), ("代表负载", self._workload))):
            label = _label(title, "tuneHeading")
            label.setBuddy(combo)
            task_grid.addWidget(label, 0, column)
            task_grid.addWidget(combo, 1, column)
            task_grid.setColumnStretch(column, 1)
        task_layout.addLayout(task_grid)
        self._scenario_hint = _label(style="tuneHint")
        task_layout.addWidget(self._scenario_hint)
        layout.addWidget(task)

        layout.addWidget(self._parameter_card())
        layout.addWidget(self._limits_card())
        layout.addWidget(self._advanced_card())
        self._settings_hint = _label(style="tuneTradeoff")
        layout.addWidget(self._settings_hint)
        self._scenario.currentIndexChanged.connect(self._update_scenario_hint)
        return setup

    def _parameter_card(self):
        card, layout = _card()
        grid = QGridLayout()
        grid.setHorizontalSpacing(14)
        self._mode = QComboBox()
        self._mode.addItem("依次调优", "sequential")
        self._mode.addItem("只调一项", "single")
        self._parameter = QComboBox()
        self._parameter.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._parameter.setMinimumContentsLength(12)
        for key, name in LABELS.items():
            self._parameter.addItem(name, key)
        self._parameter.setCurrentIndex(self._parameter.findData(DEFAULT_PARAMETERS[0]))
        for column, (name, widget) in enumerate((("调优方式", self._mode), ("要调的参数", self._parameter))):
            label = _label(name, "tuneHeading")
            label.setBuddy(widget)
            grid.addWidget(label, 0, column)
            grid.addWidget(widget, 1, column)
            grid.setColumnStretch(column, 1)
            if widget is self._parameter:
                self._parameter_label = label
        layout.addLayout(grid)
        self._selection_hint = _label(style="tuneHint")
        layout.addWidget(self._selection_hint)

        fields = QWidget()
        fields_layout = QVBoxLayout(fields)
        fields_layout.setContentsMargins(0, 4, 0, 0)
        controls = QHBoxLayout()
        self._select_all = QPushButton("全选")
        self._select_none = QPushButton("清空")
        self._select_all.clicked.connect(lambda: self._select_parameters(True))
        self._select_none.clicked.connect(lambda: self._select_parameters(False))
        controls.addWidget(self._select_all)
        controls.addWidget(self._select_none)
        controls.addStretch()
        fields_layout.addLayout(controls)
        fields_layout.addWidget(_label("锁定后保留当前值，已选参数仍会列出跳过原因。", "tuneHint"))
        parameter_grid = QGridLayout()
        parameter_grid.addWidget(_label("参数", "tuneHeading"), 0, 0)
        parameter_grid.addWidget(_label("锁定", "tuneHeading"), 0, 1)
        parameter_grid.setColumnStretch(0, 1)
        self._parameters = {}
        self._locks = {}
        for row, (key, name) in enumerate(LABELS.items(), 1):
            checkbox = QCheckBox(name)
            checkbox.setChecked(key in DEFAULT_PARAMETERS)
            checkbox.toggled.connect(self._sync_parameters)
            lock = QCheckBox()
            lock.setAccessibleName(f"锁定{name}")
            lock.toggled.connect(self._sync_parameters)
            self._parameters[key] = checkbox
            self._locks[key] = lock
            parameter_grid.addWidget(checkbox, row, 0)
            parameter_grid.addWidget(lock, row, 1)
        fields_layout.addLayout(parameter_grid)
        self._parameter_fields = fields
        self._parameter_button = _disclosure("参数选择与锁定", layout, fields)
        self._mode.currentIndexChanged.connect(self._sync_parameters)
        self._parameter.currentIndexChanged.connect(self._sync_parameters)
        return card

    def _limits_card(self):
        limits, limits_layout = _card()
        limits_layout.addWidget(_label("必须满足", "tuneHeading"))
        limits_grid = QGridLayout()
        limits_grid.setHorizontalSpacing(12)
        limits_grid.setVerticalSpacing(5)
        self._capacity = QSpinBox()
        self._lanes = QSpinBox()
        self._reserve = QSpinBox()
        self._used = QSpinBox()
        self._configure_spin(limits_grid, 0, 0, "每路最低容量（token）", self._capacity, "沿用")
        self._configure_spin(limits_grid, 0, 1, "至少同时处理（路）", self._lanes, "沿用")
        self._configure_spin(limits_grid, 2, 0, "最低空闲显存（MiB）", self._reserve, "不限")
        self._configure_spin(limits_grid, 2, 1, "最多整卡占用（MiB）", self._used)
        self._reserve.valueChanged.connect(self._update_used)
        self._used.valueChanged.connect(lambda value: self._reserve.setValue(self._device_total - value))
        self._update_used()
        limits_layout.addLayout(limits_grid)
        preset = QPushButton("保留 512 MiB")
        preset.clicked.connect(lambda: self._reserve.setValue(512))
        limits_layout.addWidget(preset, alignment=Qt.AlignmentFlag.AlignLeft)
        self._memory_hint = _label("确认单卡总显存后可换算占用。整卡占用含桌面和其他进程。", "tuneHint")
        limits_layout.addWidget(self._memory_hint)
        limits_layout.addWidget(_label("输入和输出共同占用每路上下文容量。", "tuneHint"))
        self._capacity_hint = _label(style="tuneTradeoff")
        limits_layout.addWidget(self._capacity_hint)
        self._capacity.valueChanged.connect(self._sync_start)
        self._lanes.valueChanged.connect(self._sync_start)
        return limits

    def _advanced_card(self):
        advanced, advanced_layout = _card()
        fields = QWidget()
        fields_layout = QVBoxLayout(fields)
        fields_layout.setContentsMargins(0, 4, 0, 0)
        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(5)
        self._budget = QComboBox()
        for key, (limit, _) in BUDGETS.items():
            self._budget.addItem(f"{_BUDGET_NAMES[key]} · 每项试 {limit} 个新值", key)
        self._budget.setCurrentIndex(self._budget.findData("standard"))
        self._budget.currentIndexChanged.connect(self._update_budget_hint)
        self._kv_precision = QComboBox()
        for key, name in (("keep", "保持现值"), ("q8", "允许试 Q8"), ("low", "允许进一步压缩")):
            self._kv_precision.addItem(name, key)
        for column, (name, widget) in enumerate((("测试深度", self._budget), ("KV 精度许可", self._kv_precision))):
            label = _label(name)
            label.setBuddy(widget)
            grid.addWidget(label, 0, column)
            grid.addWidget(widget, 1, column)
        self._latency = QSpinBox()
        self._time_limit = QSpinBox()
        self._input_tokens = QSpinBox()
        self._output_tokens = QSpinBox()
        self._configure_spin(grid, 2, 0, "每路完成时间上限（ms）", self._latency, "不限")
        self._configure_spin(grid, 2, 1, "调优时间上限（秒）", self._time_limit, "不限")
        self._configure_spin(grid, 4, 0, "每路输入（token）", self._input_tokens, "按负载")
        self._configure_spin(grid, 4, 1, "每路输出（token）", self._output_tokens, "按负载")
        self._input_tokens.valueChanged.connect(self._sync_start)
        self._output_tokens.valueChanged.connect(self._sync_start)
        self._input_tokens.setToolTip("定长测试的输入长度。留空时按代表负载选用。")
        self._output_tokens.setToolTip("定长测试的输出长度。留空时按代表负载选用。")
        fields_layout.addLayout(grid)
        self._budget_hint = _label(style="tuneHint")
        fields_layout.addWidget(self._budget_hint)
        fields_layout.addWidget(_label("每路完成时间计到最后一个 token。", "tuneHint"))
        text_label = _label("代表性文本（可选）", "tuneHeading")
        self._text = QPlainTextEdit()
        self._text.setPlaceholderText("留空使用内置样本。自填文本仅用于本机复测。")
        self._text.setFixedHeight(76)
        text_label.setBuddy(self._text)
        fields_layout.addWidget(text_label)
        fields_layout.addWidget(self._text)
        _disclosure("测试设置", advanced_layout, fields, _label("可调整测试深度、时间上限、精度许可及样本长度。", "tuneHint"))
        self._precision_hint = _label(style="tuneHint")
        advanced_layout.addWidget(self._precision_hint)
        self._kv_precision.currentIndexChanged.connect(self._update_precision_hint)
        self._kv_precision.currentIndexChanged.connect(self._sync_start)
        return advanced

    @staticmethod
    def _configure_spin(grid, row, column, name, spin, zero=""):
        spin.setRange(0, 2_147_483_647)
        spin.setSpecialValueText(zero)
        spin.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        spin.setMinimumWidth(100)
        label = _label(name)
        label.setBuddy(spin)
        grid.addWidget(label, row, column)
        grid.addWidget(spin, row + 1, column)
        grid.setColumnStretch(column, 1)

    def _progress_view(self):
        card, layout = _card()
        self._stage = _label(style="tuneTitle")
        self._progress_message = _label(selectable=True)
        self._bar = QProgressBar()
        self._bar.setAccessibleName("候选配置测试进度")
        self._bar.setTextVisible(False)
        self._bar.setFixedHeight(8)
        self._counts = _label(style="tuneHint")
        self._times = _label(style="tuneHint")
        self._fixed = _label(style="tuneHint", selectable=True)
        self._free = _label(style="tuneHint")
        self._best = _label(style="tuneAccent", selectable=True)
        for item in (self._stage, self._progress_message, self._bar, self._counts,
                     self._times, self._fixed, self._free, self._best):
            layout.addWidget(item)
        self._progress_details, self._progress_details_button = self._details_area("运行详情", layout)
        return card

    def _result_view(self):
        card, layout = _card()
        self._result_context = _label(style="tuneAccent")
        self._result_title = _label(style="tuneTitle")
        self._result_message = _label(selectable=True)
        self._gain = _label(style="tuneAccent")
        self._tradeoff = _label("请查看次要指标和显存变化，确认取舍后再应用。", "tuneTradeoff")
        self._quality = _label(style="tuneTradeoff", selectable=True)
        for item in (self._result_context, self._result_title, self._result_message,
                     self._gain, self._tradeoff, self._quality):
            layout.addWidget(item)
        self._metrics_grid = QGridLayout()
        self._changes_grid = QGridLayout()
        self._items_grid = QGridLayout()
        for grid in (self._metrics_grid, self._changes_grid, self._items_grid):
            grid.setContentsMargins(0, 5, 0, 5)
            grid.setHorizontalSpacing(12)
            grid.setColumnStretch(0, 2)
            grid.setColumnStretch(1, 1)
            grid.setColumnStretch(2, 1)
            layout.addLayout(grid)
        self._items_grid.setColumnStretch(0, 1)
        self._items_grid.setColumnStretch(2, 2)
        self._result_details, self._result_details_button = self._details_area("复测记录", layout)
        self._rerun = QPushButton("按当前面板重新调优")
        self._rerun.clicked.connect(self._request_start)
        layout.addWidget(self._rerun, alignment=Qt.AlignmentFlag.AlignLeft)
        return card

    @staticmethod
    def _details_area(title, layout):
        text = QPlainTextEdit()
        text.setReadOnly(True)
        text.setFixedHeight(112)
        text.setAccessibleName(title)
        return text, _disclosure(title, layout, text)

    def _footer(self):
        footer = QFrame()
        footer.setObjectName("tuneFooter")
        actions = QHBoxLayout(footer)
        actions.setContentsMargins(10, 8, 10, 8)
        actions.setSpacing(6)
        self._back = QPushButton("返回设置")
        self._back.clicked.connect(self._show_setup)
        self._undo = QPushButton("撤销上次应用")
        self._undo.clicked.connect(self.undo_requested.emit)
        actions.addWidget(self._back)
        actions.addWidget(self._undo)
        actions.addStretch(1)
        self._start = QPushButton("开始调优")
        self._start.setObjectName("btnPrimary")
        self._start.clicked.connect(self._request_start)
        self._finish = QPushButton("提前结束并复测")
        self._finish.clicked.connect(self._request_finish)
        self._cancel = QPushButton("取消")
        self._cancel.clicked.connect(self._request_cancel)
        self._save = QPushButton("另存为预设")
        self._save.clicked.connect(self.save_requested.emit)
        self._apply = QPushButton("应用到启动面板")
        self._apply.setObjectName("btnPrimary")
        self._apply.clicked.connect(self.apply_requested.emit)
        for button in (self._start, self._finish, self._cancel, self._save, self._apply):
            actions.addWidget(button)
        return footer

    def _update_scenario_hint(self):
        scenario = self._scenario.currentData()
        self._workload.setEnabled(scenario in ("generate", "parallel"))
        self._scenario_hint.setText(_SCENARIOS[scenario][1])
        active = set(self._selected_parameters()).difference(self._selected_locks())
        fixed_tokens = scenario != "chat" or bool(active & {"cache_prompt", "cache_ram"})
        self._input_tokens.setEnabled(fixed_tokens)
        self._output_tokens.setEnabled(fixed_tokens)
        self._sync_start()

    def set_capacity(self, capacity):
        self._lane_capacity = capacity
        self._capacity.setSpecialValueText(f"沿用（{capacity}）" if capacity else "沿用")
        self._sync_start()

    def set_limits(self, lanes, total_mib):
        self._base_lanes = lanes or 0
        self._lanes.setSpecialValueText(f"沿用（{lanes}）" if lanes else "沿用")
        self._device_total = max(0, total_mib or 0)
        self._update_used()
        if self._device_total:
            hint = f"检测到整卡总量 {self._device_total:,} MiB。整卡占用含桌面和其他进程。"
        else:
            hint = "确认单卡总显存后可换算占用。整卡占用含桌面和其他进程。"
        self._memory_hint.setText(hint)
        self._sync_start()

    def _update_used(self):
        self._used.setEnabled(bool(self._device_total))
        with QSignalBlocker(self._used):
            self._used.setMaximum(self._device_total)
            self._used.setSpecialValueText("" if self._device_total else "待检测")
            self._used.setValue(self._device_total - self._reserve.value())

    def _selected_parameters(self):
        if self._mode.currentData() == "single":
            return [self._parameter.currentData()]
        return [key for key, checkbox in self._parameters.items() if checkbox.isChecked()]

    def _selected_locks(self):
        return [key for key, checkbox in self._locks.items() if checkbox.isChecked()]

    def _select_parameters(self, selected):
        for checkbox in self._parameters.values():
            with QSignalBlocker(checkbox):
                checkbox.setChecked(selected)
        self._sync_parameters()

    def _sync_parameters(self):
        single = self._mode.currentData() == "single"
        self._parameter_label.setVisible(single)
        self._parameter.setVisible(single)
        self._select_all.setEnabled(not single)
        self._select_none.setEnabled(not single)
        for checkbox in self._parameters.values():
            checkbox.setEnabled(not single)
        self._parameter_fields.setVisible(self._parameter_button.isChecked())
        selected = self._selected_parameters()
        locks = self._selected_locks()
        locked = sum(key in locks for key in selected)
        hint = f"已选 {len(selected)} 项" if not single else f"只比较{LABELS[selected[0]]}的不同取值"
        if locked:
            hint += f" · {locked} 项已锁定"
        self._selection_hint.setText(hint)
        self._update_budget_hint()
        self._update_precision_hint()
        self._update_scenario_hint()

    def _update_budget_hint(self):
        _, extra = BUDGETS[self._budget.currentData()]
        if self._mode.currentData() == "sequential" and extra:
            hint = f"另有 {extra} 次共享尝试用于有必要的回访。独立复测另计。"
        else:
            hint = "独立复测另计。"
        self._budget_hint.setText(hint)

    def _update_precision_hint(self):
        cache = {"cache_type_k", "cache_type_v"}.intersection(self._selected_parameters())
        cache.difference_update(self._selected_locks())
        hint = {
            "keep": "保持现值时跳过 Q8 和更低精度的新档位。",
            "q8": "允许试 Q8。改动缓存精度后，结果会提示质量尚未验证。",
            "low": "允许试 Q8 及更低精度。改动缓存精度后，结果会提示质量尚未验证。",
        }[self._kv_precision.currentData()]
        self._precision_hint.setText(hint)
        self._precision_hint.setVisible(bool(cache))

    def _sync_start(self):
        capacity = self._capacity.value()
        cap_hint = "每路最低容量至少为 8 token，设为 0 可沿用。" if 0 < capacity < 8 else ""
        self._capacity_hint.setText(cap_hint)
        self._capacity_hint.setVisible(bool(cap_hint))
        effective_capacity = capacity or self._lane_capacity
        lanes = self._lanes.value() or self._base_lanes
        input_tokens, output_tokens = self._token_limits()
        active = set(self._selected_parameters()).difference(self._selected_locks())
        reason = ""
        if not active:
            reason = "请至少选择一个未锁定的调优参数。"
        elif active <= {"cache_type_k", "cache_type_v"} and self._kv_precision.currentData() == "keep":
            reason = "要单独比较 K/V 精度，请展开测试设置，在 KV 精度许可中允许试 Q8 或进一步压缩。"
        elif self._scenario.currentData() == "parallel" and lanes == 1:
            reason = "并发总吞吐需要至少同时测试两路请求。"
        elif input_tokens == 1:
            reason = "每路自定输入至少为 2 token。"
        elif (effective_capacity and (input_tokens or output_tokens)
              and max(2, input_tokens) + max(1, output_tokens) + 2 > effective_capacity):
            reason = "每路输入和输出加上预留的 2 token 已超过每路容量。"
        self._settings_hint.setText(reason)
        self._settings_hint.setVisible(bool(reason))
        enabled = self._model_available and not self._running and not (cap_hint or reason)
        self._start.setEnabled(enabled)
        self._rerun.setEnabled(enabled)

    def _token_limits(self):
        if self._input_tokens.isEnabled():
            return self._input_tokens.value(), self._output_tokens.value()
        return 0, 0

    def _request_start(self):
        if not self._start.isEnabled():
            return
        input_tokens, output_tokens = self._token_limits()
        self.start_requested.emit({
            "scenario": self._scenario.currentData(),
            "workload": self._workload.currentData() if self._workload.isEnabled() else "auto",
            "budget": self._budget.currentData(),
            "mode": self._mode.currentData(),
            "parameters": self._selected_parameters(),
            "locks": self._selected_locks(),
            "capacity": self._capacity.value(),
            "lanes": self._lanes.value(),
            "reserve_mib": self._reserve.value(),
            "latency_ms": self._latency.value(),
            "time_limit_s": self._time_limit.value(),
            "kv_precision": self._kv_precision.currentData(),
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "text": self._text.toPlainText().strip(),
        })

    def _request_finish(self):
        self._pending_action = "finish"
        self._finish.setEnabled(False)
        self._progress_message.setText("已请求结束搜索，等待独立复测。")
        self.finish_requested.emit()

    def _request_cancel(self):
        self._pending_action = "cancel"
        self._cancel.setEnabled(False)
        self._finish.setEnabled(False)
        self._stage.setText("正在取消")
        self._progress_message.setText("等待测试进程退出。")
        self.cancel_requested.emit()

    def _sync_view(self):
        setup = self._state == "setup"
        result = self._state == "result"
        self._setup.setVisible(setup)
        self._progress.setVisible(self._running)
        self._result.setVisible(result)
        self._start.setVisible(setup)
        self._sync_start()
        self._cancel.setVisible(self._running)
        self._finish.setVisible(self._running)
        self._back.setVisible(result)
        self._save.setVisible(result and self._can_apply)
        self._apply.setVisible(result and self._can_apply)
        self._save.setEnabled(result and self._can_apply)
        self._apply.setEnabled(result and self._can_apply)
        self._undo.setVisible(self._undo_available and not self._running)

    def _show_setup(self):
        self._state = "setup"
        self._sync_view()
        self._scroll.verticalScrollBar().setValue(0)

    def set_environment(self, model: str, details: str):
        self._model_available = bool(model.strip())
        self._model.setText(model if self._model_available else "尚未选择模型")
        self._environment.setText(details or (
            "量化、设备、显存及引擎版本未知。" if self._model_available
            else "在启动面板选择模型和引擎后即可调优。"
        ))
        self._sync_start()

    def set_running(self, running: bool):
        if running == self._running:
            return
        self._running = running
        if running:
            self._clock.start()
            self._state = "running"
            self._pending_action = ""
            self._cancel.setEnabled(True)
            self._progress_details_button.setChecked(False)
            self.update_progress({"stage": "检查环境"})
        elif self._state == "running":
            self._clock.stop()
            self._state = "setup"
        self._sync_view()
        self._scroll.verticalScrollBar().setValue(0)

    def update_progress(self, info: dict):
        if not self._running:
            return
        stage = info.get("stage") or "调优中"
        tried, limit = info.get("tried") or 0, info.get("limit") or 0
        step, steps = info.get("step") or 0, info.get("steps") or 0
        parameter = info.get("parameter")
        name = LABELS.get(parameter, parameter) if parameter else ""
        value = info.get("value")
        self._bar.setRange(0, steps or limit)
        self._bar.setValue(step if steps else tried)
        counts = [f"共已试 {tried} 组"]
        if name:
            counts.append(f"{name} · 第 {step}/{steps} 档" if steps else name)
        if value is not None and value != "":
            counts.append(f"当前取值 {_param_value(value)}")
        self._counts.setText("   ·   ".join(counts))
        self._updated_at = time.monotonic()
        self._elapsed = info.get("elapsed_s") or 0
        self._eta = info.get("eta_s")
        self._refresh_clock()
        verifying = "复测" in stage or "恢复" in stage
        if self._pending_action != "cancel":
            self._stage.setText(stage)
            self._progress_message.setText(
                "已请求结束搜索，等待独立复测。" if self._pending_action == "finish" and not verifying
                else info.get("message") or ""
            )
        locked = self._selected_locks()
        fixed = info.get("fixed") or {}
        fixed_values = [f"{LABELS.get(key, key)} = {display_value(key, val)}" for key, val in fixed.items()]
        fixed_values.extend(LABELS[key] for key in locked if key not in fixed)
        self._fixed.setText("已固定 · " + "、".join(fixed_values) if fixed_values else "")
        self._fixed.setVisible(bool(fixed_values))
        free = info.get("free_mib")
        self._free.setText(f"采样最低空闲显存 {_metric_value('free_mib', free)}" if free is not None else "")
        self._free.setVisible(free is not None)
        exploring = bool(name) or any(word in stage for word in ("尝试", "搜索", "探索"))
        self._finish.setEnabled(not self._pending_action and tried > 0 and exploring and not verifying)
        scenario = self._scenario.currentData()
        key = PRIMARY[scenario]
        best = info.get("best")
        if isinstance(best, dict):
            value = best.get(key)
            metric_label = "总吞吐" if scenario == "parallel" else _METRICS[key][0]
            best = None if value is None else f"{metric_label} {_metric_value(key, value)}"
        item_best = info.get("item_best")
        leaders = [f"目前最快 · {best}"] if best else []
        if item_best is not None:
            val = info.get("item_best_value")
            prefix = f"{_param_value(val)} · " if val is not None else ""
            leaders.append(f"本项最快 · {prefix}{_metric_value(key, item_best)}")
        self._best.setText("\n".join(leaders))
        self._best.setVisible(bool(leaders))
        self._set_details(self._progress_details, self._progress_details_button, info.get("details") or "")

    def _refresh_clock(self):
        delta = time.monotonic() - self._updated_at
        remaining = "剩余时间待估计" if self._eta is None else f"预计剩余 {_duration(self._eta - delta)}"
        self._times.setText(f"已用 {_duration(self._elapsed + delta)}   ·   {remaining}")

    def show_result(self, result: dict):
        self._clock.stop()
        self._running = False
        self._state = "result"
        status = result.get("status", "error")
        scenario = result.get("scenario", self._scenario.currentData())
        self._result_title.setText(_RESULTS.get(status, _RESULTS["error"]))
        self._result_context.setText(_SCENARIOS.get(scenario, _SCENARIOS["chat"])[0])
        self._result_message.setText(result.get("message") or "")
        self._tradeoff.setVisible(status == "tradeoff")
        quality_warning = result.get("quality_warning") or ""
        self._quality.setText(quality_warning)
        self._quality.setVisible(bool(quality_warning))
        self._apply.setToolTip(quality_warning)
        self._save.setToolTip(quality_warning)
        gain = result.get("gain")
        self._gain.setVisible(gain is not None and status in ("improved", "keep", "tradeoff"))
        if gain is not None:
            self._gain.setText(f"主指标收益 {gain:+.1%}")

        baseline, winner = result.get("baseline") or {}, result.get("winner") or {}
        primary = PRIMARY.get(scenario, "tps")
        ordered = [primary] + [key for key in _METRICS if key != primary]
        metrics = []
        for key in ordered:
            if scenario == "parallel" and key == "total_tps":
                continue
            if key not in baseline and key not in winner:
                continue
            name = "总吞吐" if scenario == "parallel" and key == "tps" else _METRICS[key][0]
            if key == "first_ms" and scenario != "chat":
                name = "首个生成片段"
            name += "（主指标）" if key == primary else ""
            metrics.append((name, _metric_value(key, baseline.get(key)), _metric_value(key, winner.get(key))))
        heading = "复测指标" if winner else "已测指标"
        self._set_grid(self._metrics_grid, (heading, "当前配置", "候选配置"), metrics)

        changes = result.get("changes") or {}
        self._can_apply = bool(changes) and status in ("improved", "viable", "tradeoff")
        changed_rows = [(LABELS.get(key, key), display_value(key, old), display_value(key, new))
                        for key, (old, new) in changes.items()]
        self._set_grid(self._changes_grid, ("参数改动", "当前值", "候选值"), changed_rows)
        items = [
            (LABELS.get(item["parameter"], item["parameter"]), item["status"], item.get("detail") or "")
            for item in (result.get("items") or [])
        ]
        self._set_grid(self._items_grid, ("调优参数", "状态", "说明"), items)
        details = result.get("details") or ""
        if history_path := result.get("history_path"):
            details = "\n\n".join(filter(None, (details, f"记录文件\n{history_path}")))
        self._result_details_button.setChecked(False)
        self._set_details(self._result_details, self._result_details_button, details)
        self._sync_view()
        self._scroll.verticalScrollBar().setValue(0)

    @staticmethod
    def _set_details(text, button, details):
        if text.toPlainText() != details:
            text.setPlainText(details)
        button.setVisible(bool(details))
        text.setVisible(bool(details) and button.isChecked())

    @staticmethod
    def _set_grid(grid, headings, rows):
        while grid.count():
            item = grid.takeAt(0)
            item.widget().hide()
            item.widget().deleteLater()
        if rows:
            for row, values in enumerate((headings, *rows)):
                for column, value in enumerate(values):
                    grid.addWidget(_label(value, "tuneHeading" if row == 0 else "", selectable=row > 0), row, column)

    def set_undo_available(self, available: bool):
        self._undo_available = available
        self._undo.setEnabled(available)
        self._sync_view()
