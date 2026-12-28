from PySide6.QtWidgets import (
    QGroupBox, QFormLayout, QSpinBox, QDoubleSpinBox,
    QComboBox, QCheckBox, QLineEdit, QWidget, QVBoxLayout, QPushButton,
    QFileDialog, QHBoxLayout
)
from PySide6.QtCore import Qt

from ui.parameter_options import CACHE_TYPES, SERVER_DEFAULTS

def _safe_int(v, default=0):
    try: return int(v)
    except: return default

def _safe_float(v, default=0.0):
    try: return float(v)
    except: return default


class ParameterForm(QFormLayout):
    """参数行同时登记显示名称和命令行别名，搜索不读取用户填写的值。"""

    def __init__(self, group):
        super().__init__(group)
        self.setContentsMargins(12, 12, 12, 10)
        self.setVerticalSpacing(6)
        self.setHorizontalSpacing(12)
        self._rows = []
        self._query = ""
        if group.isCheckable():
            group.toggled.connect(self._refresh)

    def add_parameter(self, label, field, aliases):
        if label:
            self.addRow(label, field)
            self.itemAt(self.rowCount() - 1, self.ItemRole.LabelRole).widget().setToolTip(aliases)
        else:
            self.addRow(field)
            label = field.text()
        self._rows.append(f"{label} {aliases}".casefold())

    def filter_rows(self, query):
        self._query = query.casefold().replace("_", "-").strip()
        return self._refresh()

    def _refresh(self):
        group = self.parentWidget()
        expanded = not group.isCheckable() or group.isChecked()
        title = group.title().casefold()
        matches = 0
        terms = self._query.split()
        short_flag = self._query.startswith("-") and not self._query.startswith("--")
        for row, keywords in enumerate(self._rows):
            if short_flag:
                # 短参数 -t 不应误命中 -tb、--temp 等。
                match = self._query in keywords.split()
            else:
                match = all(term in title or term in keywords for term in terms)
            matches += match
            self.setRowVisible(row, match and (expanded or bool(self._query)))
        return matches


class _CollapsibleGroup(QGroupBox):
    def __init__(self, title: str):
        super().__init__(title)
        self.setCheckable(True)
        self.setChecked(False)

    def _init_done(self):
        """保留默认值，未启用时由 QGroupBox 禁用子控件并收起各行。"""
        self._defaults = self._collect()
        self.layout().filter_rows("")

    def collect_params(self) -> dict:
        if not self.isChecked():
            return {}
        return self._collect()

    def _collect(self) -> dict:
        raise NotImplementedError

    def restore_params(self, d: dict):
        if d:
            self.setChecked(True)

    def restore_exact(self, params: dict):
        """恢复完整预设中的本组参数与启用状态。"""
        selected = {key: params[key] for key in self._defaults if key in params}
        if selected:
            self.restore_params({**self._defaults, **selected})
        self.setChecked(bool(selected))


