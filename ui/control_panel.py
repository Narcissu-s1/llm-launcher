# ui/control_panel.py
"""左侧控制面板：模型选择、参数配置、预设管理、启停按钮"""

import logging
import os
import sys
import winreg

from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit,
    QPushButton, QComboBox, QSpinBox, QGroupBox, QAbstractSpinBox,
    QFileDialog, QScrollArea, QSizePolicy, QCheckBox,
    QMessageBox, QInputDialog, QFrame,
)
from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtGui import QKeySequence, QShortcut

from core.config import ConfigStore
from core.process_manager import ProcessSupervisor, PortInUseError, ProcessError
from ui.confirm_dialog import ConfirmDialog
from ui.parameter_options import (
    ACT_TYPES, CONTEXT_SIZES, LOAD_MODES, PARALLEL_OPTIONS, POOLING_MODES,
    ROUTER_EXTRA_SIZES, SERVER_DEFAULTS,
)
from ui.widgets.param_groups import (
    ParameterForm, KVCacheParams, InferenceParams, SamplingParams,
    ReasoningParams, MultimodalParams, SecurityParams, SpeculativeParams,
)

logger = logging.getLogger(__name__)

# param_groups 返回的键名 → process_manager 期望的键名
_REMAP = {
    "ctk": "cache_type_k",
    "ctv": "cache_type_v",
    "kvu": "kv_unified",
    "temperature": "temp",
}
_REMAP_BACK = {v: k for k, v in _REMAP.items()}


