"""Interpreter for the built-in automation language."""

from __future__ import annotations

from ..automation.runner import FlowRunner
from .convert import compile_program
import threading
from typing import Optional

from PySide6.QtCore import QThread, Signal

from app.i18n import tr

from ..automation.runtime import Runtime
from ..automation.sink import RuntimeTarget
from ..expr import eval_numeric as eval_numeric
from .parser import Program, ScriptError, parse_script


class ScriptInterpreter:
    """Compatibility API. Scripts and canvas now use the same instruction set."""

    def __init__(self, runtime: Runtime, log=None):
        self.runtime = runtime
        self.log = log or runtime.log

    def run(self, program: Program):
        flow = compile_program(program)
        node = flow.start_node()
        loops = []
        links = {e.key(): e.dst for e in flow.edges}
        nodes = flow.node_map()
        for _ in range(500 if getattr(self.runtime, "preview", False) else 200000):
            if not node or self.runtime.stopped():
                return
            if getattr(self.runtime, "control", None) and not self.runtime.sleep(0):
                return
            try:
                port, override = FlowRunner._execute(flow, self.runtime, node, loops)
            except Exception as exc:
                raise ScriptError(tr("执行出错：{0}", exc), node.line) from exc
            node = nodes.get(override or links.get((node.id, port)))
        raise ScriptError(tr("步骤过多，已自动停止"))


class ScriptRunner(QThread):
    sig_state = Signal(bool)
    sig_log = Signal(str)
    sig_finished = Signal(str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._stop_event = threading.Event()
        self._text = ""
        self._target: Optional[RuntimeTarget] = None
        self._coord_scale = 1.0

    def start_script(self, text: str, target: RuntimeTarget, coord_scale: float = 1.0) -> bool:
        if self.isRunning():
            return False
        self._text = text
        self._target = target
        self._coord_scale = coord_scale
        self._stop_event = threading.Event()
        self.start()
        return True

    def stop(self) -> None:
        self._stop_event.set()
        if self.isRunning():
            self.wait(3000)

    def run(self) -> None:
        self.sig_state.emit(True)
        reason = tr("脚本结束")
        try:
            try:
                program = parse_script(self._text)
            except ScriptError as exc:
                reason = tr("语法错误：{0}", exc)
                return
            target = self._target
            if target is None:
                reason = tr("没有目标窗口")
                return

            def execute(item, log):
                runtime = Runtime(item, log, self._stop_event, self._coord_scale)
                if runtime.stopped():
                    return tr("目标窗口不可用")
                log(tr("脚本开始运行"))
                ScriptInterpreter(runtime).run(program)
                if self._stop_event.is_set():
                    return tr("已手动停止")
                return tr("目标窗口已关闭") if runtime.stopped() else tr("脚本结束")

            reason = target.run_each(execute, self.sig_log.emit)
        except ScriptError as exc:
            reason = tr("运行错误：{0}", exc)
        except Exception as exc:
            reason = tr("运行异常：{0}", exc)
        finally:
            self.sig_state.emit(False)
            self.sig_finished.emit(reason)
            self.sig_log.emit(tr("脚本停止：{0}", reason))