class KVCacheParams(_CollapsibleGroup):
    _OPTIONAL_CHECKS = ("kvu", "no_kv_offload", "cache_prompt")

    def __init__(self):
        super().__init__("KV Cache 与显存")
        form = ParameterForm(self)
        self._ctk = QComboBox(); self._ctk.addItems(CACHE_TYPES)
        self._ctv = QComboBox(); self._ctv.addItems(CACHE_TYPES)
        self._ctk.setCurrentText(SERVER_DEFAULTS["cache_type_k"])
        self._ctv.setCurrentText(SERVER_DEFAULTS["cache_type_v"])
        self._kvu = QCheckBox("统一 KV 池"); self._kvu.setChecked(True)
        self._kvu.setToolTip("半选时沿用引擎默认；启用统一 KV 池后，新版引擎在池满时默认暂停最新请求，稍后重新计算。")
        self._preempt = QComboBox()
        self._preempt.addItem("跟随引擎", None)
        self._preempt.addItem("开启", True)
        self._preempt.addItem("关闭", False)
        self._preempt.setToolTip("统一 KV 池满时暂停最新请求，稍后重算。跟随引擎时不传参。")
        self._no_kv_offload = QCheckBox("KV 不放 GPU")
        self._cache_prompt = QCheckBox("Prompt Cache"); self._cache_prompt.setChecked(True)
        for box in (self._kvu, self._no_kv_offload, self._cache_prompt):
            box.setTristate(True)
        self._no_kv_offload.setToolTip("半选时沿用引擎默认；未选表示将 KV 放在 GPU，选中表示放在 CPU。")
        self._cache_prompt.setToolTip("半选时沿用引擎默认。")
        self._cache_idle = QCheckBox("缓存空闲 Slot"); self._cache_idle.setChecked(True)
        self._cache_ram = QSpinBox(); self._cache_ram.setRange(-2, 999999)
        self._cache_ram.setSpecialValueText("跟随引擎")
        self._cache_ram.setValue(SERVER_DEFAULTS["cache_ram"])
        self._cache_ram.setToolTip("跟随引擎时不传参；-1 = 无上限；0 = 禁用。")
        self._cache_disk = QLineEdit()
        self._cache_disk.setPlaceholderText("留空禁用，需要 RAM 缓存")
        self._cache_disk.setToolTip("磁盘提示缓存目录（--cache-disk），重启后可复用")
        self._browse_disk = QPushButton("…")
        self._browse_disk.setFixedWidth(32)
        self._browse_disk.setToolTip("选择磁盘缓存目录")
        self._browse_disk.clicked.connect(self._choose_disk)
        disk_row = QHBoxLayout()
        disk_row.addWidget(self._cache_disk)
        disk_row.addWidget(self._browse_disk)
        form.add_parameter("KV-K 量化 (-ctk)", self._ctk, "-ctk --cache-type-k")
        form.add_parameter("KV-V 量化 (-ctv)", self._ctv, "-ctv --cache-type-v")
        form.add_parameter("", self._kvu, "-kvu --kv-unified --no-kv-unified")
        form.add_parameter("统一 KV 抢占", self._preempt, "--kv-unified-preempt --no-kv-unified-preempt")
        form.add_parameter("", self._no_kv_offload, "--no-kv-offload --kv-offload")
        form.add_parameter("", self._cache_prompt, "--cache-prompt --no-cache-prompt")
        form.add_parameter("", self._cache_idle, "--cache-idle-slots --no-cache-idle-slots")
        form.add_parameter("Cache RAM (MiB)", self._cache_ram, "--cache-ram 内存缓存")
        form.add_parameter("磁盘缓存目录", disk_row, "-cdisk --cache-disk")
        self._kvu.stateChanged.connect(self._update_dependencies)
        self._cache_ram.valueChanged.connect(self._update_dependencies)
        self.toggled.connect(self._update_dependencies)
        self._init_done()

    def _update_dependencies(self):
        self._preempt.setEnabled(self.isChecked() and self._kvu.checkState() == Qt.CheckState.Checked)
        disk_enabled = self.isChecked() and self._cache_ram.value() != 0
        self._cache_disk.setEnabled(disk_enabled)
        self._browse_disk.setEnabled(disk_enabled)

    def _choose_disk(self):
        path = QFileDialog.getExistingDirectory(self, "选择磁盘缓存目录", self._cache_disk.text())
        if path:
            self._cache_disk.setText(path)

    def _collect(self):
        return {
            "cache_disk": self._cache_disk.text().strip() if self._cache_ram.value() else "",
            "kv_unified_preempt": self._preempt.currentData() if self._kvu.checkState() == Qt.CheckState.Checked else None,
            "ctk": self._ctk.currentText(),
            "ctv": self._ctv.currentText(),
            "cache_idle_slots": self._cache_idle.isChecked(),
            "cache_ram": None if self._cache_ram.value() == -2 else self._cache_ram.value(),
            **{key: self._check_value(getattr(self, f"_{key}")) for key in self._OPTIONAL_CHECKS},
        }

    @staticmethod
    def _check_value(box):
        state = box.checkState()
        return None if state == Qt.CheckState.PartiallyChecked else state == Qt.CheckState.Checked

    def restore_params(self, d: dict):
        super().restore_params(d)
        self._cache_disk.setText(d.get("cache_disk", ""))
        preempt = d.get("kv_unified_preempt")
        self._preempt.setCurrentIndex(0 if preempt is None else self._preempt.findData(preempt))
        if "ctk" in d: self._ctk.setCurrentText(d["ctk"])
        if "ctv" in d: self._ctv.setCurrentText(d["ctv"])
        for key in self._OPTIONAL_CHECKS:
            if key in d:
                box = getattr(self, f"_{key}")
                if d[key] is None:
                    box.setCheckState(Qt.CheckState.PartiallyChecked)
                else:
                    box.setChecked(d[key])
        if "cache_idle_slots" in d: self._cache_idle.setChecked(d["cache_idle_slots"])
        if "cache_ram" in d:
            self._cache_ram.setValue(-2 if d["cache_ram"] is None else d["cache_ram"])

    def restore_exact(self, params: dict):
        selected = {key: params[key] for key in self._defaults if key in params and params[key] is not None}
        if selected:
            implicit = dict.fromkeys((*self._OPTIONAL_CHECKS, "cache_ram"))
            self.restore_params({**self._defaults, **implicit, **selected})
        self.setChecked(bool(selected))

    def tuning_snapshot(self) -> dict:
        values = dict(self._collect(), cache_disk=self._cache_disk.text(),
                      kv_unified_preempt=self._preempt.currentData())
        return {"checked": self.isChecked(), "values": values}

    def restore_tuning_snapshot(self, snapshot: dict):
        self.restore_params(snapshot["values"])
        self.setChecked(snapshot["checked"])


