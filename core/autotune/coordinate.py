"""根据上一项的实测结果调度下一项。不同起点不合并参数。"""

import time
from statistics import median

from core.autotune.search import (
    KV_TYPES, LABELS, MOE, axis_candidates, changes, display_value, legal, modified, paired_gain, performance,
    placement, priority, skip_reason, summarize,
)
from core.process_manager import ProcessSupervisor


def command(config):
    return tuple(ProcessSupervisor._build_command(config))


class CoordinateSearch:
    def __init__(self, task):
        self.task = task
        self.settings = task.settings
        self.keys = set(task.parameters) - set(task.settings.get("locks", ()))
        self.parent = task.base
        self.trial = task.baseline
        self.seen = {command(task.base): task.baseline}
        self.remaining = task.extra
        self.stopped = ""
        self.revisit = []
        self.visited = set()
        self.savings = {}
        self.memory = {}
        self.moe = None
        self.counts = dict.fromkeys(task.parameters, 0)
        self.samples = [0, 1, 2]
        self.revisited = set()

    @property
    def feasible(self):
        return self.trial["status"] == "ok"

    def _state(self):
        return placement(self.parent, self.trial.get("effective", {}), self.task.model)

    def _item(self, key, status, detail):
        self.task.items.append(dict(parameter=key, status=status, detail=detail))
        self.task._note(f"{LABELS[key]} · {status} · {detail}")

    def _stop(self):
        task = self.task
        task._check()
        if task.finish.is_set():
            self.stopped = "用户提前结束搜索"
        elif task._time_left() < task._verification_time() + task.load_s + task.task_s + task.capacity_s:
            self.stopped = "已为复测和恢复预留时间"
        return bool(self.stopped)

    def _next(self, pending):
        order = priority(self.parent, self.trial.get("effective", {}), self.task.model, self.settings, self.feasible)
        history = self.task.history.hints

        def rank(key):
            index = order.index(key)
            # 强制前提及临界放置先处理，同一优先级内参考本机历史每秒收益。
            if index < 2 or key.startswith("spec_") or key in MOE:
                return index, 0, index
            group = 2 + ((index - 2) // 3) * 3
            return group, -history.get(key, 0), index

        return min(pending, key=rank)

    def _estimate_memory(self, config):
        tools = self.task.tools
        if not tools or len(self.task.gpus) != 1:
            return None
        identity = command(config)
        if identity not in self.memory:
            self.memory[identity] = tools.memory_estimate(config)
        return self.memory[identity]

    def _candidates(self, key, parent):
        task = self.task
        opts = {}
        if key == "n_gpu_layers" and task.tools and (not self.feasible or self._state() == "partial"):
            task._update("容量估算", "按当前上下文和放置方式估算可卸载层数")
            opts["fit"] = task.tools.fit(parent)
            task._recover()
        if key == "n_gpu_layers" and opts.get("fit") is None and self.trial["status"] in ("oom", "reserve"):
            edge = self.trial.get("effective", {}).get("offloaded")
            if type(edge) is not int:
                edge = performance(parent)[key]
            if type(edge) is not int:
                edge = task.model.block_count
            # 内存不足时先向下找能跑的点，有上下界后才二分。余量差额可估计应退几层。
            deficit = task.reserve - (self.trial.get("free_mib") or 0)
            if self.trial["status"] == "reserve" and edge > 0 and task.model.file_size:
                layer_mib = task.model.file_size / 2**20 / max(1, task.model.block_count)
                opts["fit"] = max(0, min(task.model.block_count, edge - max(1, int(deficit / layer_mib) + 1)))
            else:
                opts["fit"] = max(0, edge // 2)
        if key in MOE and self.moe is None and task.tools:
            self.moe = task.tools.moe() if task.tools.moe_cost() == 0 else {}
        if key.startswith("spec_"):
            methods = task.spec_methods
            current = performance(parent)
            path = current["spec_draft_model"]
            if key == "spec_draft_model":
                match = methods.get(current["spec_type"])
                opts["drafts"] = [match] if match else []
            if key == "spec_type":
                # 将配套文件先固定在关闭状态。两次命令必须等效，才能作为方法的独立对照。
                if (not path and "spec_draft_model" in self.keys and current["spec_type"] == "none"
                        and self.settings.get("mode") != "single"):
                    paths = {file for file in methods.values() if file}
                    if len(paths) == 1:
                        path = paths.pop()
                        prepared = modified(parent, {"spec_type": "none", "spec_draft_model": path})
                        if command(prepared) == command(parent):
                            task._note(f"已核实配套草稿 {path}，关闭投机时不加载该文件")
                            parent = prepared
                        else:
                            path = None
                choices = [method for method, file in methods.items()
                           if (file and file == path) or (not file and not current["spec_draft_model"])]
                ngrams = [m for m in choices if m.startswith("ngram")]
                other = [m for m in choices if not m.startswith("ngram")]
                if task.workload["workload"] == "code" and ngrams:
                    other.insert(0, ngrams.pop(0))
                opts["methods"] = ["none", *other, *ngrams]
        return parent, axis_candidates(key, parent, self.settings, task.model, moe=self.moe, **opts)

    def _cache_changed(self, key, result):
        if not self.feasible or result["status"] != "ok" or key not in ("cache_prompt", "cache_ram"):
            return True
        fields = ("same_slot_cache_n", "revisit_cache_n") if key == "cache_prompt" else ("revisit_cache_n", "ram_restores")
        return any(old.get(field) != new.get(field) for field in fields
                   for old, new in zip(self.trial["rows"], result["rows"]))

    def _gain(self, a, b):
        if b["status"] != "ok":
            return None
        if a["status"] != "ok":
            return 0.0
        values = [paired_gain(self.task.scenario, old, new)
                  for old, new in zip(a["rows"], b["rows"], strict=True)]
        return median(values)

    def _take(self, parent, candidate, key, *, extra=False):
        task = self.task
        diff = changes(parent, candidate)
        if (set(diff) != {key} or key not in self.keys or not legal(key, candidate, self.settings)
                or not set(changes(task.base, candidate)).issubset(self.keys)):
            return None
        identity = command(candidate)
        if identity in self.seen:
            return self.seen[identity]
        if self._stop():
            return None
        if extra:
            if self.remaining == 0:
                return None
            self.remaining -= 1
        elif self.counts[key] < task.per_axis:
            self.counts[key] += 1
        else:
            return None
        task.tried += 1
        task._estimate()
        task.current.update(parameter=key, value=display_value(key, diff[key][1]), free_mib=None)
        compare = self.trial["rows"] if self.feasible and not extra else None
        for attempt in range(2):
            result = task._measure(candidate, "条件回访" if extra else "搜索参数",
                                   self.samples, compare=compare, parent=parent)
            transient = result["status"] == "timeout" or result.get("reason") == "临时服务连接中断"
            if not transient or attempt or self._stop():
                break
            task._note("临时通信失败，恢复后仅重试一次")
        self.seen[identity] = result
        return result

    def _adopt(self, config, result, key):
        state = self._state()
        old = self.parent
        self.parent, self.trial = config, result
        self.task.best = summarize(result["rows"])
        if not self.remaining:
            return
        before = self.seen.get(command(old), {}).get("effective", {}).get("offloaded")
        after = result.get("effective", {}).get("offloaded")
        if self._state() != state or before != after:
            self.revisit.extend(k for k in (*KV_TYPES, "no_kv_offload", "threads") if k in self.visited)
        elif key in (*KV_TYPES, "context_size", "no_kv_offload", "spec_type", "parallel"):
            if "n_gpu_layers" in self.visited and self._state() == "partial":
                self.revisit.append("n_gpu_layers")
        if key == "flash_attn" and "cache_type_v" in self.visited:
            self.revisit.append("cache_type_v")

    def _bridge(self, key, alt, result):
        """一个已测的慢值只有在解锁具体选项或足以跨越显存缺口时才值得追查。"""
        if not self.remaining or not self.feasible or result["status"] != "ok" or self._stop():
            return
        if key == "ubatch_size" and "batch_size" in self.keys and alt[key] < performance(self.parent)[key]:
            _, options = self._candidates("batch_size", alt)
            for config in options:
                if config["batch_size"] < performance(self.parent)[key]:
                    self._try_extra(alt, config, "batch_size", "物理批量降低后允许更小的逻辑批量")
                    break
            return
        if key == "context_size" and "parallel" in self.keys and alt[key] > self.parent[key]:
            _, options = self._candidates("parallel", alt)
            for config in options:
                if not legal("parallel", modified(self.parent, {"parallel": config["parallel"]}), self.settings):
                    self._try_extra(alt, config, "parallel", "扩容后可验证更多槽位")
                    return
        if key == "flash_attn" and "cache_type_v" in self.keys:
            if (self.trial.get("effective", {}).get("flash_attn") is not False
                    or result.get("effective", {}).get("flash_attn") is not True):
                return
            _, options = self._candidates("cache_type_v", alt)
            if options:
                self._try_extra(alt, options[0], "cache_type_v", "开启 FA 后可试量化 V")
            return
        if (key not in (*KV_TYPES, "context_size", "no_kv_offload") or self._state() != "partial"
                or "n_gpu_layers" not in self.keys):
            return
        layers = self.trial.get("effective", {}).get("offloaded")
        free = self.trial.get("free_mib")
        if not isinstance(layers, int) or free is None or layers >= self.task.model.block_count:
            return
        upgrade = {"n_gpu_layers": layers + 1}
        current = self._estimate_memory(self.parent)
        larger = self._estimate_memory(modified(self.parent, upgrade))
        smaller = self._estimate_memory(alt)
        if not current or not larger or not smaller or larger <= current or smaller >= current:
            return
        deficit = larger - current + self.task.reserve - free
        if deficit <= 0:
            return
        saving = current - smaller
        self.savings[command(self.parent), key] = (saving, alt[key])
        if saving < deficit:
            other = "cache_type_k" if key == "cache_type_v" else "cache_type_v"
            saved, value = self.savings.get((command(self.parent), other), (0, None))
            if key not in KV_TYPES or saving + saved < deficit or self.remaining < 2:
                return
            combined = modified(alt, {other: value})
            self.task._note("两项缓存节省估计可补足加层差额，先验证实际空闲显存")
            result = self._take(alt, combined, other, extra=True)
            if not result or result["status"] != "ok":
                return
            alt = combined
        if (result.get("free_mib") or 0) >= self.task.reserve + larger - current:
            self._try_extra(alt, modified(alt, upgrade), "n_gpu_layers", "释放显存后尝试多上一层")

    def _try_extra(self, start, candidate, key, why):
        self.task.current = dict(parameter=key, step=1, steps=1)
        result = self._take(start, candidate, key, extra=True)
        if result is None:
            return
        gain = self._gain(self.trial, result)
        if gain is not None and gain > (self.task.noise or 0):
            self._adopt(candidate, result, key)
            self._item(key, "回访采用", f"{why}，配对改善 {gain:+.2%}")
        else:
            self._item(key, "回访保留原值", why + "，" + result.get("reason", "未确认更快"))

    def _axis(self, key):
        task = self.task
        reason = skip_reason(key, self.parent, self.settings, task.model)
        if reason:
            self._item(key, "锁定" if key not in self.keys else "跳过", reason)
            return
        parent, options = self._candidates(key, self.parent)
        available = options
        options = options[:task.per_axis]
        if not options:
            detail = "无符合约束的新值"
            if key == "cache_type_v" and self.parent.get("flash_attn") == "off":
                detail = "量化 V 需要先启用 Flash Attention"
            elif key.startswith("spec_"):
                detail = "无可确认的配套文件或兼容方法，请检查主面板草稿设置"
            self._item(key, "跳过", detail)
            return
        if key == "context_size" and parent["parallel"] < task.lanes and "parallel" in self.keys:
            # 先固定能容纳目标路数的档位。此时不能发足够多的请求，绝不能给中间态计分。
            self.parent = options[0]
            self._item(key, "作为前提", f"先准备 {self.parent[key]} token，达到目标路数后才测速")
            return
        task.current = dict(parameter=key, step=0, steps=len(options), fixed={
            k: v for k, v in performance(parent).items() if k in task.parameters and k != key})
        task._update("搜索参数", f"固定其他参数，比较{LABELS[key]}")
        screened = task._screen(options) if self.feasible else {}
        if screened:
            # 合并批次的每个值均占预算。仅工具测过的值不能成为本轮胜者。
            for i, chosen in screened.items():
                if not chosen:
                    self.counts[key] += 1
                    task.tried += 1
                    task._note(f"{LABELS[key]}={options[i].get(key)} · 仅辅助工具初筛，未验证")
            options = [c for i, c in enumerate(options) if screened.get(i, True)]
        best = None
        tested = []
        low = high = None
        if key == "n_gpu_layers":
            n = performance(parent)[key]
            if type(n) is int and self.feasible:
                low = n
            elif self.trial["status"] in ("oom", "reserve"):
                high = self.trial.get("effective", {}).get("offloaded", n if type(n) is int else None)
        index = 0
        while options and index < task.per_axis and not self._stop():
            candidate = options.pop(0)
            index += 1
            task.current.update(step=index, steps=max(index, task.current["steps"]))
            # 同项的不同投机方法各自使用已确认的前置文件，Ngram 不能加载辅助权重。
            origin = parent
            if key == "spec_type" and not task.spec_methods.get(candidate.get(key)):
                origin = self.parent
                candidate = modified(origin, {key: candidate[key]})
            result = self._take(origin, candidate, key)
            if result is None:
                continue
            if not self._cache_changed(key, result):
                result = dict(result, status="inactive", reason="未观察到缓存命中或恢复次数变化")
                task._note(f"{LABELS[key]} · {result['reason']}")
            tested.append((candidate, result))
            gain = self._gain(self.trial, result)
            if gain is not None and (best is None or gain > best[0]):
                best = (gain, candidate, result)
                task.current.update(item_best=summarize(result["rows"])[task.metric],
                                    item_best_value=display_value(key, performance(candidate)[key]))
            if key == "n_gpu_layers" and type(candidate.get(key)) is int:
                n = candidate[key]
                if result["status"] in ("oom", "reserve"):
                    high = n if high is None else min(high, n)
                    if low is None and n > 0:
                        options.insert(0, modified(origin, {key: n // 2}))
                elif result["status"] == "ok":
                    low = n if low is None else max(low, n)
                if low is not None and high is not None and high > low + 1:
                    middle = modified(origin, {key: (low + high) // 2})
                    if command(middle) not in self.seen:
                        options.insert(0, middle)
            if key in ("batch_size", "ubatch_size") and index == 2:
                # 只有改善方向才继续向外扩展，避免依次跑完整个数值列表。
                if not best or best[0] <= (task.noise or 0):
                    break
                value = performance(origin)[key]
                step = best[1][key]
                if not screened:
                    options = [c for c in available if (c[key] - step) * (step - value) > 0
                               and command(c) not in self.seen]
        if not tested:
            self._item(key, "未测", self.stopped or "无新命令")
            return
        if best is None:
            self._item(key, "未入围", tested[-1][1].get("reason", "没有可用数据"))
            return
        gain, candidate, result = best
        unit = "token/s" if task.metric == "tps" else "ms"
        detail = f"{display_value(key, performance(candidate)[key])} · {summarize(result['rows'])[task.metric]:.2f} {unit}"
        if self.feasible:
            detail += f" · 相对本项起点 {gain:+.2%}"
        if not self.feasible or gain > (task.noise or 0):
            self._item(key, "采用为起点", detail)
            if self.feasible:
                task.items[-1]["gain"] = gain
            self._adopt(candidate, result, key)
        else:
            self._item(key, "保留原值", detail)
            if key in (*KV_TYPES, "flash_attn", "context_size", "no_kv_offload", "ubatch_size"):
                self._bridge(key, candidate, result)

    def run(self):
        pending = list(self.task.parameters)
        if self.feasible:
            self.task.best = summarize(self.trial["rows"])
        while pending and not self._stop():
            key = self._next(pending)
            pending.remove(key)
            started = time.monotonic()
            self._axis(key)
            self.task.items[-1]["elapsed_s"] = time.monotonic() - started
            self.visited.add(key)
        for key in pending:
            self._item(key, "未测", self.stopped)
        while self.remaining and self.revisit and not self._stop():
            key = self.revisit.pop(0)
            visit = (command(self.parent), key)
            if key not in self.keys or visit in self.revisited:
                continue
            self.revisited.add(visit)
            _, candidates = self._candidates(key, self.parent)
            for config in candidates:
                if command(config) not in self.seen:
                    self._try_extra(self.parent, config, key, "放置或依赖发生变化")
                    break
        return self.parent if self.feasible else None
