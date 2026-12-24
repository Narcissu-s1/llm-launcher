"""自动调优页、后台任务与原有服务之间的协调。"""

from pathlib import Path
import threading

from PySide6.QtCore import QObject, QThread, QTimer, Signal
from PySide6.QtWidgets import QApplication, QMessageBox

from core.autotune.engine import Tuning
from core.autotune.records import check_environment, devices, engine_version, files, hardware
from core.autotune.search import modified
from core.model_library import _parse_gguf
from core.model_resolver import ModelResolver
from core.process_manager import ProcessError, ProcessStatus, ProcessSupervisor


class _Environment(QThread):
    def __init__(self, params, parent):
        super().__init__(parent)
        self.params = params
        self.details = "设备与引擎信息未知"
        self.total_mib = 0

    def run(self):
        try:
            model = _parse_gguf(self.params["model_path"])
            gpus = devices()
            if len(gpus) == 1:
                self.total_mib = gpus[0]["total_mib"]
            names = [f"{g['name']}  空闲 {g['free_mib']} MiB" for g in gpus]
            gpu = " / ".join(names) or "显存未知"
            self.details = f"{model.quant_type or '量化未知'} · {gpu} · {engine_version(self.params['server_path'])}"
        except OSError:
            self.details = "无法读取模型或引擎"


class _Worker(QThread):
    progress = Signal(dict)

    def __init__(self, params, settings, folder, parent):
        super().__init__(parent)
        self.task = Tuning(params, settings, folder, threading.Event(), threading.Event(), self.progress.emit)
        self.result = {}

    def run(self):
        try:
            self.result = self.task.run()
        except Exception as error:
            # 不把含原始请求、路径或启动命令的异常内容交给历史记录。
            self.result = dict(status="error", message=f"后台调优失败（{type(error).__name__}）。")