class ControlPanel(QWidget):
    set_model_path = Signal(str)  # 接收 ModelLibraryPanel.switch_model 信号
    started = Signal(dict)        # 启动成功后发出，携带 params

    def __init__(self, config: ConfigStore, supervisor: ProcessSupervisor):
        super().__init__()
        self._config = config
        self._supervisor = supervisor
        self._build_ui()
        self._restore()
        self._alias.textChanged.connect(
            lambda value: self._config.set("server.alias", value.strip())
        )
        self._embeddings.toggled.connect(
            lambda value: self._config.set("server.embeddings", value)
        )
        self._pooling.currentTextChanged.connect(
            lambda value: self._config.set("server.pooling", value)
        )
        self._act_type.currentTextChanged.connect(
            lambda value: self._config.set("server.act_type", value)
        )

    def _build_ui(self):
        self.setObjectName("leftPanel")
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(8)

        toolbar = QHBoxLayout()
        self._search = QLineEdit()
        self._search.setPlaceholderText("搜索参数或命令行选项    Ctrl+K")
        self._search.setAccessibleName("搜索启动参数")
        self._search.setClearButtonEnabled(True)
        toolbar.addWidget(self._search, 1)
        QShortcut(QKeySequence("Ctrl+K"), self, self._focus_search)
        escape = QShortcut(QKeySequence("Esc"), self, self._search.clear)
        escape.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self._preview = QPushButton("命令预览")
        self._preview.clicked.connect(self._preview_command)
        toolbar.addWidget(self._preview)
        root.addLayout(toolbar)

        # 小窗口下模型、基础和高级参数共用滚动区，搜索与启动按钮始终可见。
        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        content = QWidget()
        content.setObjectName("parameterContent")
        sections = QVBoxLayout(content)
        sections.setContentsMargins(0, 0, 5, 4)
        sections.setSpacing(8)
        self._search_hint = QLabel()
        self._search_hint.setObjectName("searchHint")
        self._search_hint.hide()
        sections.addWidget(self._search_hint)
        paths = QGroupBox("模型与引擎")
        files = ParameterForm(paths)

        def path_row(label, hint, aliases, browse):
            edit = QLineEdit(readOnly=True, placeholderText=hint)
            edit.textChanged.connect(edit.setToolTip)
            button = QPushButton("浏览")
            button.clicked.connect(browse)
            row = QHBoxLayout()
            row.setSpacing(5)
            row.addWidget(edit, 1)
            row.addWidget(button)
            files.add_parameter(label, row, aliases)
            return edit, button

        self._model_path, self._btn_browse_model = path_row(
            "模型文件", "选择 GGUF 模型", "-m --model gguf", self._browse_model)
        self._mmproj_path, self._btn_browse_mmproj = path_row(
            "mmproj", "留空自动检测", "--mmproj 视觉投影", self._browse_mmproj)
        self._server_path, self._btn_browse_server = path_row(
            "llama.cpp 目录", "留空自动搜索 PATH", "llama-server", self._browse_server)

        # 路由模式
        self._router_mode = QCheckBox("路由模式（多模型，--models-dir）")
        self._router_mode.setToolTip(
            "启用后以路由模式启动服务器，自动扫描目录中的 GGUF 模型\n"
            "通过 /v1/models 列出模型，请求中指定 model 字段路由到对应模型"
        )
        self._router_mode.stateChanged.connect(self._toggle_router_mode)
        files.add_parameter("", self._router_mode, "--models-dir 模型目录")
        self._models_dir, self._btn_browse_models_dir = path_row(
            "模型目录", "选择多模型目录", "--models-dir 路由模式", self._browse_models_dir)
        sections.addWidget(paths)

        # 基础参数
        basic = QGroupBox("基础参数")
        form = ParameterForm(basic)
        self._port = QSpinBox()
        self._port.setRange(1024, 65535)
        self._ctx = QComboBox()
        self._ctx.addItems(CONTEXT_SIZES)
        self._ngl = QSpinBox()
        self._ngl.setRange(-1, 9999)
        self._ngl.setSpecialValueText("auto")
        self._ngl.setValue(-1)
        self._load_mode = QComboBox()
        self._load_mode.addItems(list(LOAD_MODES))
        self._load_mode.setToolTip(
            "模型文件加载方式。auto 由 llama-server 自动选择；"
            "mlock 和 mmap+mlock 会占用更多物理内存。"
        )
        self._np = QComboBox()
        self._np.addItems(PARALLEL_OPTIONS)
        self._host = QComboBox()
        self._host.addItem("127.0.0.1（仅本机）", "127.0.0.1")
        self._host.addItem("0.0.0.0（局域网）", "0.0.0.0")
        self._alias = QLineEdit()
        self._alias.setPlaceholderText("留空使用模型默认名称")
        self._alias.setToolTip("--alias：设置 API 使用的模型别名，例如 embeddinggemma2")
        self._embeddings = QCheckBox("嵌入服务模式")
        self._embeddings.setToolTip("--embeddings：仅用于专用嵌入模型；通过 /v1/embeddings 等接口获取向量")
        self._pooling = QComboBox()
        self._pooling.addItems(POOLING_MODES)
        self._pooling.setToolTip(
            "--pooling：auto 由模型决定；mean 对 token 向量取平均；"
            "none 返回逐 token 向量，不能用于 /v1/embeddings"
        )
        form.add_parameter("端口", self._port, "--port")
        form.add_parameter("上下文长度", self._ctx, "-c --ctx-size context")
        form.add_parameter("GPU 层数", self._ngl, "-ngl --n-gpu-layers --gpu-layers")
        form.add_parameter("加载模式 (-lm)", self._load_mode, "-lm --load-mode")
        form.add_parameter("并发数", self._np, "-np --parallel")
        form.add_parameter("监听地址", self._host, "--host")
        form.add_parameter("模型别名", self._alias, "--alias")
        form.add_parameter("", self._embeddings, "--embedding --embeddings")
        form.add_parameter("池化方式", self._pooling, "--pooling")
        self._flash_attn = QComboBox()
        self._flash_attn.addItems(["auto", "on", "off"])
        form.add_parameter("Flash Attention", self._flash_attn, "-fa --flash-attn 注意力优化")
        self._act_type = QComboBox()
        self._act_type.addItems(ACT_TYPES)
        self._act_type.setToolTip(
            "auto 不传参，引擎默认使用 f32。旧引擎不支持 --act-type 时请选 auto。\n"
            "选择 bf16 时，仅模型和设备都支持的部分使用 bf16，其余使用 f32。"
        )
        form.add_parameter("激活精度", self._act_type, "--act-type 激活类型 f32 bf16")
        sections.addWidget(basic)
        self._kv_params = KVCacheParams()
        self._inf_params = InferenceParams()
        self._samp_params = SamplingParams()
        self._rea_params = ReasoningParams()
        self._mm_params = MultimodalParams()
        self._sec_params = SecurityParams()
        self._spec_params = SpeculativeParams()
        self._parameter_groups = (
            self._kv_params, self._inf_params, self._samp_params, self._rea_params,
            self._mm_params, self._sec_params, self._spec_params,
        )
        for group in self._parameter_groups:
            sections.addWidget(group)
        sections.addStretch()
        self._sections = (paths, basic, *self._parameter_groups)
        self._scroll.setWidget(content)
        root.addWidget(self._scroll, 1)
        self._search.textChanged.connect(self._filter_parameters)
        for field in content.findChildren(QComboBox) + content.findChildren(QAbstractSpinBox):
            field.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            field.installEventFilter(self)

        # 预设管理
        preset_box = QGroupBox("预设")
        pl = QHBoxLayout(preset_box)
        self._preset_combo = QComboBox()
        self._preset_combo.setPlaceholderText("选择预设")
        self._preset_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._preset_combo.currentTextChanged.connect(self._preset_combo.setToolTip)
        self._preset_combo.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._btn_preset_save = QPushButton("保存")
        self._btn_preset_load = QPushButton("载入")
        self._btn_preset_delete = QPushButton("删除")
        self._btn_preset_export = QPushButton("导出")
        self._btn_preset_import = QPushButton("导入")
        pl.addWidget(self._preset_combo)
        pl.setSpacing(2)
        for btn in [self._btn_preset_save, self._btn_preset_load,
                   self._btn_preset_delete, self._btn_preset_export,
                   self._btn_preset_import]:
            btn.setStyleSheet("QPushButton { padding: 6px 4px; min-width: 0px; }")
            pl.addWidget(btn)
        self._btn_preset_save.clicked.connect(self._save_preset)
        self._btn_preset_load.clicked.connect(self._load_preset)
        self._btn_preset_delete.clicked.connect(self._delete_preset)
        self._btn_preset_export.clicked.connect(self._export_presets)
        self._btn_preset_import.clicked.connect(self._import_presets)
        root.addWidget(preset_box)

        # 选项行
        opts_row = QHBoxLayout()
        self._autostart = QCheckBox("开机自启")
        self._autostart.setChecked(bool(self._config.get("app.autostart")))
        self._autostart.stateChanged.connect(self._toggle_autostart)
        self._auto_browser = QCheckBox("启动后打开浏览器")
        self._auto_browser.setChecked(bool(self._config.get("app.auto_open_browser")))
        self._auto_browser.stateChanged.connect(
            lambda s: self._config.set("app.auto_open_browser", bool(s))
        )
        self._tools = QCheckBox("启动WUI工具")
        self._tools.setToolTip("启用全部服务端工具（--tools all），非回环地址默认需要 API 密钥")
        self._tools.setChecked(bool(self._config.get("server.tools")))
        self._tools.stateChanged.connect(
            lambda s: self._config.set("server.tools", bool(s))
        )
        opts_row.addWidget(self._autostart)
        opts_row.addWidget(self._auto_browser)
        opts_row.addWidget(self._tools)
        opts_row.addStretch()
        root.addLayout(opts_row)

        # 启停按钮
        btn_row = QHBoxLayout()
        self._btn_start = QPushButton("启动")
        self._btn_start.setObjectName("btnPrimary")
        self._btn_stop = QPushButton("停止")
        self._btn_stop.setObjectName("btnStop")
        self._btn_start.clicked.connect(self._start)
        self._btn_stop.clicked.connect(self._stop)
        btn_row.addWidget(self._btn_start)
        btn_row.addWidget(self._btn_stop)
        root.addLayout(btn_row)

        self._refresh_presets()

    def eventFilter(self, obj, event):
        # 滚动浏览时，只有主动聚焦的输入框才响应滚轮。
        if event.type() == QEvent.Type.Wheel and not obj.hasFocus():
            event.ignore()
            return True
        return super().eventFilter(obj, event)

    def _focus_search(self):
        self._search.setFocus()
        self._search.selectAll()

    def _filter_parameters(self, text):
        query = text.strip()
        count = 0
        for group in self._sections:
            matches = group.layout().filter_rows(query)
            count += matches
            group.setVisible(bool(matches))
        tools_match = query.casefold() in ("wui", "工具", "启动wui工具", "--tools", "tools")
        self._tools.setStyleSheet("color:#1d4ed8; font-weight:600;" if tools_match else "")
        self._search_hint.setVisible(bool(query))
        if tools_match:
            self._search_hint.setText("请在面板底部勾选「启动WUI工具」")
        elif count:
            self._search_hint.setText(f"匹配 {count} 项   ·   高级参数需勾选分组后编辑")
        else:
            self._search_hint.setText("没有匹配项，按 Esc 清除搜索")
        self._scroll.verticalScrollBar().setValue(0)

    def _preview_command(self):
        from ui.widgets.command_preview import CommandPreview

        dialog = CommandPreview(self.collect_params(), self._server_path.text().strip(), self)
        dialog.exec()
        dialog.deleteLater()

    # ------------------------------------------------------------------
    # 文件浏览
    # ------------------------------------------------------------------

    def _browse_model(self):
        path, _ = QFileDialog.getOpenFileName(self, "选择模型文件", "", "GGUF Files (*.gguf)")
        if path:
            self._model_path.setText(path)
            self._config.set("model.last_path", path)
            self._update_ctx_for_model(path)

    def _browse_mmproj(self):
        path, _ = QFileDialog.getOpenFileName(self, "选择 mmproj 文件", "", "GGUF Files (*.gguf)")
        if path:
            self._mmproj_path.setText(path)
            self._config.set("model.mmproj_path", path)

    def _browse_server(self):
        path = QFileDialog.getExistingDirectory(self, "选择 llama.cpp 目录", self._server_path.text())
        if path:
            self._server_path.setText(path)
            self._config.set("app.llama_dir", path)

    def _browse_models_dir(self):
        path = QFileDialog.getExistingDirectory(self, "选择模型目录", self._models_dir.text())
        if path:
            self._models_dir.setText(path)
            self._config.set("app.models_dir", path)

    def _toggle_router_mode(self, state):
        enabled = bool(state)
        self._config.set("app.router_mode", enabled)
        # 路由模式下禁用单模型文件和 mmproj 选择
        self._model_path.setEnabled(not enabled)
        self._btn_browse_model.setEnabled(not enabled)
        self._mmproj_path.setEnabled(not enabled)
        self._btn_browse_mmproj.setEnabled(not enabled)
        # 路由模式下启用模型目录选择
        self._models_dir.setEnabled(enabled)
        self._btn_browse_models_dir.setEnabled(enabled)
        # 路由模式下扩展上下文长度选项至 256K
        current = self._ctx.currentText()
        self._ctx.blockSignals(True)
        self._ctx.clear()
        self._ctx.addItems(CONTEXT_SIZES)
        if enabled:
            self._ctx.addItems(ROUTER_EXTRA_SIZES)
        idx = self._ctx.findText(current)
        self._ctx.setCurrentIndex(idx if idx >= 0 else self._ctx.count() - 1)
        self._ctx.blockSignals(False)

    # ------------------------------------------------------------------
    # 参数收集与回填
    # ------------------------------------------------------------------

    def collect_params(self) -> dict:
        """收集所有参数，键名与 process_manager._build_command 对齐"""
        params = {
            "model_path": self._model_path.text(),
            "mmproj_path": self._mmproj_path.text(),
            "port": self._port.value(),
            "context_size": int(self._ctx.currentText()),
            "n_gpu_layers": "auto" if self._ngl.value() == -1 else self._ngl.value(),
            "load_mode": self._load_mode.currentText(),
            "parallel": int(self._np.currentText()),
            "host": self._host.currentData(),
            "alias": self._alias.text().strip(),
            "embeddings": self._embeddings.isChecked(),
            "pooling": self._pooling.currentText(),
            "act_type": self._act_type.currentText(),
            "router_mode": self._router_mode.isChecked(),
            "models_dir": self._models_dir.text(),
            "tools": self._tools.isChecked(),
        }
        if self._flash_attn.currentText() != "auto":
            params["flash_attn"] = self._flash_attn.currentText()
        for w in self._parameter_groups:
            params.update(w.collect_params())
        # 重命名 param_groups 的键以匹配 process_manager 期望
        for old, new in _REMAP.items():
            if old in params:
                params[new] = params.pop(old)
        # 过滤 None 值，防止可选参数未设置时进入命令行
        params = {k: v for k, v in params.items() if v is not None}
        return params

    def _set_flash_attention(self, value):
        if isinstance(value, bool):
            value = "on" if value else "off"
        self._flash_attn.setCurrentText(str(value))

    def _set_act_type(self, value):
        self._act_type.setCurrentText(value if value in ACT_TYPES else SERVER_DEFAULTS["act_type"])

    def apply_tuning(self, target: dict) -> dict:
        """回填调优参数并验证正式启动命令，返回撤销所需的面板状态。"""
        snapshot = {
            "context_size": self._ctx.currentText(),
            "parallel": self._np.currentText(),
            "load_mode": self._load_mode.currentText(),
            "gpu_layers": self._ngl.value(),
            "flash_attn": self._flash_attn.currentText(),
            "kv": self._kv_params.tuning_snapshot(),
            "inference": self._inf_params.tuning_snapshot(),
            "spec": self._spec_params.tuning_snapshot(),
        }
        try:
            self._ctx.setCurrentText(str(target["context_size"]))
            self._np.setCurrentText(str(target["parallel"]))
            self._load_mode.setCurrentText(target["load_mode"])
            ngl = target.get("n_gpu_layers", "auto")
            self._ngl.setValue(-1 if ngl in (None, "auto") else int(ngl))
            self._set_flash_attention(target.get("flash_attn", "auto"))
            group_params = {_REMAP_BACK.get(key, key): value for key, value in target.items()}
            self._kv_params.restore_exact(group_params)
            self._inf_params.apply_tuning(target)
            self._spec_params.restore_exact(group_params)
            restored = self.collect_params()
            restored["server_path"] = target["server_path"]
            if ProcessSupervisor._build_command(restored) != ProcessSupervisor._build_command(target):
                raise ValueError("启动面板生成的命令与复测命令不一致，已恢复原值。")
        except (TypeError, ValueError, KeyError, OverflowError) as error:
            self.undo_tuning(snapshot)
            if isinstance(error, ValueError):
                raise
            raise ValueError("启动面板无法复现调优配置，已恢复原值。") from error
        return snapshot

    def undo_tuning(self, snapshot: dict):
        """恢复应用调优之前的控件值及各组启用状态。"""
        self._ctx.setCurrentText(snapshot["context_size"])
        self._np.setCurrentText(snapshot["parallel"])
        self._load_mode.setCurrentText(snapshot["load_mode"])
        self._ngl.setValue(snapshot["gpu_layers"])
        self._set_flash_attention(snapshot["flash_attn"])
        self._kv_params.restore_tuning_snapshot(snapshot["kv"])
        self._inf_params.restore_tuning_snapshot(snapshot["inference"])
        self._spec_params.restore_tuning_snapshot(snapshot["spec"])

    @staticmethod
    def _check_tuning_limits(params):
        """按重新加载模型时的控件范围核对，防止旧预设的上下文和层数被静默截断。"""
        from core.model_library import _parse_gguf
        path = params.get("model_path")
        if not path or not os.path.isfile(path):
            return
        model = _parse_gguf(path)
        layers = params.get("n_gpu_layers", "auto")
        size = params.get("context_size", 0)
        if (model.context_length and (size > model.context_length or size < 512 or size & (size - 1))
                or model.block_count and (
                    isinstance(layers, int) and layers > model.block_count
                    or params.get("n_cpu_moe", 0) > model.block_count)):
            raise ValueError("调优预设超出该模型的上下文或层数范围，无法精确复现。")

    def save_tuning(self, target: dict):
        """验证候选能从启动面板复现，再按普通预设流程另存。"""
        self._check_tuning_limits(target)
        snapshot = self.apply_tuning(target)
        try:
            preset = self.collect_params()
        finally:
            self.undo_tuning(snapshot)
        preset.update(server_path=target["server_path"], _autotune=True)
        self._prompt_save_preset(preset)

    def _restore(self):
        """从配置恢复 UI 控件值"""
        self._model_path.setText(self._config.get("model.last_path") or "")
        self._mmproj_path.setText(self._config.get("model.mmproj_path") or "")
        self._server_path.setText(self._config.get("app.llama_dir") or "")
        self._port.setValue(self._config.get("server.port") or SERVER_DEFAULTS["port"])
        self._alias.setText(self._config.get("server.alias") or "")
        self._embeddings.setChecked(bool(self._config.get("server.embeddings")))
        self._pooling.setCurrentText(self._config.get("server.pooling") or SERVER_DEFAULTS["pooling"])
        self._set_act_type(self._config.get("server.act_type"))

        # 路由模式
        router = bool(self._config.get("app.router_mode"))
        self._router_mode.setChecked(router)
        self._models_dir.setText(self._config.get("app.models_dir") or "")
        self._models_dir.setEnabled(router)
        self._btn_browse_models_dir.setEnabled(router)
        self._model_path.setEnabled(not router)
        self._btn_browse_model.setEnabled(not router)
        self._mmproj_path.setEnabled(not router)
        self._btn_browse_mmproj.setEnabled(not router)

        # 路由模式的额外选项已由 setChecked 触发的信号加入。
        ctx = str(self._config.get("server.context_size") or SERVER_DEFAULTS["context_size"])
        idx = self._ctx.findText(ctx)
        if idx >= 0:
            self._ctx.setCurrentIndex(idx)

        ngl = self._config.get("server.n_gpu_layers")
        self._ngl.setValue(-1 if ngl in (None, "auto") else int(ngl))

        load_mode = self._config.get("server.load_mode") or SERVER_DEFAULTS["load_mode"]
        idx_load_mode = self._load_mode.findText(str(load_mode))
        self._load_mode.setCurrentIndex(idx_load_mode if idx_load_mode >= 0 else 0)

        np_val = str(self._config.get("server.parallel") or SERVER_DEFAULTS["parallel"])
        idx2 = self._np.findText(np_val)
        if idx2 >= 0:
            self._np.setCurrentIndex(idx2)

        if not router and self._model_path.text():
            self._update_ctx_for_model(self._model_path.text())

    def _start(self):
        params = self.collect_params()
        # 路由模式验证
        if params["router_mode"]:
            if not params["models_dir"]:
                QMessageBox.warning(self, "路由模式", "请先选择模型目录")
                return
            if not os.path.isdir(params["models_dir"]):
                QMessageBox.warning(self, "路由模式", f"模型目录不存在:\n{params['models_dir']}")
                return
        else:
            if not params["model_path"]:
                QMessageBox.warning(self, "未选择模型", "请先选择模型文件，或启用路由模式")
                return
        llama_dir = self._server_path.text().strip()
        try:
            from core.model_resolver import ModelResolver
            params["server_path"] = ModelResolver(llama_dir).resolve()
        except FileNotFoundError as e:
            QMessageBox.warning(self, "找不到 llama-server", str(e))
            return
        try:
            self._supervisor.start(params)
            self._config.set("server.port", params["port"])
            self.started.emit(params)
            if self._auto_browser.isChecked():
                import webbrowser
                host = params.get("host", "127.0.0.1")
                port = params.get("port", 8080)
                webbrowser.open(f"http://{host}:{port}")
        except PortInUseError as e:
            QMessageBox.warning(self, "端口冲突", str(e))
        except ProcessError as e:
            QMessageBox.critical(self, "启动失败", str(e))

    def _stop(self):
        self._supervisor.stop()

    # ------------------------------------------------------------------
    # 预设管理
    # ------------------------------------------------------------------

    def _refresh_presets(self):
        self._preset_combo.clear()
        for name in self._config.get_presets():
            self._preset_combo.addItem(name)
        if self._preset_combo.count():
            self._preset_combo.setCurrentIndex(0)

    def _save_preset(self):
        self._prompt_save_preset(self.collect_params())

    def _prompt_save_preset(self, params: dict):
        name, ok = QInputDialog.getText(self, "保存预设", "预设名称:")
        if not ok or not name.strip():
            return
        name = name.strip()
        if name in self._config.get_presets():
            dlg = ConfirmDialog(f'覆盖预设 "{name}"？', self)
            if not dlg.exec():
                return
        self._config.save_preset(name, params)
        self._refresh_presets()

    def _save_model_preset(self):
        """把当前参数按当前模型名保存为专属预设"""
        from core.model_library import model_name_from_path
        path = self._model_path.text().strip()
        if not path:
            QMessageBox.warning(self, "无法保存", "请先选择模型")
            return
        self.save_model_preset_for_path(path)

    def save_model_preset_for_path(self, path: str):
        """按指定模型路径保存专属预设（供模型库面板调用）"""
        from core.model_library import model_name_from_path
        if not path:
            QMessageBox.warning(self, "无法保存", "模型路径为空")
            return
        name = model_name_from_path(path)
        params = self.collect_params()
        # 专属预设就是按这个路径存的，自身不再带 model_path
        params.pop("model_path", None)
        existing = self._config.get_model_preset(name)
        if existing:
            dlg = ConfirmDialog(f'覆盖模型专属预设 "{name}"？', self)
            if not dlg.exec():
                return
        self._config.save_model_preset(name, params)
        QMessageBox.information(
            self, "已保存", f'已为模型 "{name}" 保存专属预设'
        )

    def _load_preset(self):
        name = self._preset_combo.currentText()
        if not name:
            return
        preset = self._config.get_presets().get(name, {})
        self._restore_from_preset(preset)

    def _restore_from_preset(self, preset: dict):
        """将预设回填到 UI 控件"""
        tuning = preset.get("_autotune", False)
        if tuning:
            try:
                self._check_tuning_limits(preset)
                from core.model_resolver import ModelResolver
                engine = preset.get("server_path", "")
                if (not os.path.isfile(engine)
                        or not os.path.samefile(engine, ModelResolver(os.path.dirname(engine)).resolve())):
                    raise ValueError("复测时使用的引擎已不可用，请选择当前引擎重新调优。")
            except (ValueError, OSError) as error:
                QMessageBox.warning(self, "无法复现配置", str(error))
                return
            self._router_mode.setChecked(preset.get("router_mode", False))
            self._models_dir.setText(preset.get("models_dir", ""))
            self._mmproj_path.setText(preset.get("mmproj_path", ""))
            self._server_path.setText(os.path.dirname(preset.get("server_path", "")))
            self._tools.setChecked(preset.get("tools", False))
            self._ngl.setRange(-1, 9999)
            self._inf_params.set_model_block_count(0)
            self._ctx.clear()
            self._ctx.addItems(CONTEXT_SIZES)
            self._update_ctx_for_model(preset.get("model_path", ""))
        # 旧预设缺少这些字段时恢复默认，避免残留上一个嵌入模型的设置。
        self._alias.setText(preset.get("alias", ""))
        self._embeddings.setChecked(preset.get("embeddings", False))
        self._pooling.setCurrentText(preset.get("pooling", SERVER_DEFAULTS["pooling"]))
        if "model_path" in preset:
            self._model_path.setText(preset["model_path"])
        if "port" in preset:
            self._port.setValue(preset["port"])
        if "context_size" in preset:
            idx = self._ctx.findText(str(preset["context_size"]))
            if idx >= 0:
                self._ctx.setCurrentIndex(idx)
        if "n_gpu_layers" in preset:
            ngl = preset["n_gpu_layers"]
            self._ngl.setValue(-1 if ngl == "auto" else int(ngl))
        if "load_mode" in preset:
            idx_load_mode = self._load_mode.findText(str(preset["load_mode"]))
            if idx_load_mode >= 0:
                self._load_mode.setCurrentIndex(idx_load_mode)
        if "parallel" in preset:
            idx2 = self._np.findText(str(preset["parallel"]))
            if idx2 >= 0:
                self._np.setCurrentIndex(idx2)
        # 密钥会随预设重置，缺少有效监听地址时不能沿用上一次的局域网设置。
        host_index = self._host.findData(preset.get("host", ""))
        if host_index < 0:
            host_index = self._host.findData(SERVER_DEFAULTS["host"])
        self._host.setCurrentIndex(host_index)
        self._set_flash_attention(preset.get("flash_attn", "auto"))
        self._set_act_type(preset.get("act_type"))
        # 反向重映射，恢复 param_groups 期望的键名
        pg_preset = {_REMAP_BACK.get(k, k): v for k, v in preset.items()}
        for w in self._parameter_groups:
            w.restore_exact(pg_preset)

    def _delete_preset(self):
        name = self._preset_combo.currentText()
        if not name:
            return
        dlg = ConfirmDialog(f'删除预设 "{name}"？', self)
        if dlg.exec():
            self._config.delete_preset(name)
            self._refresh_presets()

    def _export_presets(self):
        from core.config_preset import export_presets_to_file

        path, _ = QFileDialog.getSaveFileName(
            self, "导出预设", "presets_export.json", "JSON (*.json)"
        )
        if path:
            try:
                export_presets_to_file(self._config, path)
            except OSError as e:
                QMessageBox.warning(self, "导出失败", f"无法写入文件:\n{e}")

    def _import_presets(self):
        from core.config_preset import import_presets_from_file, PresetFormatError

        path, _ = QFileDialog.getOpenFileName(self, "导入预设", "", "JSON (*.json)")
        if not path:
            return
        try:
            result = import_presets_from_file(self._config, path)
        except (OSError, PresetFormatError) as e:
            QMessageBox.warning(self, "导入失败", str(e))
            return
        self._refresh_presets()
        QMessageBox.information(
            self,
            "导入完成",
            f"通用预设: {len(result['presets_added'])} 个\n"
            f"模型专属预设: {len(result['model_presets_added'])} 个",
        )
        self._refresh_presets()

    # ------------------------------------------------------------------
    # 开机自启
    # ------------------------------------------------------------------

    _REGISTRY_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
    _REG_VALUE_NAME = "LLMlauncher"

    def _toggle_autostart(self, state):
        enabled = bool(state)
        self._config.set("app.autostart", enabled)
        try:
            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER, self._REGISTRY_KEY, 0, winreg.KEY_SET_VALUE
            ) as k:
                if enabled:
                    exe = sys.executable
                    script = os.path.abspath(
                        os.path.join(os.path.dirname(__file__), "..", "main.py")
                    )
                    winreg.SetValueEx(k, self._REG_VALUE_NAME, 0, winreg.REG_SZ,
                                      f'"{exe}" "{script}"')
                else:
                    try:
                        winreg.DeleteValue(k, self._REG_VALUE_NAME)
                    except FileNotFoundError:
                        pass
        except Exception as e:
            logger.warning("注册表写入失败: %s", e)

    # ------------------------------------------------------------------
    # 外部信号槽
    # ------------------------------------------------------------------

    def on_switch_model(self, path: str):
        """接收 ModelLibraryPanel.switch_model 信号，切换模型路径"""
        self._model_path.setText(path)
        self._config.set("model.last_path", path)

        # 自动检测同目录 mmproj，找不到则清空（避免残留旧路径导致不匹配）
        from core.model_library import find_mmproj, model_name_from_path
        mmproj = find_mmproj(path)
        self._mmproj_path.setText(mmproj)
        self._config.set("model.mmproj_path", mmproj)

        # 加载该模型的专属预设（如有）
        name = model_name_from_path(path)
        preset = self._config.get_model_preset(name)
        if preset:
            self._restore_from_preset(preset)

        self._update_ctx_for_model(path)

    def _update_ctx_for_model(self, path: str):
        """根据模型 GGUF metadata 更新 context 选项和 GPU 层数范围"""
        from core.model_library import _parse_gguf
        try:
            info = _parse_gguf(path)
        except Exception:
            return

        # 更新上下文长度下拉（2 次幂，上限为模型最大 context）
        max_ctx = info.context_length
        if max_ctx > 0:
            options = []
            v = 512
            while v <= max_ctx:
                options.append(str(v))
                v *= 2
            if options:
                current = self._ctx.currentText()
                self._ctx.blockSignals(True)
                self._ctx.clear()
                self._ctx.addItems(options)
                idx = self._ctx.findText(current)
                self._ctx.setCurrentIndex(idx if idx >= 0 else self._ctx.count() - 1)
                self._ctx.blockSignals(False)

        # 更新 GPU 层数范围（auto ~ block_count）
        block_count = info.block_count
        if block_count > 0:
            current_ngl = self._ngl.value()
            self._ngl.setRange(-1, block_count)
            self._ngl.setToolTip(f"该模型共 {block_count} 层，auto = 由 llama-server 决定")
            # 若当前值超出新上限则夹紧
            self._ngl.setValue(min(current_ngl, block_count))
            self._inf_params.set_model_block_count(block_count)
