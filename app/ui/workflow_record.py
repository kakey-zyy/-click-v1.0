"""Record an editable demonstration in the local preview, never system-wide."""

from __future__ import annotations
import time
import threading
from concurrent.futures import ThreadPoolExecutor
from PySide6.QtCore import Qt, Signal, QEvent
from PySide6.QtWidgets import (
    QDialog,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QCheckBox,
    QComboBox,
    QPlainTextEdit,
    QSplitter,
    QDialogButtonBox,
)
from app import winapi
from app.i18n import tr
from ..automation.sink import SingleSink, RuntimeTarget
from ..automation.runtime import Runtime
from ..automation.runner import FlowRunner
from ..scripting.convert import script_to_flow
from .key_picker import TOKENS
from .preview import PreviewWidget, PreviewWorker


class RecordPreview(PreviewWidget):
    action = Signal(str, float)
    recording = False
    proportional = True
    scale = 1.0
    pressed = None
    keys = None

    def __init__(self):
        super().__init__()
        self.keys = {}
        self.setFocusPolicy(Qt.StrongFocus)

    def _position(self, event):
        if not self.recording or not self.has_frame():
            return None
        p = event.position().toPoint()
        if not self._fit_metrics()[0].contains(p):
            return None
        c = self._widget_to_client(p)
        return c.x(), c.y()

    def _xy(self, x, y):
        if self.proportional:
            h, w = self.frame().shape[:2]
            return f"$width*{x / w:.7f}/$scale $height*{y / h:.7f}/$scale"
        return f"{round(x / self.scale)} {round(y / self.scale)}"

    def mousePressEvent(self, event):
        position = self._position(event)
        if not position:
            return
        self.setFocus()
        btn = {Qt.LeftButton: "left", Qt.MiddleButton: "middle", Qt.RightButton: "right"}.get(event.button())
        if not btn:
            return
        self.pressed = (btn, position, time.monotonic())
        event.accept()

    def mouseDoubleClickEvent(self, event):
        self.mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        position = self._position(event)
        pressed, self.pressed = self.pressed, None
        if not position or not pressed:
            return
        btn, start, at = pressed
        ms = min(60000, round((time.monotonic() - at) * 1000))
        if max(abs(position[i] - start[i]) for i in (0, 1)) > 3 or ms > 320:
            command = f"drag {self._xy(*start)} {self._xy(*position)} {ms} {btn}"
        else:
            command = f"click {self._xy(*position)} {btn}"
        self.add_pulse(*position)
        self.action.emit(command, at)
        event.accept()

    def wheelEvent(self, event):
        position = self._position(event)
        delta = event.angleDelta().y()
        if position and delta:
            steps = round(delta / 120) or (1 if delta > 0 else -1)
            self.action.emit(f"wheel {self._xy(*position)} {steps}", time.monotonic())
        event.accept()

    def focusOutEvent(self, event):
        self.keys.clear()
        self.pressed = None
        super().focusOutEvent(event)

    def event(self, e):
        if self.recording and e.type() in (QEvent.KeyPress, QEvent.KeyRelease):
            code = int(e.nativeVirtualKey())
            if not code and Qt.Key_A <= e.key() <= Qt.Key_Z:
                code = e.key()
            token = TOKENS.get(code)
            if (
                token
                and not e.isAutoRepeat()
                and code not in (16, 17, 18, 91, 92, 160, 161, 162, 163, 164, 165)
            ):
                if e.type() == QEvent.KeyPress:
                    labels = [
                        name
                        for key, name in (
                            (Qt.ControlModifier, "ctrl"),
                            (Qt.ShiftModifier, "shift"),
                            (Qt.AltModifier, "alt"),
                            (Qt.MetaModifier, "win"),
                        )
                        if e.modifiers() & key
                    ]
                    self.keys[code] = ("+".join(labels + [token]), time.monotonic())
                elif code in self.keys:
                    combo, at = self.keys.pop(code)
                    ms = min(60000, round((time.monotonic() - at) * 1000))
                    self.action.emit("key " + combo if ms < 240 else f"hold {combo} {ms}", at)
            e.accept()
            return True
        return super().event(e)


