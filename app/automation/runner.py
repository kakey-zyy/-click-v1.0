"""Flow graph executor running in a background thread."""

from __future__ import annotations

import copy
from dataclasses import replace
from concurrent.futures import ThreadPoolExecutor
import random
import threading
import time
from typing import Optional

from PySide6.QtCore import QObject, Signal

from app.i18n import tr

from ..expr import eval_numeric, expand_dollars, format_number
from .flow import Flow, FlowNode
from .control import RunControl
from .runtime import Runtime
from .sink import RuntimeTarget, PreviewSink


class FlowRunner(QObject):
    sig_state = Signal(bool)
    sig_log = Signal(str)
    sig_node = Signal(str, str)  # node id, state: run | ok | error
    sig_finished = Signal(str)
    sig_paused = Signal(bool)
    sig_trace = Signal(str, str, int, int, dict)  # workflow id, node id, line, target, snapshot

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()
        self._flow: Optional[Flow] = None
        self._target: Optional[RuntimeTarget] = None
        self._coord_scale = 1.0
        self._slots = {}
        self.control = RunControl(self.sig_paused.emit)

    def is_running(self) -> bool:
        thread = self._thread
        return thread is not None and thread.is_alive()

    def start(
        self,
        flow: Flow,
        target: RuntimeTarget,
        coord_scale: float = 1.0,
        *,
        slots=None,
        paused=False,
        preview=False,
    ) -> bool:
        if self.is_running():
            return False
        if flow.start_node() is None:
            self.sig_log.emit(tr("流程没有开始节点"))
            return False
        self.control = RunControl(self.sig_paused.emit, paused)
        self._slots = copy.deepcopy(slots or {})
        self._preview = preview
        self._flow = copy.deepcopy(flow)
        self._target = target
        self._coord_scale = coord_scale
        self._stop_event = threading.Event()
        thread = threading.Thread(target=self._run, name="flow-runner", daemon=True)
        self._thread = thread
        thread.start()
        return True

    def stop(self) -> None:
        self._stop_event.set()
        self.control.wake()
        thread = self._thread
        if thread is not None and thread.is_alive() and threading.current_thread() is not thread:
            thread.join(timeout=3.0)

    # ------------------------------------------------------------------ run
    def _run(self) -> None:
        flow = self._flow
        target = self._target
        if flow is None or target is None:
            return
        self.sig_state.emit(True)
        reason = tr("流程结束")
        try:
            reason = target.run_each(self._run_one, self.sig_log.emit)
        except Exception as exc:
            reason = str(exc)
        finally:
            self.sig_state.emit(False)
            self.sig_finished.emit(reason)
            self.sig_log.emit(tr("流程停止：{0}", reason))
            self._thread = None

    def _run_one(self, target, log):
        flow, delay = self._slots.get(target.hwnd, (self._flow, 0))
        if self._preview:
            target = replace(target, sink=PreviewSink(log))
        runtime = Runtime(
            target,
            log=log,
            stop_event=self._stop_event,
            coord_scale=self._coord_scale,
        )
        runtime.control = self.control
        if delay and not runtime.sleep(delay):
            return tr("已手动停止")
        log(tr("流程「{0}」开始运行", flow.name))
        last_trace = 0
        nodes = flow.node_map()
        links = {e.key(): e.dst for e in flow.edges}
        loops: list[dict] = []
        node: Optional[FlowNode] = flow.start_node()
        steps = 0
        reason = tr("流程结束")
        try:
            while node is not None and not self._stop_event.is_set():
                steps += 1
                if self._preview and steps > 500:
                    reason = tr("预演已达 500 步上限")
                    break
                if steps > 200000:
                    reason = tr("步骤过多，已自动停止")
                    break
                if runtime.stopped():
                    reason = tr("目标窗口已关闭")
                    break
                if node.breakpoint or self.control.paused:
                    self.sig_trace.emit(flow.id, node.id, node.line, target.index, dict(runtime.variables))
                if node.type != "start" and not self.control.before(runtime, node.breakpoint):
                    break
                if self._preview:
                    log(f"{steps}  ·  {tr(node.definition.title)}")
                self.sig_node.emit(node.id, "run")
                try:
                    port, override = self._execute(flow, runtime, node, loops)
                except Exception as exc:
                    self.sig_node.emit(node.id, "error")
                    reason = tr("节点「{0}」出错：{1}", tr(node.definition.title), exc)
                    if node.line:
                        reason = tr("第 {0} 行：{1}", node.line, reason)
                    self.sig_trace.emit(flow.id, node.id, node.line, target.index, dict(runtime.variables))
                    break
                self.sig_node.emit(node.id, "ok")
                now = time.monotonic()
                if now - last_trace > 0.09 or self.control.paused or not port or (node.id, port) not in links:
                    self.sig_trace.emit(flow.id, node.id, node.line, target.index, dict(runtime.variables))
                    last_trace = now
                if port is None and override is None:
                    node = None
                    reason = tr("遇到停止节点")
                    break
                if override is not None:
                    node = nodes.get(override)
                else:
                    node = nodes.get(links.get((node.id, port)))
                    if node is None:
                        reason = tr("流程执行完毕")
                time.sleep(0.002)
        except Exception as exc:
            return str(exc)
        return tr("已手动停止") if self._stop_event.is_set() else reason

    @staticmethod
    def _execute(
        flow: Flow,
        runtime: Runtime,
        node: FlowNode,
        loops: list[dict],
    ) -> tuple[Optional[str], Optional[str]]:
        params = node.params
        node_type = node.type

        if node_type != "condition":
            runtime.variables["last_ok"] = "1"
        if node_type in ("start", "note"):
            return "out", None

        def number(key, default=0):
            return _int(runtime, params.get(key, default), default)

        if node_type in ("move", "wheel", "drag"):
            success = runtime.pointer(
                node_type,
                number("x"),
                number("y"),
                number("x2"),
                number("y2"),
                params.get("button", "left"),
                number("delta") if node_type == "wheel" else number("ms"),
                params.get("relative", False),
            )
            if not success:
                runtime.variables["last_ok"] = "0"
            return "out", None
        if node_type == "pixel":
            runtime.variables[params["name"].lstrip("$")] = runtime.pixel(number("x"), number("y"))
            return "out", None
        if node_type == "find_color":
            found = runtime.color(
                str(params["color"]),
                number("tolerance"),
                _rect(params.get("region"), runtime),
                number("timeout"),
                number("interval", 200),
            )
            return ("success" if found else "fail"), None
        if node_type == "detect":
            found = runtime.detect(params, _rect(params.get("region"), runtime))
            return ("success" if found else "fail"), None
        if node_type == "ocr":
            found = runtime.recognize(
                _rect(params.get("region"), runtime),
                expand_dollars(params.get("text", ""), runtime.variables),
                params.get("name", "ocr").lstrip("$"),
                params.get("language", ""),
            )
            return ("success" if found else "fail"), None
        if node_type == "region_change":
            found = runtime.region_change(
                _rect(params.get("region"), runtime),
                params["mode"],
                _num(runtime, params["threshold"]),
                number("timeout"),
                number("interval", 200),
                number("still"),
                params["name"].lstrip("$"),
            )
            return ("success" if found else "fail"), None
        if node_type == "subflow":
            _subflow(runtime, params)
            return "out", None
        if node_type == "wait_find":
            found = runtime.wait_find(
                str(params.get("template", "")),
                _int(runtime, params.get("timeout", 5000)),
                _int(runtime, params.get("interval", 200)),
                _num(runtime, params.get("threshold", 0.85)),
                bool(params.get("grayscale", True)),
                _rect(params.get("region"), runtime),
            )
            return ("success" if found else "fail"), None

        if node_type == "random":
            a, b = sorted((_int(runtime, params.get("min", 0)), _int(runtime, params.get("max", 100))))
            runtime.variables[str(params.get("name", "n")).strip().lstrip("$")] = str(random.randint(a, b))
            return "out", None

        if node_type == "find":
            found = runtime.find(
                str(params.get("template", "")),
                _num(runtime, params.get("threshold", 0.85), 0.85),
                bool(params.get("grayscale", True)),
                _rect(params.get("region"), runtime),
            )
            if found and runtime.last_match:
                runtime.log(tr("识别到目标 @ {0}, {1}", runtime.last_match[0], runtime.last_match[1]))
            else:
                runtime.log_limited("find", tr("未识别到目标"), 5.0)
            return ("success" if found else "fail"), None

        if node_type == "click":
            target_kind = str(params.get("target", "point"))
            button = str(params.get("button", "left"))
            jitter = _int(runtime, params.get("jitter", 0))
            count = max(1, _int(runtime, params.get("count", 1), 1))
            interval = max(20, _int(runtime, params.get("interval", 150), 150))
            for index in range(count):
                if runtime.stopped():
                    break
                if target_kind == "match":
                    ok = runtime.click_match(
                        _int(runtime, params.get("offset_x", 0)),
                        _int(runtime, params.get("offset_y", 0)),
                        button,
                        jitter,
                    )
                elif target_kind == "area":
                    region = _rect(params.get("region"), runtime)
                    if not region:
                        raise ValueError(tr("区域宽高必须大于零"))
                    ok = runtime.area_click(region, button, jitter)
                else:
                    ok = runtime.click(
                        _int(runtime, params.get("x", 0)),
                        _int(runtime, params.get("y", 0)),
                        button,
                        jitter,
                    )
                if not ok:
                    runtime.variables["last_ok"] = "0"
                if not ok and target_kind == "match":
                    break
                if index < count - 1 and not runtime.sleep(interval):
                    break
            return "out", None

        if node_type == "key":
            combo = str(params.get("combo", ""))
            mode = str(params.get("mode", "tap"))
            hold_ms = _int(runtime, params.get("hold_ms", 500), 500)
            count = max(1, _int(runtime, params.get("count", 1), 1))
            interval = max(20, _int(runtime, params.get("interval", 120), 120))
            for index in range(count):
                if runtime.stopped():
                    break
                if not runtime.key(combo, mode, hold_ms):
                    runtime.variables["last_ok"] = "0"
                if index < count - 1 and not runtime.sleep(interval):
                    break
            return "out", None

        if node_type == "type":
            text = expand_dollars(runtime.interpolate(str(params.get("text", ""))), runtime.variables)
            interval = number("interval")
            if interval > 0:
                for index, char in enumerate(text):
                    if index and not runtime.sleep(interval):
                        break
                    if not runtime.text(char):
                        runtime.variables["last_ok"] = "0"
                        break
            elif not runtime.text(text):
                runtime.variables["last_ok"] = "0"
            return "out", None

        if node_type == "wait":
            runtime.sleep(_int(runtime, params.get("ms", 0)), _int(runtime, params.get("jitter", 0)))
            return "out", None

        if node_type == "loop":
            count = _int(runtime, params.get("count", 0))
            if count < 0:
                raise ValueError(tr("参数超出范围：{0}", tr("次数")))
            body = flow.next_id(node.id, "body")
            done = flow.next_id(node.id, "done")
            if body is None:
                return None, done
            if len(loops) >= 128:
                raise ValueError(tr("嵌套层级过多"))
            loops.append(
                {
                    "remaining": -1 if count <= 0 else count - 1,
                    "body": body,
                    "done": done,
                    "interval": max(0, _int(runtime, params.get("interval", 0))),
                }
            )
            return "body", None

        if node_type == "end_loop":
            if not loops:
                runtime.log(tr("循环结束节点没有对应的循环，已忽略"))
                return "in", None
            frame = loops[-1]
            remaining = int(frame["remaining"])
            if remaining == -1 or remaining > 0:
                if remaining > 0:
                    frame["remaining"] = remaining - 1
                interval = int(frame.get("interval", 0))
                if interval > 0:
                    runtime.sleep(interval)
                return None, str(frame["body"])
            loops.pop()
            return None, frame["done"]

        if node_type == "break_loop":
            if loops:
                frame = loops.pop()
                if not flow.next_id(node.id, "out"):
                    return None, frame["done"]
            return "out", None

        if node_type == "condition":
            result = FlowRunner._condition(runtime, params)
            return ("true" if result else "false"), None

        if node_type == "set_var":
            name = str(params.get("name", "x")).strip().lstrip("$") or "x"
            expression = str(params.get("value", ""))
            number = eval_numeric(expression, runtime.variables)
            if number is not None:
                runtime.variables[name] = format_number(number)
            else:
                runtime.variables[name] = expand_dollars(runtime.interpolate(expression), runtime.variables)
            return "out", None

        if node_type == "log":
            runtime.log(
                expand_dollars(runtime.interpolate(str(params.get("message", ""))), runtime.variables)
            )
            return "out", None

        if node_type == "stop":
            return None, None

        return "out", None

    @staticmethod
    def _condition(runtime: Runtime, params: dict) -> bool:
        kind = str(params.get("kind", "found"))
        if kind == "found":
            return runtime.last_match is not None
        if kind == "not_found":
            return runtime.last_match is None
        if kind == "chance":
            return random.random() * 100 < max(0, min(100, _num(runtime, params.get("percent", 50))))
        name = str(params.get("var", "x")).lstrip("$")
        if kind == "counter":
            value = int(runtime.get_number(runtime.variables.get(name, "0"))) + 1
            reached = value >= max(1, _int(runtime, params.get("value", 5)))
            runtime.variables[name] = "0" if reached and params.get("reset", True) else str(value)
            return reached
        op = str(params.get("op", ">"))
        left_raw = runtime.variables.get(name, "0")
        right_raw = expand_dollars(runtime.interpolate(str(params.get("value", "0"))), runtime.variables)
        if op == "contains":
            return str(right_raw) in str(left_raw)
        if kind == "clock":
            hour, minute = map(int, right_raw.split(":"))
            now = time.localtime()
            left_raw = str(now.tm_hour * 60 + now.tm_min)
            right_raw = str(hour * 60 + minute)
        left_number = eval_numeric(left_raw, runtime.variables)
        right_number = eval_numeric(right_raw, runtime.variables)
        if left_number is None or right_number is None:
            left, right = str(left_raw), str(right_raw)
            if op == "==":
                return left == right
            if op == "!=":
                return left != right
            return False
        left, right = left_number, right_number
        if op == ">":
            return left > right
        if op == ">=":
            return left >= right
        if op == "==":
            return abs(left - right) < 1e-9
        if op == "!=":
            return abs(left - right) >= 1e-9
        if op == "<":
            return left < right
        if op == "<=":
            return left <= right
        return False