class AutoTuneController(QObject):
    def __init__(self, window, folder):
        super().__init__(window)
        self.window = window
        self.panel = window._autotune
        self.control = window._control
        self.supervisor = window._supervisor
        self.folder = folder
        self.worker = self.probe = None
        self.restore_params = None
        self.restoring = False
        window._bridge.status_changed.connect(self._restore_status)
        self.snapshot = self.applied = None
        self.target = self.original = self.identified = None
        self.identified_target = None
        self.quality_warning = ""
        self.exiting = False
        self.panel.start_requested.connect(self.start)
        self.panel.cancel_requested.connect(self.cancel)
        self.panel.finish_requested.connect(self.finish)
        self.panel.apply_requested.connect(self.apply)
        self.panel.save_requested.connect(self.save)
        self.panel.undo_requested.connect(self.undo)
        self.refresh_timer = QTimer(self, singleShot=True, interval=100)
        self.refresh_timer.timeout.connect(self.refresh)
        for signal in (window._right_tabs.currentChanged, self.control._model_path.textChanged,
                       self.control._server_path.textChanged, self.control._ctx.currentTextChanged,
                       self.control._np.currentTextChanged, self.control._router_mode.toggled,
                       self.control._embeddings.toggled):
            signal.connect(self._schedule)
        QApplication.instance().aboutToQuit.connect(self.shutdown)

    def _schedule(self):
        self.refresh_timer.start()

    def _params(self):
        values = self.control.collect_params()
        if values.get("router_mode") or values.get("embeddings"):
            raise ValueError("请关闭路由和嵌入模式，选择单个生成模型。")
        path = Path(values["model_path"])
        if not path.is_file() or path.suffix.lower() != ".gguf":
            raise ValueError("请先在左侧选择 GGUF 模型。")
        values["model_path"] = str(path.resolve())
        values["server_path"] = str(Path(ModelResolver(self.control._server_path.text().strip()).resolve()).resolve())
        return values

    def refresh(self):
        if (self.exiting or self.worker or self.probe
                or self.window._right_tabs.currentWidget() is not self.panel):
            return
        try:
            params = self._params()
        except (ValueError, OSError) as error:
            self.panel.set_capacity(0)
            self.panel.set_limits(0, 0)
            self.panel.set_environment("", str(error))
            return
        self.panel.set_environment(Path(params["model_path"]).stem, "正在读取设备、量化和引擎版本…")
        self.probe = _Environment(params, self)
        self.probe.finished.connect(self._probed)
        self.probe.start()

    def _probed(self):
        probe, self.probe = self.probe, None
        probe.deleteLater()
        if self.exiting or self.worker:
            return
        try:
            params = self._params()
        except (ValueError, OSError) as error:
            self.panel.set_capacity(0)
            self.panel.set_limits(0, 0)
            self.panel.set_environment("", str(error))
            return
        if probe.params != params:
            self.refresh()
            return
        context, lanes = params["context_size"], params["parallel"]
        self.panel.set_capacity(context // lanes)
        self.panel.set_limits(lanes, probe.total_mib)
        self.panel.set_environment(Path(params["model_path"]).stem,
                                   f"{probe.details}\n上下文 {context} · {lanes} 路 · 每路 {context // lanes} token")

    def _lock(self, busy):
        self.control._btn_start.setEnabled(not busy)
        self.control._btn_stop.setEnabled(not busy)
        self.window._tray.set_busy(busy)

    def _settings(self, params, settings):
        """先校验输入和面板可表达的档位，再决定是否暂停现有服务。"""
        settings = settings.copy()
        for key in ("capacity", "lanes", "time_limit_s", "input_tokens", "output_tokens", "reserve_mib", "latency_ms"):
            value = settings.get(key, 0)
            if type(value) is not int or value < 0:
                raise ValueError("容量、路数、显存、时间和输入输出量须为非负整数。")
        base_lanes = params["parallel"]
        context = params["context_size"]
        lanes = settings.get("lanes") or base_lanes
        capacity = settings.get("capacity") or context // base_lanes
        if capacity < 8:
            raise ValueError("每路上下文至少需要 8 token。")
        if settings["scenario"] == "parallel" and lanes < 2:
            raise ValueError("并发吞吐需要至少同时处理两路请求。")
        if settings.get("kv_precision", "keep") not in ("keep", "q8", "low"):
            raise ValueError("请选择可用的 KV 精度范围。")
        locks = set(settings.get("locks", ()))
        mode = settings.get("mode")
        parameters = set(settings.get("parameters", ())) - locks
        if mode is not None and (mode not in ("single", "sequential") or not parameters
                                 or mode == "single" and len(parameters) != 1):
            raise ValueError("请选择符合调优方式的未锁定参数。")

        context_options = [int(self.control._ctx.itemText(i)) for i in range(self.control._ctx.count())]
        parallel_options = [int(self.control._np.itemText(i)) for i in range(self.control._np.count())]
        context_limit = max(context_options) if "context_size" in parameters else context
        lanes_limit = max(parallel_options) if "parallel" in parameters else base_lanes
        if lanes > lanes_limit:
            raise ValueError(f"至少 {lanes} 路请求超出可用档位，请核对并发选项和锁定条件。")
        workload = settings.get("input_tokens", 0) + settings.get("output_tokens", 0) + 2
        if context_limit < lanes * max(capacity, workload):
            raise ValueError("当前可调档位无法同时满足每路容量、输入输出量和所需并发，请核对上下文选项与锁定条件。")
        library_dir = self.control._config.get("app.model_dir")
        settings.update(context_options=context_options, parallel_options=parallel_options,
                        model_dirs=[library_dir] if library_dir and Path(library_dir).is_dir() else [])
        return settings

    def start(self, settings):
        if self.worker or self.exiting or self.restoring:
            return
        try:
            check_environment()
            params = self._params()
            files(params)
            settings = self._settings(params, settings)
        except (ValueError, OSError) as error:
            QMessageBox.warning(self.panel, "无法开始调优", str(error))
            return
        self.restore_params = None
        if self.supervisor.status() in (ProcessStatus.STARTING, ProcessStatus.RUNNING):
            old = self.supervisor.running_params
            if not old:
                QMessageBox.warning(self.panel, "服务正在运行", "无法确认原启动参数，已保留现有服务。")
                return
            source = old.get("model_path") or old.get("models_dir")
            answer = QMessageBox.question(
                self.panel, "暂停当前服务",
                f"当前服务使用 {source}（端口 {old.get('port', 8080)}）。\n"
                "无法确认请求是否结束，暂停会中断正在处理的请求。\n是否暂停并在调优结束或取消后按原配置恢复？",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
            )
            if answer != QMessageBox.Yes:
                return
            self.restore_params = old
        try:
            worker = _Worker(params, settings, self.folder, self)
        except (ValueError, OSError, KeyError) as error:
            self.restore_params = None
            QMessageBox.warning(self.panel, "无法开始调优", str(error))
            return
        if self.restore_params:
            if not self.supervisor.stop():
                worker.deleteLater()
                self.restore_params = None
                QMessageBox.warning(self.panel, "无法暂停服务", "未能确认原服务退出，调优没有启动。")
                return
        self.original = params
        self.target = None
        self.quality_warning = ""
        self._lock(True)
        self.panel.set_running(True)
        self.worker = worker
        self.worker.progress.connect(self.panel.update_progress)
        self.worker.finished.connect(self._done)
        self.worker.start()

    def cancel(self):
        if self.worker:
            self.worker.task.cancel.set()

    def finish(self):
        if self.worker:
            self.worker.task.finish.set()

    def _done(self):
        worker, self.worker = self.worker, None
        worker.deleteLater()
        if self.exiting:
            return
        result = worker.result
        self.identified = worker.task.identified
        self.identified_target = getattr(worker.task, "identified_target", None) or self.identified
        self.quality_warning = result.get("quality_warning", "")
        if result.get("status") in ("improved", "viable", "tradeoff") and result.get("changes"):
            self.target = modified(self.original, {k: v[1] for k, v in result["changes"].items()})
        self._lock(False)
        if self.restore_params:
            try:
                self.restoring = True
                self.supervisor.start(self.restore_params)
            except (ProcessError, OSError) as error:
                self.restoring = False
                QMessageBox.warning(self.panel, "恢复服务失败", f"原启动配置仍保留。\n{error}")
        self.panel.show_result(result)
        self._schedule()

    def _restore_status(self, status):
        if not self.restoring or self.exiting or status == ProcessStatus.STARTING:
            return
        self.restoring = False
        if status == ProcessStatus.RUNNING:
            self.restore_params = None
        elif status == ProcessStatus.CRASHED:
            QMessageBox.warning(self.panel, "恢复服务失败", "原服务在加载时退出。已保留原启动配置，请查看日志。")

    def _current(self, expected, *, check_device=True):
        try:
            check_environment()
            current = self._params()
            if ProcessSupervisor._build_command(current) != ProcessSupervisor._build_command(expected):
                return False
            if check_device:
                identity = self.identified_target if expected is self.target else self.identified
                return identity == {"files": files(current), "hardware": hardware(devices())}
            return True
        except (OSError, ValueError):
            return False

    def _use(self, save):
        if self.worker or not self.target:
            return
        try:
            already_applied = self._current(self.target)
            if not already_applied and (not self._current(self.original)
                                        or self.identified_target != {"files": files(self.target),
                                                                      "hardware": hardware(devices())}):
                QMessageBox.warning(self.panel, "配置已变化", "模型、设备、引擎或面板参数已经变化，请重新调优。")
                return
            if already_applied and not save:
                return
            if self.quality_warning and QMessageBox.question(
                self.panel, "确认输出质量风险", self.quality_warning + "\n是否" + ("另存预设？" if save else "应用此配置？"),
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
            ) != QMessageBox.Yes:
                return
            if save:
                self.control.save_tuning(self.target)
                return
            self.snapshot = self.control.apply_tuning(self.target)
        except (ValueError, OSError) as error:
            QMessageBox.warning(self.panel, "无法复现配置", str(error))
            return
        self.applied = self.target
        self.panel.set_undo_available(True)
        self.window.statusBar().showMessage("已应用到左侧面板，启动服务后生效。", 6000)

    def apply(self):
        self._use(False)

    def save(self):
        self._use(True)

    def undo(self):
        if not self.snapshot or self.worker:
            return
        if not self._current(self.applied, check_device=False):
            QMessageBox.warning(self.panel, "无法直接撤销", "应用后参数已被修改，已保留你的新设置。")
            return
        self.control.undo_tuning(self.snapshot)
        self.snapshot = self.applied = None
        self.panel.set_undo_available(False)
        self.window.statusBar().showMessage("已撤销调优改动。", 6000)

    def shutdown(self):
        self.exiting = True
        self.refresh_timer.stop()
        self.cancel()
        for thread in (self.worker, self.probe):
            if thread:
                thread.wait()
