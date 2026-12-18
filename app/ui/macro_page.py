"""Macro editor and player: hotkey-triggered key/click sequences."""

from __future__ import annotations

import copy
import threading
import time
from datetime import datetime
from typing import Callable, Optional

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QAbstractSpinBox,
    QCheckBox,
    QComboBox,
    QDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from app.i18n import tr

from ..automation.runtime import Runtime
from ..automation.sink import RuntimeTarget
from ..keycodes import parse_combo
from ..workspace import Macro, MacroAction, new_id

TargetProvider = Callable[[], tuple[Optional[RuntimeTarget], float, str]]


class ActionListWidget(QListWidget):
    reordered = Signal()

    def dropEvent(self, event) -> None:
        super().dropEvent(event)
        self.reordered.emit()


class MacroPlayer(QThread):
    sig_state = Signal(bool)
    sig_log = Signal(str)
    sig_finished = Signal(str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._stop_event = threading.Event()
        self._actions: list[MacroAction] = []
        self._target: Optional[RuntimeTarget] = None
        self._coord_scale = 1.0
        self._name = tr("宏")
        self._loop = False
        self._interval_ms = 500

    def start_macro(
        self,
        macro: Macro,
        target: RuntimeTarget,
        coord_scale: float,
        loop: bool,
    ) -> bool:
        if self.isRunning():
            return False
        self._actions = copy.deepcopy(macro.actions)
        self._target = target
        self._coord_scale = coord_scale
        self._name = macro.name
        self._loop = loop
        self._interval_ms = max(20, macro.interval_ms)
        self._stop_event = threading.Event()
        self.start()
        return True

    def stop(self) -> None:
        self._stop_event.set()
        if self.isRunning():
            self.wait(2000)

    def run(self) -> None:
        self.sig_state.emit(True)
        try:
            reason = self._target.run_each(self._run_one, self.sig_log.emit)
        except Exception as exc:
            reason = str(exc)
        finally:
            self.sig_state.emit(False)
        self.sig_log.emit(reason)
        self.sig_finished.emit(reason)

    def _run_one(self, target, log):
        runtime = Runtime(
            target,
            log=log,
            stop_event=self._stop_event,
            coord_scale=self._coord_scale,
        )
        reason = tr("宏执行完毕")
        try:
            log(tr("宏「{0}」开始", self._name))
            rounds = 0
            while not runtime.stopped():
                for action in self._actions:
                    if runtime.stopped():
                        break
                    self._execute(runtime, action)
                rounds += 1
                if not self._loop:
                    reason = tr("宏「{0}」执行完毕", self._name)
                    break
                if rounds > 1_000_000:
                    reason = tr("宏循环次数过多，已停止")
                    break
                if not runtime.sleep(self._interval_ms):
                    break
            if self._stop_event.is_set():
                reason = tr("宏「{0}」已停止", self._name)
        except Exception as exc:
            reason = tr("宏运行出错：{0}", exc)
        return reason

    @staticmethod
    def _execute(runtime: Runtime, action: MacroAction) -> None:
        params = action.params
        if action.type == "key":
            runtime.key(str(params.get("combo", "")), "tap")
        elif action.type == "hold":
            runtime.key(str(params.get("combo", "")), "hold", int(params.get("ms", 500) or 500))
        elif action.type == "wait":
            runtime.sleep(int(params.get("ms", 500) or 0))
        elif action.type == "type":
            runtime.text(str(params.get("text", "")))
        elif action.type == "click":
            runtime.click(int(params.get("x", 0) or 0), int(params.get("y", 0) or 0), "left")
        elif action.type == "log":
            runtime.log(str(params.get("message", "")))


class HotkeyCaptureDialog(QDialog):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("录制触发键"))
        self.setModal(True)
        self.setMinimumSize(420, 130)
        self.result_combo = ""
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 16)
        self.label = QLabel(tr("请按下要绑定的按键组合（Esc 取消）"))
        self.label.setAlignment(Qt.AlignCenter)
        layout.addWidget(self.label)
        hint = QLabel(tr("支持 ctrl/alt/shift/win 组合与 F1–F24"))
        hint.setProperty("role", "hint")
        hint.setAlignment(Qt.AlignCenter)
        layout.addWidget(hint)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.grabKeyboard()

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key_Escape:
            self.releaseKeyboard()
            self.reject()
            return
        mods = []
        if event.modifiers() & Qt.ControlModifier:
            mods.append("ctrl")
        if event.modifiers() & Qt.AltModifier:
            mods.append("alt")
        if event.modifiers() & Qt.ShiftModifier:
            mods.append("shift")
        if event.modifiers() & Qt.MetaModifier:
            mods.append("win")
        token = _qt_key_token(event.key())
        if not token:
            self.label.setText(tr("这个键不支持，请换一个"))
            return
        if token in ("ctrl", "alt", "shift", "win"):
            return
        self.result_combo = "+".join(mods + [token])
        self.releaseKeyboard()
        self.accept()