class InferenceParams(_CollapsibleGroup):
    TUNING_DEFAULTS = {
        "threads": -1,
        "threads_batch": -1,
        "batch_size": 2048,
        "ubatch_size": 512,
        "n_cpu_moe": 0,
        "moe_cache_mib": None,
        "moe_cache_cpu_share": None,
        "poll": 50,
    }

    def __init__(self):
        super().__init__("推理速度")
        form = ParameterForm(self)
        self._threads = QSpinBox(); self._threads.setRange(-1, 256); self._threads.setValue(-1)
        self._threads_batch = QSpinBox(); self._threads_batch.setRange(-1, 256); self._threads_batch.setValue(-1)
        self._batch = QSpinBox(); self._batch.setRange(1, 65536); self._batch.setValue(2048)
        self._ubatch = QSpinBox(); self._ubatch.setRange(1, 65536); self._ubatch.setValue(512)
        self._threads_http = QSpinBox(); self._threads_http.setRange(-1, 256); self._threads_http.setValue(-1)
        self._n_cpu_moe = QSpinBox(); self._n_cpu_moe.setRange(0, 256); self._n_cpu_moe.setValue(0)
        self._moe_cache_fit = QCheckBox("自动配置 MoE 缓存")
        self._moe_cache_fit.setToolTip("--moe-cache-fit 根据可用内存和 CPU 自动选择未指定的参数，手动设置优先")
        self._moe_cache_mib = QSpinBox()
        self._moe_cache_mib.setRange(-1, 2_147_483_647)
        self._moe_cache_mib.setSpecialValueText("未设置")
        self._moe_cache_mib.setValue(-1)
        self._moe_cache_mib.setToolTip("未设置时沿用引擎默认值，0 会作为显式值传入。")
        self._moe_cache_cpu_share = QDoubleSpinBox()
        self._moe_cache_cpu_share.setDecimals(6)
        self._moe_cache_cpu_share.setRange(-0.01, 1.0)
        self._moe_cache_cpu_share.setSingleStep(0.01)
        self._moe_cache_cpu_share.setSpecialValueText("未设置")
        self._moe_cache_cpu_share.setValue(-0.01)
        self._moe_cache_cpu_share.valueChanged.connect(self._normalize_cpu_share)
        self._moe_cache_cpu_share.setToolTip("0 到 1，未设置时沿用引擎默认值。")
        self._no_warmup = QCheckBox("跳过预热")
        self._context_shift = QCheckBox("上下文滑动 (--context-shift)"); self._context_shift.setChecked(False)
        self._keep = QSpinBox(); self._keep.setRange(-1, 131072); self._keep.setValue(0)
        self._keep.setToolTip("-1 = 保留全部初始提示词；0 = 不保护前缀")
        self._poll = QSpinBox(); self._poll.setRange(0, 100); self._poll.setValue(50)
        form.add_parameter("线程数 (-t)", self._threads, "-t --threads")
        form.add_parameter("Prompt 线程 (-tb)", self._threads_batch, "-tb --threads-batch")
        form.add_parameter("逻辑批大小 (-b)", self._batch, "-b --batch-size")
        form.add_parameter("物理批大小 (-ub)", self._ubatch, "-ub --ubatch-size")
        form.add_parameter("HTTP 线程数", self._threads_http, "--threads-http")
        form.add_parameter("CPU MoE 层数", self._n_cpu_moe, "--n-cpu-moe")
        form.add_parameter("", self._moe_cache_fit, "--moe-cache-fit")
        form.add_parameter("MoE 缓存 (MiB)", self._moe_cache_mib, "--moe-cache-mib")
        form.add_parameter("MoE 缓存 CPU 比例", self._moe_cache_cpu_share, "--moe-cache-cpu-share")
        form.add_parameter("", self._no_warmup, "--no-warmup")
        form.add_parameter("", self._context_shift, "--context-shift")
        form.add_parameter("保护前缀 (--keep)", self._keep, "--keep")
        form.add_parameter("轮询级别", self._poll, "--poll")
        self._init_done()

    def _normalize_cpu_share(self, value: float):
        if self._moe_cache_cpu_share.minimum() < value < 0:
            self._moe_cache_cpu_share.setValue(0)

    def _collect(self):
        return {
            "threads": self._threads.value() if self._threads.value() != -1 else None,
            "threads_batch": self._threads_batch.value() if self._threads_batch.value() != -1 else None,
            "batch_size": self._batch.value() if self._batch.value() != 2048 else None,
            "ubatch_size": self._ubatch.value() if self._ubatch.value() != 512 else None,
            "threads_http": self._threads_http.value() if self._threads_http.value() != -1 else None,
            "n_cpu_moe": self._n_cpu_moe.value() if self._n_cpu_moe.value() != 0 else None,
            "moe_cache_fit": self._moe_cache_fit.isChecked(),
            "moe_cache_mib": self._moe_cache_mib.value() if self._moe_cache_mib.value() >= 0 else None,
            "moe_cache_cpu_share": self._moe_cache_cpu_share.value() if self._moe_cache_cpu_share.value() >= 0 else None,
            "no_warmup": self._no_warmup.isChecked(),
            "context_shift": self._context_shift.isChecked(),
            "keep": self._keep.value(),
            "poll": self._poll.value() if self._poll.value() != 50 else None,
        }

    def restore_params(self, d: dict):
        super().restore_params(d)
        self._restore_tuning_values({"moe_cache_mib": None, "moe_cache_cpu_share": None, **d})
        if "threads_http" in d: self._threads_http.setValue(-1 if d["threads_http"] is None else d["threads_http"])
        self._moe_cache_fit.setChecked(d.get("moe_cache_fit", False))
        if "no_warmup" in d: self._no_warmup.setChecked(d["no_warmup"])
        if "context_shift" in d: self._context_shift.setChecked(d["context_shift"])
        if "keep" in d: self._keep.setValue(d["keep"])

    def _restore_tuning_values(self, values: dict):
        boxes = {
            "threads": self._threads, "threads_batch": self._threads_batch,
            "batch_size": self._batch, "ubatch_size": self._ubatch,
            "n_cpu_moe": self._n_cpu_moe, "moe_cache_mib": self._moe_cache_mib,
            "moe_cache_cpu_share": self._moe_cache_cpu_share,
            "poll": self._poll,
        }
        for key, box in boxes.items():
            if key in values:
                default = self.TUNING_DEFAULTS[key]
                fallback = box.minimum() if default is None else default
                box.setValue(fallback if values[key] is None else values[key])

    def apply_tuning(self, params: dict):
        values = {key: params.get(key, default) for key, default in self.TUNING_DEFAULTS.items()}
        if self.isChecked():
            self._restore_tuning_values(values)
        elif values != self.TUNING_DEFAULTS:
            self.restore_params({**self._defaults, **values})

    def tuning_snapshot(self) -> dict:
        return {"checked": self.isChecked(), "values": self._collect()}

    def restore_tuning_snapshot(self, snapshot: dict):
        if snapshot["checked"]:
            self._restore_tuning_values(snapshot["values"])
        else:
            self.restore_params(snapshot["values"])
        self.setChecked(snapshot["checked"])

    def set_model_block_count(self, block_count: int):
        """按模型层数限制 --n-cpu-moe 上限。"""
        if block_count <= 0:
            self._n_cpu_moe.setRange(0, 256)
            self._n_cpu_moe.setToolTip("")
            return
        current = self._n_cpu_moe.value()
        self._n_cpu_moe.setRange(0, block_count)
        self._n_cpu_moe.setToolTip(f"该模型共 {block_count} 层，0 = 不额外保留 MoE 层在 CPU")
        self._n_cpu_moe.setValue(min(current, block_count))