class RecordDialog(QDialog):
    failed = Signal(str)

    def __init__(self, target, scale, parent):
        super().__init__(parent)
        self.setWindowTitle(tr("操作录制"))
        self.resize(1100, 650)
        self.worker = None
        self.cancel = threading.Event()
        self.dispatcher = ThreadPoolExecutor(max_workers=1, thread_name_prefix="demo")
        self.backend = target.backend
        self.scale = scale
        self.targets = {s.hwnd: s for s in (target.sink.targets if target.extra_hwnds else [target.sink])}
        self.lines = []
        self.last = None
        box = QVBoxLayout(self)
        row = QHBoxLayout()
        self.combo = QComboBox()
        for hwnd in self.targets:
            self.combo.addItem(f"{hwnd:X} · {winapi.get_window_title(hwnd)}", hwnd)
        row.addWidget(self.combo, 1)
        self.timing = QCheckBox(tr("保留间隔"))
        self.timing.setChecked(True)
        self.proportional = QCheckBox(tr("按比例回放"))
        self.proportional.setChecked(True)
        self.live = QCheckBox(tr("同时发送到取样窗口"))
        for b in (self.timing, self.proportional, self.live):
            row.addWidget(b)
        box.addLayout(row)
        tip = QLabel(tr("仅记录此预览中的操作。点击画面后可录制按键，请勿输入敏感信息。"))
        tip.setWordWrap(True)
        box.addWidget(tip)
        split = QSplitter(Qt.Horizontal)
        self.preview = RecordPreview()
        self.preview.scale = scale
        self.preview.action.connect(self.record)
        split.addWidget(self.preview)
        self.code = QPlainTextEdit()
        self.code.setReadOnly(True)
        self.code.setObjectName("Code")
        split.addWidget(self.code)
        split.setSizes([800, 280])
        box.addWidget(split, 1)
        footer = QHBoxLayout()
        self.toggle = QPushButton(tr("开始录制"))
        self.toggle.setEnabled(False)
        self.toggle.setCheckable(True)
        self.toggle.toggled.connect(self._enable)
        footer.addWidget(self.toggle)
        clear = QPushButton(tr("清空"))
        clear.clicked.connect(self.clear)
        footer.addWidget(clear)
        self.status = QLabel()
        footer.addWidget(self.status, 1)
        self.failed.connect(self.status.setText)
        bb = QDialogButtonBox(QDialogButtonBox.Cancel)
        self.finish = bb.addButton(tr("生成工作流"), QDialogButtonBox.AcceptRole)
        self.finish.setEnabled(False)
        bb.rejected.connect(self.reject)
        bb.accepted.connect(self.accept)
        footer.addWidget(bb)
        box.addLayout(footer)
        for b in self.findChildren(QPushButton):
            b.setAutoDefault(False)
            b.setDefault(False)
        self.combo.currentIndexChanged.connect(self._watch)
        self._watch()

    def _watch(self):
        if self.worker:
            old, self.worker = self.worker, None
            old.frame_ready.disconnect(self._frame)
            old.error.disconnect(self._watch_error)
            old.stop()
            if not old.isRunning():
                old.deleteLater()
        self.toggle.setChecked(False)
        self.toggle.setEnabled(False)
        self.preview.clear()
        self.status.clear()
        hwnd = self.combo.currentData()
        if not self.targets[hwnd].valid() or winapi.is_minimized(hwnd):
            self.status.setText(tr("窗口已最小化，屏幕截图不可用"))
            self.toggle.setEnabled(False)
            return
        self.sink = SingleSink(hwnd)
        self.runtime = Runtime(
            RuntimeTarget(self.sink, hwnd, self.backend), self.failed.emit, self.cancel, self.scale
        )
        self.worker = PreviewWorker(hwnd, self.backend, 165, self)
        self.worker.frame_ready.connect(self._frame)
        self.worker.error.connect(self._watch_error)
        self.worker.start()

    def _watch_error(self, message):
        if self.sender() is not self.worker:
            return
        self.toggle.setChecked(False)
        self.toggle.setEnabled(False)
        self.preview.clear()
        self.status.setText(message)

    def _frame(self, image):
        if self.sender() is not self.worker or not self.worker:
            return
        if not self.sink.valid():
            self.toggle.setChecked(False)
            self.toggle.setEnabled(False)
            self.worker._stop_event.set()
            self.preview.clear()
            self.status.setText(tr("目标窗口已关闭"))
            return
        if not self.toggle.isEnabled():
            self.status.clear()
        self.preview.set_frame(image)
        self.toggle.setEnabled(True)

    def _enable(self, enabled):
        self.preview.recording = enabled
        self.preview.proportional = self.proportional.isChecked()
        self.preview.keys.clear()
        self.preview.pressed = None
        self.last = None
        self.toggle.setText(tr("暂停") if enabled else tr("开始录制"))
        for w in (self.live, self.combo, self.proportional, self.timing):
            w.setEnabled(not enabled)
        if enabled:
            self.preview.setFocus()

    def clear(self):
        self.lines.clear()
        self.last = None
        self.code.clear()
        self.finish.setEnabled(False)

    def record(self, command, at):
        if not self.preview.recording or not self.sink.valid():
            return
        if len(self.lines) > 1800:
            self.toggle.setChecked(False)
            self.status.setText(tr("工作流文件过大"))
            return
        try:
            graph = script_to_flow(command)
            node = graph.nodes[1]
        except Exception as exc:
            self.status.setText(str(exc))
            return
        if self.timing.isChecked() and self.last:
            delay = min(600000, round((at - self.last) * 1000))
            if delay > 30:
                self.lines.append(f"wait {delay}")
        self.lines.append(command)
        self.last = time.monotonic()
        self.finish.setEnabled(True)
        self.code.setPlainText("\n".join(self.lines))
        self.code.verticalScrollBar().setValue(self.code.verticalScrollBar().maximum())
        if self.live.isChecked():
            self.dispatcher.submit(self._emit, self.runtime, graph, node)

    def _emit(self, runtime, graph, node):
        if self.cancel.is_set() or not runtime.sink.valid():
            return
        try:
            FlowRunner._execute(graph, runtime, node, [])
        except Exception as exc:
            self.failed.emit(str(exc))

    def done(self, result):
        self.cancel.set()
        self.dispatcher.shutdown(wait=True, cancel_futures=True)
        for worker in self.findChildren(PreviewWorker):
            worker.stop()
            if worker.isRunning():
                worker.setParent(self.parent())
                worker.finished.connect(worker.deleteLater)
        super().done(result)