def _qt_key_token(key: int) -> str:
    if Qt.Key_A <= key <= Qt.Key_Z:
        return chr(key).lower()
    if Qt.Key_0 <= key <= Qt.Key_9:
        return chr(key)
    if Qt.Key_F1 <= key <= Qt.Key_F24:
        return f"f{key - Qt.Key_F1 + 1}"
    mapping = {
        Qt.Key_Space: "space",
        Qt.Key_Return: "enter",
        Qt.Key_Enter: "enter",
        Qt.Key_Tab: "tab",
        Qt.Key_Backspace: "backspace",
        Qt.Key_Delete: "delete",
        Qt.Key_Insert: "insert",
        Qt.Key_Home: "home",
        Qt.Key_End: "end",
        Qt.Key_PageUp: "pageup",
        Qt.Key_PageDown: "pagedown",
        Qt.Key_Up: "up",
        Qt.Key_Down: "down",
        Qt.Key_Left: "left",
        Qt.Key_Right: "right",
        Qt.Key_Control: "ctrl",
        Qt.Key_Alt: "alt",
        Qt.Key_Shift: "shift",
        Qt.Key_Meta: "win",
        Qt.Key_Minus: "-",
        Qt.Key_Equal: "=",
        Qt.Key_BracketLeft: "[",
        Qt.Key_BracketRight: "]",
        Qt.Key_Backslash: "\\",
        Qt.Key_Semicolon: ";",
        Qt.Key_Apostrophe: "'",
        Qt.Key_Comma: ",",
        Qt.Key_Period: ".",
        Qt.Key_Slash: "/",
        Qt.Key_QuoteLeft: "`",
    }
    return mapping.get(key, "")