class SamplingParams(_CollapsibleGroup):
    def __init__(self):
        super().__init__("采样参数")
        form = ParameterForm(self)
        self._temp = QDoubleSpinBox(); self._temp.setRange(0.0, 2.0); self._temp.setSingleStep(0.05)
        self._temp.setValue(SERVER_DEFAULTS["temp"])
        self._top_k = QSpinBox(); self._top_k.setRange(0, 1000)
        self._top_k.setValue(SERVER_DEFAULTS["top_k"])
        self._top_p = QDoubleSpinBox(); self._top_p.setRange(0.0, 1.0); self._top_p.setSingleStep(0.05)
        self._top_p.setValue(SERVER_DEFAULTS["top_p"])
        self._min_p = QDoubleSpinBox(); self._min_p.setRange(0.0, 1.0); self._min_p.setSingleStep(0.01)
        self._min_p.setValue(SERVER_DEFAULTS["min_p"])
        self._repeat_penalty = QDoubleSpinBox(); self._repeat_penalty.setRange(0.5, 2.0); self._repeat_penalty.setSingleStep(0.05)
        self._repeat_penalty.setValue(SERVER_DEFAULTS["repeat_penalty"])
        self._presence_penalty = QDoubleSpinBox(); self._presence_penalty.setRange(0.0, 2.0); self._presence_penalty.setSingleStep(0.05)
        self._presence_penalty.setValue(SERVER_DEFAULTS["presence_penalty"])
        self._frequency_penalty = QDoubleSpinBox(); self._frequency_penalty.setRange(0.0, 2.0); self._frequency_penalty.setSingleStep(0.05)
        self._frequency_penalty.setValue(SERVER_DEFAULTS["frequency_penalty"])
        self._seed = QSpinBox(); self._seed.setRange(-1, 2**31-1); self._seed.setValue(-1)
        self._n_predict = QSpinBox(); self._n_predict.setRange(-1, 100000); self._n_predict.setValue(-1)
        self._ignore_eos = QCheckBox("忽略 EOS")
        form.add_parameter("Temperature", self._temp, "--temp 温度")
        form.add_parameter("Top-K", self._top_k, "--top-k")
        form.add_parameter("Top-P", self._top_p, "--top-p")
        form.add_parameter("Min-P", self._min_p, "--min-p")
        form.add_parameter("重复惩罚", self._repeat_penalty, "--repeat-penalty")
        form.add_parameter("存在惩罚", self._presence_penalty, "--presence-penalty")
        form.add_parameter("频率惩罚", self._frequency_penalty, "--frequency-penalty")
        form.add_parameter("随机种子", self._seed, "-s --seed")
        form.add_parameter("最大生成长度", self._n_predict, "-n --predict --n-predict")
        form.add_parameter("", self._ignore_eos, "--ignore-eos")
        self._init_done()

    def _collect(self):
        return {
            "temperature": self._temp.value(),
            "top_k": self._top_k.value(),
            "top_p": self._top_p.value(),
            "min_p": self._min_p.value(),
            "repeat_penalty": self._repeat_penalty.value(),
            "presence_penalty": self._presence_penalty.value(),
            "frequency_penalty": self._frequency_penalty.value(),
            "seed": self._seed.value(),
            "n_predict": self._n_predict.value(),
            "ignore_eos": self._ignore_eos.isChecked(),
        }

    def restore_params(self, d: dict):
        super().restore_params(d)
        if "temperature" in d: self._temp.setValue(d["temperature"])
        if "top_k" in d: self._top_k.setValue(d["top_k"])
        if "top_p" in d: self._top_p.setValue(d["top_p"])
        if "min_p" in d: self._min_p.setValue(d["min_p"])
        if "repeat_penalty" in d: self._repeat_penalty.setValue(d["repeat_penalty"])
        if "presence_penalty" in d: self._presence_penalty.setValue(d["presence_penalty"])
        if "frequency_penalty" in d: self._frequency_penalty.setValue(d["frequency_penalty"])
        if "seed" in d: self._seed.setValue(d["seed"])
        if "n_predict" in d: self._n_predict.setValue(d["n_predict"])
        if "ignore_eos" in d: self._ignore_eos.setChecked(d["ignore_eos"])


