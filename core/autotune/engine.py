"""单次本地调优任务。后台串行加载，辅助工具只参与搜索，正式结论都来自服务。"""

import threading
import time
from pathlib import Path
from statistics import median

import psutil

from core.model_library import _parse_gguf
from core.autotune.records import (
    MemorySampler, RunLog, check_environment, devices, engine_version, files, free_memory, hardware,
)
from core.autotune.runtime import TrialError, TrialServer
from core.autotune.search import (
    BUDGETS, LABELS, PRIMARY, changes, display_value, paired, paired_gain, performance, selected, summarize, variation,
)


class Tuning:
    def __init__(self, params, settings, folder, cancel, finish, progress, *, use_tools=True):
        self.base = params.copy()
        self.settings = settings.copy()
        self.folder = Path(folder)
        self.cancel = cancel
        self.finish = finish
        self.progress = progress
        self.use_tools = use_tools
        self.scenario = settings["scenario"]
        self.metric = PRIMARY[self.scenario]
        self.per_axis, self.extra = BUDGETS[settings["budget"]]
        self.parameters = selected(settings)
        if settings.get("mode") == "single":
            self.extra = 0
        self.limit = len(self.parameters) * self.per_axis + self.extra
        self.lanes = settings.get("lanes") or params["parallel"]
        self.capacity = settings.get("capacity") or params["context_size"] // params["parallel"]
        self.settings.update(capacity=self.capacity, lanes=self.lanes)
        active = set(self.parameters) - set(settings.get("locks", ()))
        cache_test = next((k for k in ("cache_ram", "cache_prompt") if k in active), "")
        slots = max(params["parallel"], self.lanes)
        if "parallel" in active:
            slots = max(slots, *settings.get("parallel_options", (1, 2, 4, 8)))
        self.workload = dict(lanes=self.lanes, capacity=self.capacity, cache_test=cache_test,
                             cache_sessions=slots + self.lanes, workload=settings.get("workload", "auto"),
                             input_tokens=settings.get("input_tokens", 0), output_tokens=settings.get("output_tokens", 0))
        self.time_limit = settings.get("time_limit_s", 0)
        self.expired = False
        self.items = []
        self.current = {}
        self.identified_target = None
        self.noise = None
        self.capacity_s = 0.0
        self.baseline = None
        self.spec_methods = {}
        self._seen_files = {}
        self.reserve = settings.get("reserve_mib", 0)
        self.latency = settings.get("latency_ms", 0)
        self.tried = 0
        self.started = time.monotonic()
        self.events = []
        self.history = None
        self.tools = None
        self.best = None
        self.eta = None
        self.load_s = self.task_s = 0
        self.last_failure = ""
        self.calibration = []
        self.identified = None

    def _expire(self):
        if not self.cancel.is_set():
            self.expired = True
            self.cancel.set()

    def _check(self):
        if self.cancel.is_set():
            raise InterruptedError

    def _note(self, message):
        self.events.append(message)

    def _update(self, stage, message):
        self._check()
        elapsed = time.monotonic() - self.started
        self.progress(dict(stage=stage, message=message, tried=self.tried, limit=self.limit,
                           elapsed_s=elapsed, eta_s=self.eta, best=self.best,
                           details="\n".join(self.events[-30:]), **self.current))

    def _record(self, trial):
        self.history.data["trials"].append(trial)
        self.history.save()

    def _recover(self):
        if self.free is None:
            return
        deadline = time.monotonic() + 6
        while True:
            self._check()
            current = devices()
            if hardware(current) != self.identified["hardware"]:
                raise TrialError("invalid", "设备或显存计数器发生变化，无法继续公平比较")
            # 已核对设备身份及顺序，逐卡等待恢复，避免低余量的卡掩盖另一张卡的占用变化。
            if all(now["free_mib"] >= before["free_mib"] - 384
                   for now, before in zip(current, self.gpus, strict=True)):
                return
            if time.monotonic() >= deadline:
                raise TrialError("invalid", "显存未恢复到测试前的水平，请关闭其他占用后重试")
            self.cancel.wait(0.25)

    def _request(self, server, sample, text=""):
        row = server.measure(self.scenario, sample, text=text)
        row["sample"] = sample
        if not row.get(self.metric):
            raise TrialError("invalid", "缺少场景所需的主要指标")
        duration = max(row.get("max_lane_elapsed_ms", row["elapsed_ms"]), row.get("cold_max_lane_elapsed_ms", 0))
        if self.latency and duration > self.latency:
            raise TrialError("limit", f"单路完成时间 {duration:.0f} ms 超过上限 {self.latency} ms")
        return row

    def _memory(self, sampler, trial):
        if self.gpus:
            sampler.sample()
        trial["free_mib"] = sampler.minimum_for(trial["effective"]) if self.gpus else None
        trial["device_free_mib"] = dict(sampler.by_device)
        self.current["free_mib"] = trial["free_mib"]
        if self.reserve:
            if trial["free_mib"] is None:
                raise TrialError("invalid", "无法核实最少空闲显存")
            if trial["free_mib"] < self.reserve:
                raise TrialError("reserve", f"仅余 {trial['free_mib']} MiB 显存，要求 {self.reserve} MiB")
        for row in trial["rows"]:
            row["free_mib"] = trial["free_mib"]

    def _validate_effective(self, config, evidence, rows):
        p = performance(config)
        if evidence.get("parallel", p["parallel"]) != p["parallel"]:
            raise TrialError("invalid", "实际并发槽位与指定值不同")
        for key in ("flash_attn", "kv_unified", "cache_ram"):
            expected = p[key]
            if key == "flash_attn":
                expected = {"on": True, "off": False}.get(expected)
            if expected is not None and expected != -1 and key in evidence and expected != evidence[key]:
                raise TrialError("invalid", f"{LABELS[key]} 未按请求生效")
        if p["cache_type_v"].startswith(("q", "iq")) and evidence.get("flash_attn") is not True:
            raise TrialError("invalid", "量化 V 未确认 Flash Attention 生效")
        if not rows and self.baseline:
            base = self.baseline.get("effective", {})
            changed = changes(self.base, config)
            for key, field in (("n_gpu_layers", "offloaded"), ("flash_attn", "flash_attn"),
                               ("kv_unified", "kv_unified"), ("batch_size", "batch_size"),
                               ("ubatch_size", "ubatch_size"), ("cache_ram", "cache_ram")):
                if key in changed or field not in base:
                    continue
                if base[field] != evidence.get(field):
                    if key in self.settings.get("locks", ()):
                        raise TrialError("invalid", f"已锁定的{LABELS[key]}实际值发生变化或无法确认")
                    self._note(f"引擎联动 · {LABELS[key]} {base[field]} → {evidence.get(field, '未知')}")
        method = p["spec_type"]
        active = evidence.get("spec_type", "none").split(",")
        if method == "none" and active != ["none"]:
            raise TrialError("invalid", "未能关闭投机解码")
        if method not in ("none", "auto") and method not in active:
            raise TrialError("invalid", "未确认投机方法生效，可能已经回退")
        if method != "none" and rows and not any("acceptance" in row for row in rows):
            raise TrialError("inactive", "未观测到草稿提议，无法判断投机加速")
        for key in ("spec_draft_n_min", "spec_draft_n_max", "spec_draft_p_min"):
            if key in changes(self.base, config) and evidence.get(key) != p[key]:
                raise TrialError("invalid", f"无法确认{LABELS[key]}生效")

    def _time_left(self):
        if not self.time_limit:
            return float("inf")
        return self.time_limit - (time.monotonic() - self.started)

    def _verification_time(self):
        count = 4 if self.scenario == "chat" else 3
        groups = 2 if self.baseline and self.baseline["status"] == "ok" else 1
        return 2 * groups * (self.load_s + (count + 1 + bool(self.settings.get("text"))) * self.task_s
                             + self.capacity_s) + 2

    def _estimate(self, verifying=None):
        if self.task_s:
            if verifying is None:
                left = max(0, self.limit - self.tried)
                self.eta = left * (self.load_s + 3 * self.task_s + self.capacity_s) + self._verification_time()
            else:
                self.eta = verifying * (self.load_s + 4 * self.task_s + self.capacity_s)
            self.eta = min(self.eta, max(0, self._time_left()))

    def _pressure_probe(self, server, trial, config):
        """大并发长输出时，用同一服务的短压测复核首个样本的劣势。"""
        if (not self.tools or self.scenario != "parallel" or self.lanes < 4
                or self.reserve or self.latency or self.workload["cache_test"]
                or self.workload["workload"] != "auto" or self.lanes != self.base["parallel"]
                or config["parallel"] != self.lanes or config.get("spec_type", "none") != "none"
                or not self.tools.can_pressure(server.url)):
            return
        first = trial["rows"][0]
        length = first["generated_n"] // self.lanes
        duration = first["elapsed_ms"] / 1000
        # 脚本每路 4 次、每次 32 个输出。连同基准两次压测需比补两次目标请求便宜。
        estimate = self.history.costs.get("server-bench", 0.5 + duration * 128 / max(1, length))
        if estimate >= 0.8 * duration or estimate + self._verification_time() > self._time_left():
            return
        self._update("并发辅助测量", "在当前临时服务交叉检查吞吐")
        start = time.monotonic()
        score = self.tools.pressure(server.url, api_key=server.api_key)
        self.history.costs["server-bench"] = time.monotonic() - start
        if score:
            trial["pressure_tps"] = score
            self._note(f"并发辅助测量 {score:.2f} token/s，仅用于判断是否追加样本")

    def _measure(self, config, stage, samples, *, round_no=0, reference=False, compare=None, parent=None):
        self._check()
        trial = dict(stage=stage, round=round_no, requested=performance(config), rows=[])
        if parent is not None:
            trial.update(parent=performance(parent), delta=changes(parent, config))
        description = "、".join(f"{LABELS[k]}={display_value(k, v[1])}" for k, v in changes(self.base, config).items()) or "当前配置"
        self._update(stage, f"正在加载 · {description}")
        self._check()
        start = time.monotonic()
        try:
            if config["parallel"] < self.lanes or config["context_size"] < self.lanes * self.capacity:
                raise TrialError("limit", "指定槽位或总上下文小于固定工作量要求")
            if self._time_left() <= 0:
                raise TrialError("budget", "已达到调优时间上限")
            identity = files(config)
            draft = config.get("spec_draft_model")
            if draft and config.get("spec_type") != "none":
                if self._seen_files.setdefault(draft, identity) != identity:
                    raise TrialError("invalid", "草稿模型文件已发生变化")
            with MemorySampler(self.gpus) as sampler, TrialServer(dict(config, _workload=self.workload), self.cancel) as server:
                evidence = dict(getattr(server, "effective", {}))
                evidence.update(context_per_lane=server.per_lane_context, slots=config["parallel"])
                trial.update(load_s=server.load_s, effective=evidence)
                if server.per_lane_context < self.capacity:
                    raise TrialError("limit", f"实际每路容量仅 {server.per_lane_context} token")
                self._validate_effective(config, evidence, [])
                warm = time.monotonic()
                server.measure(self.scenario, 9000, warmup=True)
                trial["warmup_s"] = time.monotonic() - warm
                if self.reserve:
                    self._memory(sampler, trial)
                cpu = psutil.Process(server._process.pid) if "poll" in self.parameters and getattr(server, "_process", None) else None
                if cpu:
                    trial["idle_cpu_pct"] = cpu.cpu_percent(interval=0.15)
                gains = []
                for i, sample in enumerate(samples):
                    self._update(stage, f"{description} · 请求 {i + 1}/{len(samples)}")
                    if self._time_left() <= 0:
                        raise TrialError("budget", "已达到调优时间上限")
                    row = self._request(server, sample)
                    trial["rows"].append(row)
                    if compare:
                        gains.append(paired_gain(self.scenario, compare[i], row))
                        if (not round_no and i == 0 and self.baseline.get("pressure_tps")
                                and parent == self.base and gains[0] < -max(0.03, 2 * (self.noise or 0))):
                            self._pressure_probe(server, trial, config)
                            if trial.get("pressure_tps", float("inf")) < self.baseline["pressure_tps"] * 0.9:
                                raise TrialError("pruned", "同长实测和并发辅助测量均落后，停止追加样本")
                        if round_no and len(samples) == 3 and sum(g <= 0 for g in gains) >= 2:
                            raise TrialError("lost", "本轮已有两对未改善，无法通过复测")
                        if (not round_no and i == 0 and self.noise is not None
                                and gains[0] < -max(0.05, 2 * self.noise)
                                and self.current.get("parameter") not in
                                ("cache_type_k", "cache_type_v", "flash_attn", "no_kv_offload", "context_size")):
                            raise TrialError("pruned", f"首个等长样本落后 {-gains[0]:.1%}，不再追加样本")
                if cpu:
                    trial["load_cpu_pct"] = cpu.cpu_percent()
                self._validate_effective(config, evidence, trial["rows"])
                if reference and not round_no:
                    # 同一请求重复一次。不同提示的耗时离散不能当成系统噪声。
                    repeat = self._request(server, samples[0])
                    trial["repeat"] = repeat
                    self.noise = variation([trial["rows"][0][self.metric], repeat[self.metric]])
                    trial["exploration_cv"] = self.noise
                    self._pressure_probe(server, trial, config)
                if round_no and reference:
                    self._update(stage, "重复校准请求，估算基线波动")
                    trial["calibration"] = self._request(server, 8000)
                    self.calibration.append(trial["calibration"][self.metric])
                    if len(self.calibration) >= 2 and variation(self.calibration) > 0.10:
                        trial["extra_calibration"] = self._request(server, 8000)
                        self.calibration.append(trial["extra_calibration"][self.metric])
                if round_no and self.settings.get("text"):
                    self._update(stage, "验证你提供的样本")
                    trial["custom"] = self._request(server, 6000 + round_no * 2, self.settings["text"])
                if round_no != 2:
                    self._update(stage, f"同时验证 {self.lanes} 路，每路 {self.capacity} token")
                    begin = time.monotonic()
                    probe = server.measure(self.scenario, 7000, capacity=self.capacity)
                    trial["capacity"] = probe
                    if probe.get("verified_tokens_per_lane", 0) < self.capacity - 2:
                        raise TrialError("invalid", "容量探测未达到固定的每路要求")
                    self.capacity_s = trial["capacity_s"] = time.monotonic() - begin
                self._memory(sampler, trial)
                if self._time_left() <= 0:
                    raise TrialError("budget", "已达到调优时间上限")
                if identity != files(config):
                    raise TrialError("invalid", "测量期间模型或引擎文件发生变化")
                trial["status"] = "ok"
        except TrialError as exc:
            trial.update(status=exc.kind, reason=str(exc))
            self.last_failure = str(exc)
            self._note(f"{description} · {exc}")
        except InterruptedError:
            trial["status"] = "cancelled"
            raise
        finally:
            trial["elapsed_s"] = time.monotonic() - start
            self._record(trial)
        self._recover()
        if trial["status"] == "ok" and trial["rows"]:
            self.load_s = trial["load_s"] + trial["warmup_s"]
            self.task_s = median(row["elapsed_ms"] for row in trial["rows"]) / 1000
            if not round_no:
                self.history.costs["server"] = trial["elapsed_s"]
                metrics = summarize(trial["rows"])
                speed = metrics[self.metric]
                free = trial.get("free_mib")
                unit = "token/s" if self.metric == "tps" else "ms"
                msg = f"{description} · {speed:.2f} {unit} · 加载 {trial['load_s']:.2f} 秒"
                if free is not None:
                    msg += f" · 最少空闲 {free} MiB"
                if "load_cpu_pct" in trial:
                    msg += f" · 进程 CPU 空闲/负载 {trial['idle_cpu_pct']:.0f}%/{trial['load_cpu_pct']:.0f}%"
                if "acceptance" in metrics:
                    msg += f" · 草稿接受率 {metrics['acceptance']:.1%}"
                if self.workload["cache_test"]:
                    msg += f" · 同槽命中 {sum(r.get('same_slot_cache_n', 0) for r in trial['rows'])} token"
                    msg += f" · 重访命中 {sum(r.get('revisit_cache_n', 0) for r in trial['rows'])} token"
                    msg += f" · 恢复 {sum(r.get('ram_restores', 0) for r in trial['rows'])} 次"
                self._note(msg)
        return trial

    def _screen(self, configs):
        """只在同一参数内合并同长度辅助测量，至少保留两个值交给服务。"""
        if (not self.tools or not self.task_s or self.scenario == "chat" or self.latency or self.reserve
                or len(configs) < 3 or self.workload["cache_test"] or self.workload["workload"] != "auto"
                or any(c["parallel"] != self.lanes or c["context_size"] != self.capacity * self.lanes for c in configs)
                or self.lanes != self.base["parallel"] or self.capacity * self.lanes != self.base["context_size"]):
            return {}
        if len({key for c in configs for key in changes(configs[0], c)}) != 1:
            return {}
        parallel = self.scenario == "parallel"
        tool = "llama-batched-bench" if parallel else "llama-bench"
        row = self.baseline["rows"][0]
        if row.get("requested_prompt_n"):
            self.tools.params["bench_load"] = (row["requested_prompt_n"] // self.lanes, row["generated_n"] // self.lanes)
        groups = self.tools.screen_groups(configs, self.scenario)
        if parallel:
            groups = [[idx for group in groups for idx in group]]
        picked = {}
        for group in groups:
            count = len(group)
            if count < 3 or self.finish.is_set():
                continue
            service = self.history.costs["server"]
            direct = service * count
            key = f"{tool}-{count}"
            estimate = count * (self.load_s + 1.4 * self.task_s) if parallel else self.load_s + 0.5 + count * self.task_s
            estimate = self.history.costs.get(key, estimate) + 2 * service
            if estimate >= direct * 0.9 or estimate + self._verification_time() > self._time_left():
                self._note(f"{tool} 加上重载和复测后预计节约不足，直接实测")
                continue
            self._update("搜索参数", f"{tool} 同项初筛 {count} 档，预计节省 {direct - estimate:.1f} 秒")
            start = time.monotonic()
            if parallel:
                scores = {}
                for offset, i in enumerate(group):
                    values = self.tools.screen([configs[i]], self.scenario)
                    self._recover()
                    if 0 in values:
                        scores[offset] = values[0]
                    if self.finish.is_set():
                        break
            else:
                scores = self.tools.screen([configs[i] for i in group], self.scenario)
                self._recover()
            duration = time.monotonic() - start
            self.history.costs[key] = duration
            self._record(dict(stage="合并初筛", tool=tool, estimated_direct_s=direct, estimated_s=estimate,
                              elapsed_s=duration, configs=[performance(configs[i]) for i in group], scores=scores))
            valid = sorted(((group[i], score) for i, score in scores.items() if 0 <= i < count and score > 0),
                           key=lambda item: item[1], reverse=True)
            for rank, (idx, score) in enumerate(valid):
                # 工具只做预筛。排名接近或信息缺失的值仍须服务测量。
                picked[idx] = rank < 2 or score >= valid[0][1] * 0.95
            self._note(f"{tool} 用时 {duration:.1f} 秒，得到 {len(valid)}/{count} 组有效结果")
        return picked

    def _verify(self, target, baseline):
        include_base = baseline["status"] == "ok"
        trials = {"base": [], "target": []}
        count = 4 if self.scenario == "chat" else 3
        order = ["base", "target"] if include_base else ["target"]
        remaining = 2 * len(order)
        self.current = {}
        before_files = files(target)
        for round_no in (1, 2):
            first = 100 * round_no
            samples = list(range(first, first + count))
            for name in order:
                self._estimate(remaining)
                reference = name == "base"
                compare = trials["base"][0]["rows"] if include_base and round_no == 1 and not reference else None
                trial = self._measure(self.base if reference else target, f"第 {round_no} 轮复测", samples,
                                      round_no=round_no, reference=reference, compare=compare)
                remaining -= 1
                if trial["status"] == "lost":
                    return dict(status="keep", message="本轮已有两对未改善，提前结束复测，保留原配置。",
                                baseline=summarize(compare), early_stop=True)
                if trial["status"] != "ok":
                    return dict(status="unverified", message="复测未通过。" + self.last_failure)
                trials[name].append(trial)
            order.reverse()
        self._check()
        cv = variation(self.calibration)
        self.history.data["baseline_cv"] = cv
        if cv > 0.10:
            return dict(status="unverified", message=f"补测后基线波动仍有 {cv:.1%}，暂不推荐更改。")
        baseline_rows = [t["rows"] for t in trials["base"]]
        after = [t["rows"] for t in trials["target"]]
        result = (paired(self.scenario, baseline_rows, after, cv) if include_base
                  else {"status": "viable", "gain": None})
        result.update(baseline=summarize(sum(baseline_rows, [])), winner=summarize(sum(after, [])),
                      changes=changes(self.base, target))
        if "custom" in trials["target"][0]:
            result["custom"] = summarize([t["custom"] for t in trials["target"]])
        self.history.data["comparisons"] = [result.copy()]
        if before_files != files(target):
            raise TrialError("invalid", "复测期间模型或引擎发生变化")
        self.identified_target = dict(files=before_files, hardware=self.identified["hardware"])
        if any(k.startswith("spec_") or k in ("cache_type_k", "cache_type_v") for k in result["changes"]):
            result["quality_warning"] = "本次改动涉及缓存精度或投机解码，已测速度，回答质量尚未验证。"
        status = result["status"]
        if status == "viable":
            message = "原配置不满足要求。候选已通过两轮复测，不计算提速。"
        else:
            message = {"improved": "两轮复测均有改善。", "keep": "两轮复测未能证明稳定改善。",
                       "tradeoff": "、".join(result["costs"]) + "，请权衡后应用。"}[status]
            message += f"基线波动 {cv:.1%}，推荐门槛 {result['threshold']:.1%}。"
            self._note("两轮配对收益 " + " / ".join(f"{g:+.1%}" for g in result["rounds"]))
            if status == "keep" and self.metric == "tps":
                first = result["baseline"].get("first_ms")
                new_first = result["winner"].get("first_ms")
                if first and new_first and new_first < first * 0.90:
                    message += f"首段等待缩短 {1 - new_first / first:.1%}，可单独按等待时间调优。"
        message += f"已验证 {self.lanes} 路，每路配置容量 {self.capacity} token，探测预留 2 token。"
        if result.get("custom"):
            self._note(f"自定义样本单独复测 · {self.metric} {result['custom'][self.metric]:.2f}")
        for k, name in (("reasoning_first_ms", "首次推理输出 ms"), ("acceptance", "草稿接受率")):
            if k in result["winner"]:
                self._note(f"{name} · {result['winner'][k]:.3f}")
        result["message"] = message
        return result

    def _run(self):
        self._update("检查环境", "识别模型、设备和配套工具")
        check_environment()
        self.model = _parse_gguf(self.base["model_path"])
        self.gpus = devices()
        self.free = free_memory(self.gpus)
        self.identified = {"files": files(self.base), "hardware": hardware(self.gpus)}
        env = dict(**self.identified, version=engine_version(self.base["server_path"]),
                   free_mib=self.free, ram_mib=psutil.virtual_memory().available // 2**20,
                   architecture=self.model.architecture, quant=self.model.quant_type,
                   experts=self.model.expert_count, layers=self.model.block_count, sample_interval_s=0.35)
        safe = {k: self.settings[k] for k in ("scenario", "budget", "locks", "capacity", "latency_ms",
                "reserve_mib", "mode", "kv_precision", "time_limit_s") if k in self.settings}
        safe.update(parameters=self.parameters, workload=self.workload, custom_text=bool(self.settings.get("text")))
        safe["baseline"] = {k: self.base[k] for k in ("reasoning", "reasoning_budget", "moe_cache_fit",
                            "temp", "top_k", "top_p", "min_p", "seed", "repeat_penalty", "n_predict",
                            "ignore_eos", "cache_idle_slots", "kv_unified_preempt") if k in self.base}
        safe["baseline"].update(performance(self.base))
        if self.base.get("act_type") in ("f32", "bf16"):
            safe["baseline"]["act_type"] = self.base["act_type"]
        self.history = RunLog(self.folder, env, safe)
        self.history.data.update(events=self.events, items=self.items)
        if self.base.get("router_mode") or self.base.get("embeddings"):
            return dict(status="error", message="请选择有效的单个 GGUF 生成模型。")
        if self.capacity < 8 or self.lanes < 1 or (self.scenario == "parallel" and self.lanes < 2):
            return dict(status="none", message="每路容量最少 8 token，并发吞吐测试至少需要两路。")
        if self.reserve and self.free is None:
            return dict(status="unverified", message="当前设备无法采样空闲显存，不能确认显存余量。")
        if self.use_tools:
            from core.autotune.tools import Tools
            params = dict(self.base, moe_experts=self.model.expert_count, devices=self.identified["hardware"],
                          min_free_mib=self.reserve, free_mib=self.free)
            self.tools = Tools(params, self.cancel, self.folder, self._note)
            env["tools"] = self.tools.info
        if set(self.parameters).difference(self.settings.get("locks", ())) & {"spec_type", "spec_draft_model"}:
            from core.autotune.speculative import discovery
            self._update("投机解码", "核对本地草稿模型和引擎支持的方法")
            self.spec_methods = discovery(self.base, self.settings, self.model, self.cancel, self._note)
        self._note(f"固定每路容量 {self.capacity} token · 同时 {self.lanes} 路 · 目标 {self.metric}")
        self.baseline = self._measure(self.base, "测量基线", [0, 1, 2], reference=True)
        if self.baseline["status"] not in ("ok", "oom", "limit", "reserve"):
            return dict(status="unverified", message="无法核实原配置。" + self.last_failure)
        from core.autotune.coordinate import CoordinateSearch
        search = CoordinateSearch(self)
        target = search.run()
        self._check()
        if target is None:
            return dict(status="none", message="没有配置满足固定负载和限制。" + self.last_failure)
        if not changes(self.base, target):
            message = "本轮没有找到通过初筛的更快配置。"
            if search.stopped:
                message = search.stopped + "，未测项不计作无收益。"
            return dict(status="keep", message=message, baseline=summarize(self.baseline["rows"]))
        if self._time_left() < self._verification_time():
            return dict(status="unverified", message="剩余时间不足以完成独立复测，已保留测量明细。")
        return self._verify(target, self.baseline)

    def run(self):
        self.started = time.monotonic()
        timer = None
        if self.time_limit:
            timer = threading.Timer(self.time_limit, self._expire)
            timer.daemon = True
            timer.start()
        try:
            result = self._run()
            self._check()
            if self.identified and files(self.base) != self.identified["files"]:
                raise TrialError("invalid", "测试期间模型或引擎文件发生变化")
        except InterruptedError:
            result = dict(status="cancelled", message="已回收测试进程，启动参数保持原样。")
        except TrialError as exc:
            result = dict(status="unverified", message=str(exc))
        except (OSError, psutil.Error) as exc:
            result = dict(status="error", message=f"无法读取模型、运行工具或写入调优记录（{type(exc).__name__}）。")
        except ValueError as exc:
            result = dict(status="unverified", message=str(exc))
        finally:
            if timer is not None:
                timer.cancel()
        elapsed = time.monotonic() - self.started
        if self.expired or (self.time_limit and elapsed >= self.time_limit and result["status"] != "cancelled"):
            result = dict(status="unverified", message="达到调优时间上限，未完成的结果不可应用。")
        self._note(f"尝试 {self.tried}/{self.limit} 组新配置，共用时 {elapsed:.1f} 秒。")
        result.update(scenario=self.scenario, items=self.items, elapsed_s=elapsed, tried=self.tried, details="\n".join(self.events))
        if self.history:
            self.history.data.update(status=result["status"], result=result.copy(), elapsed_s=elapsed)
            try:
                self.history.save()
                result["history_path"] = str(self.history.path)
            except OSError:
                result["message"] += "记录未能写入磁盘。"
        return result