class ActionDialog(QDialog):
    TYPES = (
        ("key", "按键"),
        ("hold", "长按"),
        ("wait", "等待"),
        ("type", "输入文本"),
        ("click", "点击坐标"),
        ("log", "日志"),
    )

    def __init__(self, parent=None, action: Optional[MacroAction] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("编辑宏动作") if action else tr("添加宏动作"))
        self.setModal(True)
        self.setMinimumWidth(380)
        self._result: Optional[MacroAction] = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(10)

        form = QFormLayout()
        form.setHorizontalSpacing(10)
        form.setVerticalSpacing(9)
        self.type_combo = QComboBox()
        for key, label in self.TYPES:
            self.type_combo.addItem(tr(label), key)
        if action:
            index = self.type_combo.findData(action.type)
            self.type_combo.setCurrentIndex(max(0, index))
        form.addRow(self._label(tr("类型")), self.type_combo)
        layout.addLayout(form)

        self.stack = QWidget()
        self.stack_layout = QVBoxLayout(self.stack)
        self.stack_layout.setContentsMargins(0, 0, 0, 0)
        self.stack_layout.setSpacing(8)
        layout.addWidget(self.stack)
        self._fields: dict[str, QWidget] = {}
        self._build_fields(self.type_combo.currentData())
        self.type_combo.currentIndexChanged.connect(
            lambda _i: self._build_fields(self.type_combo.currentData())
        )
        if action:
            self._load(action)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        cancel = QPushButton(tr("取消"))
        cancel.clicked.connect(self.reject)
        ok = QPushButton(tr("确定"))
        ok.setProperty("role", "primary")
        ok.clicked.connect(self._accept)
        buttons.addWidget(cancel)
        buttons.addWidget(ok)
        layout.addLayout(buttons)

    @staticmethod
    def _label(text: str) -> QLabel:
        label = QLabel(text)
        label.setProperty("role", "muted")
        return label

    def _clear_fields(self) -> None:
        while self.stack_layout.count():
            item = self.stack_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self._fields.clear()

    def _build_fields(self, action_type: str) -> None:
        self._clear_fields()
        form = QFormLayout()
        form.setHorizontalSpacing(10)
        form.setVerticalSpacing(8)
        if action_type in ("key", "hold"):
            combo = QLineEdit()
            combo.setPlaceholderText(tr("例如 f、space、ctrl+shift+s"))
            form.addRow(self._label(tr("按键")), combo)
            self._fields["combo"] = combo
            if action_type == "hold":
                ms = QSpinBox()
                ms.setRange(20, 600000)
                ms.setValue(500)
                ms.setSuffix(" ms")
                ms.setButtonSymbols(QAbstractSpinBox.NoButtons)
                form.addRow(self._label(tr("长按")), ms)
                self._fields["ms"] = ms
        elif action_type == "wait":
            ms = QSpinBox()
            ms.setRange(0, 600000)
            ms.setValue(300)
            ms.setSuffix(" ms")
            ms.setButtonSymbols(QAbstractSpinBox.NoButtons)
            form.addRow(self._label(tr("等待")), ms)
            self._fields["ms"] = ms
        elif action_type == "type":
            text = QLineEdit()
            form.addRow(self._label(tr("文本")), text)
            self._fields["text"] = text
        elif action_type == "click":
            x = QSpinBox()
            x.setRange(0, 20000)
            x.setButtonSymbols(QAbstractSpinBox.NoButtons)
            y = QSpinBox()
            y.setRange(0, 20000)
            y.setButtonSymbols(QAbstractSpinBox.NoButtons)
            row = QWidget()
            row_layout = QHBoxLayout(row)
            row_layout.setContentsMargins(0, 0, 0, 0)
            row_layout.addWidget(x)
            row_layout.addWidget(y)
            form.addRow(self._label(tr("坐标 X / Y")), row)
            self._fields["x"] = x
            self._fields["y"] = y
        elif action_type == "log":
            message = QLineEdit()
            form.addRow(self._label(tr("内容")), message)
            self._fields["message"] = message
        self.stack_layout.addLayout(form)

    def _load(self, action: MacroAction) -> None:
        params = action.params
        for key, widget in self._fields.items():
            value = params.get(key)
            if isinstance(widget, QLineEdit):
                widget.setText(str(value if value is not None else ""))
            elif isinstance(widget, QSpinBox):
                try:
                    widget.setValue(int(value))
                except (TypeError, ValueError):
                    pass

    def _accept(self) -> None:
        action_type = self.type_combo.currentData()
        params: dict = {}
        for key, widget in self._fields.items():
            if isinstance(widget, QLineEdit):
                params[key] = widget.text().strip()
            elif isinstance(widget, QSpinBox):
                params[key] = widget.value()
        if action_type in ("key", "hold") and not params.get("combo"):
            QMessageBox.warning(self, tr("宏动作"), tr("请填写按键。"))
            return
        if action_type in ("key", "hold") and parse_combo(params.get("combo", "")) is None:
            QMessageBox.warning(self, tr("宏动作"), tr("按键格式无法识别，例如 f、space、ctrl+s。"))
            return
        self._result = MacroAction(action_type, params)
        self.accept()

    def result_action(self) -> Optional[MacroAction]:
        return self._result