class ReasoningParams(_CollapsibleGroup):
    def __init__(self):
        super().__init__("聊天模板与思考/推理")
        form = ParameterForm(self)
        self._chat_template_file = QLineEdit(); self._chat_template_file.setPlaceholderText("留空使用模型内置模板")
        self._btn_browse_chat_template = QPushButton("浏览")
        self._btn_browse_chat_template.clicked.connect(self._browse_chat_template_file)
        template_row = QHBoxLayout()
        template_row.addWidget(self._chat_template_file)
        template_row.addWidget(self._btn_browse_chat_template)
        self._jinja = QCheckBox("启用 Jinja 模板 (--jinja)")
        self._jinja.setChecked(True)
        self._rea = QComboBox(); self._rea.addItems(["auto","on","off"])
        self._rea_format = QComboBox(); self._rea_format.addItems(["auto","none","deepseek","deepseek-legacy"])
        self._rea_budget = QSpinBox(); self._rea_budget.setRange(-1, 100000); self._rea_budget.setValue(-1)
        form.add_parameter("聊天模板文件", template_row, "--chat-template-file")
        form.add_parameter("", self._jinja, "--jinja --no-jinja")
        form.add_parameter("思考模式 (-rea)", self._rea, "-rea --reasoning")
        form.add_parameter("思考格式", self._rea_format, "--reasoning-format")
        form.add_parameter("思考预算", self._rea_budget, "--reasoning-budget")
        self._init_done()

    def _collect(self):
        return {
            "chat_template_file": self._chat_template_file.text().strip() or None,
            "jinja": self._jinja.isChecked(),
            "reasoning": self._rea.currentText(),
            "reasoning_format": self._rea_format.currentText(),
            "reasoning_budget": self._rea_budget.value(),
        }

    def _browse_chat_template_file(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "选择聊天模板文件", "",
            "Jinja Files (*.jinja *.jinja2 *.tmpl);;All Files (*)",
        )
        if path:
            self._chat_template_file.setText(path)

    def restore_params(self, d: dict):
        super().restore_params(d)
        if "chat_template_file" in d: self._chat_template_file.setText(d["chat_template_file"] or "")
        if "jinja" in d: self._jinja.setChecked(d["jinja"])
        if "reasoning" in d: self._rea.setCurrentText(d["reasoning"])
        if "reasoning_format" in d and d["reasoning_format"]: self._rea_format.setCurrentText(d["reasoning_format"])
        if "reasoning_budget" in d: self._rea_budget.setValue(d["reasoning_budget"])