def _num(runtime: Runtime, value, default: float = 0.0) -> float:
    if isinstance(value, (int, float)):
        return float(value)
    text = runtime.interpolate(str(value if value is not None else ""))
    number = eval_numeric(text, runtime.variables)
    if number is not None:
        return number
    raise ValueError(tr("无法计算表达式：{0}", text))


def _int(runtime: Runtime, value, default: int = 0) -> int:
    return int(round(_num(runtime, value, default)))


def _rect(value, runtime=None) -> Optional[dict]:
    if isinstance(value, dict):
        return value
    if isinstance(value, (list, tuple)) and len(value) == 4:
        x, y, w, h = (_int(runtime, v) if runtime else int(v) for v in value)
        if w > 0 and h > 0:
            return {"x": x, "y": y, "w": w, "h": h}
    return None


def _subflow(runtime, params):
    from ..scripting.interpreter import ScriptInterpreter
    from ..scripting.parser import parse_script

    depth = getattr(runtime, "depth", 0)
    if depth >= 8:
        raise ValueError(tr("嵌套层级过多"))
    first = parse_script(params["source"])
    if not params.get("parallel"):
        runtime.depth = depth + 1
        try:
            ScriptInterpreter(runtime).run(first)
        finally:
            runtime.depth = depth
        return
    if getattr(runtime, "in_parallel", False):
        raise ValueError(tr("并行分支内不能再次并行"))
    if getattr(runtime.sink, "click_mode", "background") != "background":
        raise ValueError(tr("并行分支需要后台模式"))
    programs = [first, parse_script(params["second"])]
    failed = threading.Event()

    def branch(item):
        idx, program = item
        child = copy.copy(runtime)
        child.in_parallel = True
        child.depth = depth + 1
        child.variables = dict(runtime.variables, branch=str(idx))
        child._templates = {}
        child._capture = None
        child.detector = None
        child._log_times = {}
        child.log_cb = lambda msg: runtime.log(f"[{idx}] {msg}")
        child.branch_stop = failed
        try:
            ScriptInterpreter(child).run(program)
        except Exception:
            failed.set()
            raise

    with ThreadPoolExecutor(max_workers=2, thread_name_prefix="branch") as pool:
        list(pool.map(branch, enumerate(programs, 1)))