class MacroPage(QWidget):
    changed = Signal()
    log = Signal(str)

    def __init__(self, workspace, target_provider: TargetProvider, parent=None) -> None:
        super().__init__(parent)
        self.workspace = workspace
        self._provider = target_provider
        self._loading = False
        self._current_id: Optional[str] = None
        self._players: dict[str, MacroPlayer] = {}
        self._last_run: dict[str, float] = {}
        self._build_ui()
        self._wire()
        self.refresh_list()

    # ------------------------------------------------------------------ build
    def _build_ui(self) -> None:
        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(10)

        left = QFrame()
        left.setObjectName("SidePanel")
        left.setFixedWidth(280)
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(8, 10, 8, 8)
        left_layout.setSpacing(6)
        title = QLabel(tr("宏列表"))
        title.setProperty("role", "cardTitle")
        left_layout.addWidget(title)
        hint = QLabel(tr("勾选启用；触发的按键不能与启动/停止热键重复"))
        hint.setProperty("role", "hint")
        hint.setWordWrap(True)
        left_layout.addWidget(hint)
        self.macro_list = QListWidget()
        left_layout.addWidget(self.macro_list, 1)
        buttons = QHBoxLayout()
        buttons.setSpacing(6)
        self.add_btn = QPushButton(tr("+ 新建"))
        self.dup_btn = QPushButton(tr("复制"))
        self.del_btn = QPushButton(tr("删除"))
        for button in (self.dup_btn, self.del_btn):
            button.setProperty("role", "ghost")
        buttons.addWidget(self.add_btn, 1)
        buttons.addWidget(self.dup_btn)
        buttons.addWidget(self.del_btn)
        left_layout.addLayout(buttons)
        self.list_view = left
        layout.addWidget(left)

        right = QVBoxLayout()
        right.setSpacing(8)
        header = QHBoxLayout()
        self.title_label = QLabel(tr("宏设置"))
        self.title_label.setProperty("role", "cardTitle")
        header.addWidget(self.title_label)
        header.addStretch(1)
        self.test_btn = QPushButton(tr("测试运行"))
        self.test_btn.setProperty("role", "ghost")
        header.addWidget(self.test_btn)
        right.addLayout(header)

        from .ornaments import Panel

        card = Panel()
        card.setObjectName("Card")
        form = QFormLayout(card)
        form.setContentsMargins(14, 12, 14, 14)
        form.setHorizontalSpacing(10)
        form.setVerticalSpacing(9)
        form.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)

        self.name_edit = QLineEdit()
        form.addRow(self._label(tr("名称")), self.name_edit)

        trigger_row = QWidget()
        trigger_layout = QHBoxLayout(trigger_row)
        trigger_layout.setContentsMargins(0, 0, 0, 0)
        trigger_layout.setSpacing(6)
        self.trigger_edit = QLineEdit()
        self.trigger_edit.setPlaceholderText("f6 / ctrl+alt+s / mouse4")
        self.capture_btn = QPushButton(tr("录制"))
        trigger_layout.addWidget(self.trigger_edit, 1)
        trigger_layout.addWidget(self.capture_btn)
        form.addRow(self._label(tr("触发")), trigger_row)

        self.enabled_check = QCheckBox(tr("启用该宏"))
        form.addRow(self.enabled_check)

        self.mode_combo = QComboBox()
        self.mode_combo.addItem(tr("触发一次"), "once")
        self.mode_combo.addItem(tr("开关循环"), "toggle")
        form.addRow(self._label(tr("模式")), self.mode_combo)

        self.interval_spin = QSpinBox()
        self.interval_spin.setRange(20, 600000)
        self.interval_spin.setValue(500)
        self.interval_spin.setSuffix(" ms")
        self.interval_spin.setButtonSymbols(QAbstractSpinBox.NoButtons)
        form.addRow(self._label(tr("循环间隔")), self.interval_spin)

        self.cooldown_spin = QSpinBox()
        self.cooldown_spin.setRange(0, 600000)
        self.cooldown_spin.setValue(200)
        self.cooldown_spin.setSuffix(" ms")
        self.cooldown_spin.setButtonSymbols(QAbstractSpinBox.NoButtons)
        form.addRow(self._label(tr("冷却时间")), self.cooldown_spin)
        right.addWidget(card)

        actions_header = QHBoxLayout()
        actions_title = QLabel(tr("动作序列"))
        actions_title.setProperty("role", "cardTitle")
        actions_header.addWidget(actions_title)
        actions_header.addStretch(1)
        self.action_add_btn = QPushButton(tr("+ 添加动作"))
        self.action_edit_btn = QPushButton(tr("编辑"))
        self.action_up_btn = QPushButton(tr("上移"))
        self.action_down_btn = QPushButton(tr("下移"))
        self.action_del_btn = QPushButton(tr("删除"))
        for button in (self.action_edit_btn, self.action_up_btn, self.action_down_btn, self.action_del_btn):
            button.setProperty("role", "ghost")
        actions_header.addWidget(self.action_add_btn)
        actions_header.addWidget(self.action_edit_btn)
        actions_header.addWidget(self.action_up_btn)
        actions_header.addWidget(self.action_down_btn)
        actions_header.addWidget(self.action_del_btn)
        right.addLayout(actions_header)

        self.action_list = ActionListWidget()
        self.action_list.setDragDropMode(QAbstractItemView.InternalMove)
        self.action_list.setDefaultDropAction(Qt.MoveAction)
        self.action_list.setMinimumHeight(70)
        right.addWidget(self.action_list, 1)
        self.status_label = QLabel(tr("双击动作行可编辑，拖动可排序"))
        self.status_label.setProperty("role", "hint")
        right.addWidget(self.status_label)

        self.log_console = QPlainTextEdit()
        self.log_console.setObjectName("Log")
        self.log_console.setReadOnly(True)
        self.log_console.setMaximumBlockCount(200)
        self.log_console.setMinimumHeight(48)
        self.log_console.setMaximumHeight(86)
        self.log_console.setPlaceholderText(tr("宏日志"))
        right.addWidget(self.log_console)
        self.edit_view = QWidget()
        self.edit_view.setLayout(right)
        layout.addWidget(self.edit_view, 1)

    @staticmethod
    def _label(text: str) -> QLabel:
        label = QLabel(text)
        label.setProperty("role", "muted")
        return label

    def _wire(self) -> None:
        self.macro_list.currentItemChanged.connect(self._on_selected)
        self.macro_list.itemChanged.connect(self._on_item_changed)
        self.add_btn.clicked.connect(self._add_macro)
        self.dup_btn.clicked.connect(self._duplicate_macro)
        self.del_btn.clicked.connect(self._delete_macro)
        self.test_btn.clicked.connect(self.test_current)
        self.capture_btn.clicked.connect(self._capture_trigger)
        self.name_edit.textEdited.connect(lambda text: self._set("name", text.strip() or tr("未命名")))
        self.trigger_edit.textEdited.connect(lambda text: self._set("trigger", text.strip().lower()))
        self.enabled_check.toggled.connect(lambda checked: self._set("enabled", bool(checked)))
        self.mode_combo.currentIndexChanged.connect(
            lambda _i: self._set("mode", self.mode_combo.currentData())
        )
        self.interval_spin.valueChanged.connect(lambda v: self._set("interval_ms", int(v)))
        self.cooldown_spin.valueChanged.connect(lambda v: self._set("cooldown_ms", int(v)))
        self.action_add_btn.clicked.connect(self._add_action)
        self.action_edit_btn.clicked.connect(self._edit_action)
        self.action_up_btn.clicked.connect(lambda: self._move_action(-1))
        self.action_down_btn.clicked.connect(lambda: self._move_action(1))
        self.action_del_btn.clicked.connect(self._delete_action)
        self.action_list.itemDoubleClicked.connect(lambda _item: self._edit_action())
        self.action_list.reordered.connect(self._apply_action_order)

    # ------------------------------------------------------------------- data
    def current_macro(self) -> Optional[Macro]:
        macro_id = self._current_id
        return self.workspace.macro(macro_id) if macro_id else None

    def refresh_list(self, select_id: str = "") -> None:
        self._loading = True
        try:
            self.macro_list.clear()
            for macro in self.workspace.macros:
                item = QListWidgetItem(f"{macro.name}\n{macro.summary()}")
                item.setData(Qt.UserRole, macro.id)
                item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
                item.setCheckState(Qt.Checked if macro.enabled else Qt.Unchecked)
                self.macro_list.addItem(item)
            target_id = select_id or self._current_id
            index = -1
            for i in range(self.macro_list.count()):
                if self.macro_list.item(i).data(Qt.UserRole) == target_id:
                    index = i
                    break
            if index < 0 and self.macro_list.count():
                index = 0
            self.macro_list.setCurrentRow(index)
        finally:
            self._loading = False
        self._on_selected(self.macro_list.currentItem(), None)

    def _on_selected(self, item, _previous) -> None:
        if self._loading:
            return
        if item is None:
            self._current_id = None
            self._set_editor_enabled(False)
            if not self.workspace.macros:
                self.status_label.setText(tr("还没有宏：点击左下角「+ 新建」"))
            else:
                self.status_label.setText(tr("双击动作行可编辑，拖动可排序"))
            return
        macro = self.workspace.macro(item.data(Qt.UserRole))
        if macro is None:
            return
        self._current_id = macro.id
        self.status_label.setText(tr("双击动作行可编辑，拖动可排序"))
        self._loading = True
        try:
            self.name_edit.setText(macro.name)
            self.trigger_edit.setText(macro.trigger)
            self.enabled_check.setChecked(macro.enabled)
            index = self.mode_combo.findData(macro.mode)
            self.mode_combo.setCurrentIndex(max(0, index))
            self.interval_spin.setValue(macro.interval_ms)
            self.cooldown_spin.setValue(macro.cooldown_ms)
        finally:
            self._loading = False
        self._refresh_actions()
        self._set_editor_enabled(True)

    def _set_editor_enabled(self, enabled: bool) -> None:
        for widget in (
            self.name_edit,
            self.trigger_edit,
            self.enabled_check,
            self.mode_combo,
            self.interval_spin,
            self.cooldown_spin,
            self.capture_btn,
            self.test_btn,
            self.action_add_btn,
            self.action_edit_btn,
            self.action_up_btn,
            self.action_down_btn,
            self.action_del_btn,
        ):
            widget.setEnabled(enabled)

    def _refresh_actions(self) -> None:
        self.action_list.clear()
        macro = self.current_macro()
        if macro is None:
            return
        for index, action in enumerate(macro.actions):
            item = QListWidgetItem(action.describe())
            item.setData(Qt.UserRole, index)
            self.action_list.addItem(item)

    def _set(self, attr: str, value) -> None:
        if self._loading:
            return
        macro = self.current_macro()
        if macro is None or getattr(macro, attr) == value:
            return
        setattr(macro, attr, value)
        if attr in ("name", "trigger", "enabled", "mode"):
            self._refresh_row(macro)
        self.changed.emit()

    def _refresh_row(self, macro: Macro) -> None:
        for index in range(self.macro_list.count()):
            item = self.macro_list.item(index)
            if item.data(Qt.UserRole) != macro.id:
                continue
            self._loading = True
            try:
                item.setText(f"{macro.name}\n{macro.summary()}")
                item.setCheckState(Qt.Checked if macro.enabled else Qt.Unchecked)
            finally:
                self._loading = False
            break

    def _on_item_changed(self, item: QListWidgetItem) -> None:
        if self._loading:
            return
        macro = self.workspace.macro(item.data(Qt.UserRole))
        if macro is None:
            return
        enabled = item.checkState() == Qt.Checked
        if macro.enabled != enabled:
            macro.enabled = enabled
            if not enabled:
                self.stop_macro(macro.id)
            if self.current_macro() is macro:
                self._loading = True
                self.enabled_check.setChecked(enabled)
                self._loading = False
            self.changed.emit()

    def _add_macro(self) -> None:
        macro = Macro(name=tr("宏 {0}", len(self.workspace.macros) + 1))
        self.workspace.macros.append(macro)
        self.refresh_list(select_id=macro.id)
        self.changed.emit()

    def _duplicate_macro(self) -> None:
        macro = self.current_macro()
        if macro is None:
            return
        clone = copy.deepcopy(macro)
        clone.id = new_id()
        clone.name = tr("{0} 副本", macro.name)
        clone.trigger = ""
        self.workspace.macros.append(clone)
        self.refresh_list(select_id=clone.id)
        self.changed.emit()

    def _delete_macro(self) -> None:
        macro = self.current_macro()
        if macro is None:
            return
        if (
            QMessageBox.question(
                self,
                tr("删除宏"),
                tr("确定删除宏「{0}」？", macro.name),
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            != QMessageBox.Yes
        ):
            return
        self.stop_macro(macro.id)
        self.workspace.macros.remove(macro)
        self.refresh_list()
        self.changed.emit()

    def _capture_trigger(self) -> None:
        dialog = HotkeyCaptureDialog(self)
        if dialog.exec() == QDialog.Accepted and dialog.result_combo:
            self.trigger_edit.setText(dialog.result_combo)
            self._set("trigger", dialog.result_combo)

    # --------------------------------------------------------------- actions
    def _add_action(self) -> None:
        macro = self.current_macro()
        if macro is None:
            return
        dialog = ActionDialog(self)
        if dialog.exec() == QDialog.Accepted:
            action = dialog.result_action()
            if action is not None:
                macro.actions.append(action)
                self._refresh_actions()
                self.action_list.setCurrentRow(self.action_list.count() - 1)
                self.changed.emit()

    def _edit_action(self) -> None:
        macro = self.current_macro()
        if macro is None:
            return
        row = self.action_list.currentRow()
        if row < 0 or row >= len(macro.actions):
            return
        dialog = ActionDialog(self, macro.actions[row])
        if dialog.exec() == QDialog.Accepted:
            action = dialog.result_action()
            if action is not None:
                macro.actions[row] = action
                self._refresh_actions()
                self.action_list.setCurrentRow(row)
                self.changed.emit()

    def _move_action(self, direction: int) -> None:
        macro = self.current_macro()
        if macro is None:
            return
        row = self.action_list.currentRow()
        new_row = row + direction
        if row < 0 or new_row < 0 or new_row >= len(macro.actions):
            return
        macro.actions[row], macro.actions[new_row] = macro.actions[new_row], macro.actions[row]
        self._refresh_actions()
        self.action_list.setCurrentRow(new_row)
        self.changed.emit()

    def _delete_action(self) -> None:
        macro = self.current_macro()
        if macro is None:
            return
        row = self.action_list.currentRow()
        if row < 0 or row >= len(macro.actions):
            return
        macro.actions.pop(row)
        self._refresh_actions()
        self.changed.emit()

    def _apply_action_order(self) -> None:
        macro = self.current_macro()
        if macro is None:
            return
        order = []
        for index in range(self.action_list.count()):
            value = self.action_list.item(index).data(Qt.UserRole)
            if isinstance(value, int) and 0 <= value < len(macro.actions):
                order.append(value)
        if len(order) != len(macro.actions):
            return
        macro.actions = [macro.actions[index] for index in order]
        row = self.action_list.currentRow()
        self._loading = True
        try:
            self._refresh_actions()
            self.action_list.setCurrentRow(row)
        finally:
            self._loading = False
        self.changed.emit()

    def _log_message(self, message: str) -> None:
        stamp = datetime.now().strftime("%H:%M:%S")
        self.log_console.appendPlainText(f"[{stamp}] {message}")
        self.log.emit(message)

    # ------------------------------------------------------------- triggering
    def triggers(self) -> dict[str, str]:
        """Keyboard trigger -> macro id (enabled macros only)."""
        mapping: dict[str, str] = {}
        for macro in self.workspace.macros:
            trigger = (macro.trigger or "").strip().lower()
            if macro.enabled and trigger and not trigger.startswith("mouse"):
                if parse_combo(trigger):
                    mapping[trigger] = macro.id
        return mapping

    def mouse_triggers(self) -> dict[str, str]:
        mapping: dict[str, str] = {}
        for macro in self.workspace.macros:
            trigger = (macro.trigger or "").strip().lower()
            if macro.enabled and trigger.startswith("mouse"):
                mapping[trigger] = macro.id
        return mapping

    def trigger(self, macro_id: str, from_mouse: bool = False) -> None:
        macro = self.workspace.macro(macro_id)
        if macro is None or not macro.enabled:
            return
        player = self._players.get(macro_id)
        if player is not None and player.isRunning():
            if macro.mode == "toggle":
                self.stop_macro(macro_id)
                self._log_message(tr("宏「{0}」已停止", macro.name))
            return
        now = time.monotonic()
        if now - self._last_run.get(macro_id, 0.0) < macro.cooldown_ms / 1000.0:
            return
        if not macro.actions:
            self._log_message(tr("宏「{0}」没有动作", macro.name))
            return
        target, coord_scale, error = self._provider()
        if target is None:
            self._log_message(error or tr("宏需要先选择目标窗口"))
            return
        self._reap_players()
        player = MacroPlayer(self)
        player.sig_log.connect(self._log_message)
        player.finished.connect(self._reap_players)
        self._players[macro_id] = player
        self._last_run[macro_id] = now
        loop = macro.mode == "toggle"
        player.start_macro(macro, target, coord_scale, loop)
        self._log_message(
            tr("触发宏「{0}」", macro.name) + (tr("（循环）") if loop else "") + f" → {target.label}"
        )
        if from_mouse:
            self.status_label.setText(tr("鼠标触发：{0}", macro.name))

    def test_current(self) -> None:
        macro = self.current_macro()
        if macro is not None:
            self.trigger(macro.id)

    def stop_macro(self, macro_id: str) -> None:
        player = self._players.get(macro_id)
        if player is not None:
            player.stop()
            self._reap_players()

    def stop_all(self) -> None:
        for player in self._players.values():
            player._stop_event.set()
        for macro_id in list(self._players):
            self.stop_macro(macro_id)

    def is_running(self) -> bool:
        return any(player.isRunning() for player in self._players.values())

    def _reap_players(self):
        for macro_id, player in list(self._players.items()):
            if player.isFinished():
                player.deleteLater()
                self._players.pop(macro_id, None)