class MultimodalParams(_CollapsibleGroup):
    def __init__(self):
        super().__init__("多模态")
        form = ParameterForm(self)
        self._mmproj_auto = QCheckBox("自动加载可用 mmproj"); self._mmproj_auto.setChecked(True)
        self._mmproj_offload = QCheckBox("视觉编码器放 GPU"); self._mmproj_offload.setChecked(True)
        self._img_min = QSpinBox(); self._img_min.setRange(0, 10000); self._img_min.setValue(0)
        self._img_max = QSpinBox(); self._img_max.setRange(0, 10000); self._img_max.setValue(0)
        form.add_parameter("", self._mmproj_auto, "--mmproj-auto --no-mmproj")
        form.add_parameter("", self._mmproj_offload, "--mmproj-offload --no-mmproj-offload")
        form.add_parameter("最小视觉 Token", self._img_min, "--image-min-tokens")
        form.add_parameter("最大视觉 Token", self._img_max, "--image-max-tokens")
        self._init_done()

    def _collect(self):
        return {
            "mmproj_auto": self._mmproj_auto.isChecked(),
            "mmproj_offload": self._mmproj_offload.isChecked(),
            "image_min_tokens": self._img_min.value() if self._img_min.value() > 0 else None,
            "image_max_tokens": self._img_max.value() if self._img_max.value() > 0 else None,
        }

    def restore_params(self, d: dict):
        super().restore_params(d)
        if "mmproj_auto" in d: self._mmproj_auto.setChecked(d["mmproj_auto"])
        if "mmproj_offload" in d: self._mmproj_offload.setChecked(d["mmproj_offload"])
        if "image_min_tokens" in d: self._img_min.setValue(d["image_min_tokens"] or 0)
        if "image_max_tokens" in d: self._img_max.setValue(d["image_max_tokens"] or 0)


class SecurityParams(_CollapsibleGroup):
    def __init__(self):
        super().__init__("安全与访问控制")
        form = ParameterForm(self)
        self._api_key = QLineEdit(); self._api_key.setPlaceholderText("留空不传参")
        self._timeout = QSpinBox(); self._timeout.setRange(0, 86400)
        self._timeout.setValue(SERVER_DEFAULTS["timeout"])
        self._metrics = QCheckBox("Prometheus 监控 (--metrics)")
        self._slots = QCheckBox("Slots 端点 (--slots)"); self._slots.setChecked(True)
        form.add_parameter("API Key", self._api_key, "--api-key 密钥")
        form.add_parameter("超时秒数", self._timeout, "--timeout")
        form.add_parameter("", self._metrics, "--metrics")
        form.add_parameter("", self._slots, "--slots --no-slots")
        self._init_done()

    def _collect(self):
        return {
            "api_key": self._api_key.text() or None,
            "timeout": self._timeout.value(),
            "metrics": self._metrics.isChecked(),
            "slots": self._slots.isChecked(),
        }

    def restore_params(self, d: dict):
        super().restore_params(d)
        if "api_key" in d: self._api_key.setText(d["api_key"] or "")
        if "timeout" in d: self._timeout.setValue(d["timeout"])
        if "metrics" in d: self._metrics.setChecked(d["metrics"])
        if "slots" in d: self._slots.setChecked(d["slots"])


class SpeculativeParams(_CollapsibleGroup):
    def __init__(self):
        super().__init__("投机解码 (Speculative Decoding)")
        form = ParameterForm(self)
        self._spec_type = QComboBox()
        self._spec_type.addItems(["auto", "none", "draft-simple", "draft-eagle3", "draft-mtp", "draft-dflash", "draft-dspark", "draft-dflash2", "draft-lilicorr", "ngram-simple", "ngram-map-k", "ngram-map-k4v", "ngram-mod", "ngram-cache"])
        self._spec_type.setToolTip("auto 让引擎根据草稿文件选择类型；none 明确关闭投机解码。")
        self._draft_n_max = QSpinBox(); self._draft_n_max.setRange(1, 64); self._draft_n_max.setValue(3)
        self._draft_n_min = QSpinBox(); self._draft_n_min.setRange(0, 64); self._draft_n_min.setValue(0)
        self._draft_p_split = QDoubleSpinBox(); self._draft_p_split.setRange(0.0, 1.0); self._draft_p_split.setSingleStep(0.05); self._draft_p_split.setValue(0.1)
        self._draft_p_min = QDoubleSpinBox(); self._draft_p_min.setRange(0.0, 1.0); self._draft_p_min.setSingleStep(0.05); self._draft_p_min.setValue(0.0)
        # 草稿模型文件选择
        draft_model_row = QWidget()
        draft_model_layout = QHBoxLayout(draft_model_row)
        draft_model_layout.setContentsMargins(0, 0, 0, 0)
        self._draft_model = QLineEdit(); self._draft_model.setPlaceholderText("草稿模型路径")
        self._browse_btn = QPushButton("...")
        self._browse_btn.setFixedWidth(32)
        self._browse_btn.clicked.connect(self._browse_draft_model)
        draft_model_layout.addWidget(self._draft_model)
        draft_model_layout.addWidget(self._browse_btn)
        form.add_parameter("投机类型", self._spec_type, "--spec-type")
        form.add_parameter("最大草稿数", self._draft_n_max, "--spec-draft-n-max")
        form.add_parameter("最小草稿数", self._draft_n_min, "--spec-draft-n-min")
        form.add_parameter("分割概率", self._draft_p_split, "--spec-draft-p-split")
        form.add_parameter("最小概率", self._draft_p_min, "--spec-draft-p-min")
        form.add_parameter("草稿模型 (-md)", draft_model_row, "-md --model-draft --spec-draft-model")
        self._init_done()

    def _browse_draft_model(self):
        path, _ = QFileDialog.getOpenFileName(self, "选择草稿模型", "", "GGUF Files (*.gguf)")
        if path:
            self._draft_model.setText(path)

    def _collect(self):
        spec_type = self._spec_type.currentText()
        return {
            "spec_type": None if spec_type == "auto" else spec_type,
            "spec_draft_n_max": self._draft_n_max.value(),
            "spec_draft_n_min": self._draft_n_min.value(),
            "spec_draft_p_split": self._draft_p_split.value(),
            "spec_draft_p_min": self._draft_p_min.value(),
            "spec_draft_model": self._draft_model.text() or None,
        }

    def restore_params(self, d: dict):
        super().restore_params(d)
        if "spec_type" in d: self._spec_type.setCurrentText(d["spec_type"] or "auto")
        if "spec_draft_n_max" in d: self._draft_n_max.setValue(d["spec_draft_n_max"])
        if "spec_draft_n_min" in d: self._draft_n_min.setValue(d["spec_draft_n_min"])
        if "spec_draft_p_split" in d: self._draft_p_split.setValue(d["spec_draft_p_split"])
        if "spec_draft_p_min" in d: self._draft_p_min.setValue(d["spec_draft_p_min"])
        if "spec_draft_model" in d: self._draft_model.setText(d["spec_draft_model"] or "")

    def tuning_snapshot(self) -> dict:
        return {"checked": self.isChecked(), "values": self._collect()}

    def restore_tuning_snapshot(self, snapshot: dict):
        self.restore_params(snapshot["values"])
        self.setChecked(snapshot["checked"])
