"""Background keyboard and mouse sync, window selection and automation routing."""

from __future__ import annotations

import ctypes
import math
import threading
from ctypes import wintypes as wt
from datetime import datetime
from typing import Optional

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtGui import QGuiApplication, QImage, QPixmap
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QCheckBox,
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from app.i18n import tr

from .. import winapi
from ..automation.sink import SyncSink
from ..automation.sync_engine import SyncEngine
from ..capture import PrintWindowCapture
from ..hotkeys import parse_hotkey
from ..keycodes import blocked_codes, parse_combo
from .key_picker import KeyPicker, summary

user32 = ctypes.WinDLL("user32", use_last_error=True)
user32.MoveWindow.argtypes = [wt.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.BOOL]
user32.MoveWindow.restype = wt.BOOL


class _ThumbWorker(QThread):
    captured = Signal(int, QImage)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._lock = threading.Lock()
        self._targets: list[int] = []
        self._stop = False

    def set_targets(self, hwnds: list[int]) -> None:
        with self._lock:
            self._targets = [int(h) for h in hwnds]

    def stop(self) -> None:
        self._stop = True
        self.wait(2500)

    def run(self) -> None:
        capture = PrintWindowCapture()
        while not self._stop:
            with self._lock:
                targets = list(self._targets[:6])
            for hwnd in targets:
                if self._stop:
                    break
                if not winapi.is_window(hwnd):
                    continue
                try:
                    frame = capture.capture(hwnd)
                except Exception:
                    continue
                height, width = frame.shape[:2]
                buffer = frame.tobytes()
                image = QImage(buffer, width, height, 3 * width, QImage.Format_BGR888).copy()
                self.captured.emit(int(hwnd), image)
            for _ in range(12):
                if self._stop:
                    break
                self.msleep(100)


class SyncPage(QWidget):
    changed = Signal()
    edit_pause = Signal()
    log = Signal(str)

    def __init__(self, workspace, parent=None) -> None:
        super().__init__(parent)
        self.workspace = workspace
        self._loading = False
        self._thumbs: dict[int, QLabel] = {}
        self._thumb_worker: Optional[_ThumbWorker] = None
        self._app_hotkeys: tuple[str, str] = ("f8", "f9")
        self._extra_hotkeys: list[str] = []
        self._engine = SyncEngine(self)
        self._build_ui()
        self._wire()
        self._engine.message.connect(self._on_engine_message)
        self._engine.stats.connect(self._on_engine_stats)
        self._engine.state_changed.connect(self._on_engine_state)
        self.refresh_windows()

    # ------------------------------------------------------------------ build
    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 10)
        root.setSpacing(10)

        from .ornaments import Panel

        header = Panel()
        header.setObjectName("Card")
        bar = QHBoxLayout(header)
        bar.setContentsMargins(14, 10, 14, 10)
        bar.setSpacing(8)
        self.start_btn = QPushButton(tr("启动同步"))
        self.start_btn.setProperty("role", "primary")
        self.start_btn.setFixedHeight(34)
        self.start_btn.setMinimumWidth(120)
        self.stop_btn = QPushButton(tr("停止"))
        self.stop_btn.setProperty("role", "ghost")
        self.stop_btn.setFixedHeight(34)
        self.stop_btn.setMinimumWidth(70)
        self.stop_btn.setEnabled(False)
        self.state_label = QLabel(tr("待机"))
        self.state_label.setProperty("role", "pill")
        self.state_label.setMinimumWidth(64)
        self.state_label.setAlignment(Qt.AlignCenter)
        self.state_hint = QLabel(tr("未选择被控窗口"))
        self.state_hint.setProperty("role", "hint")
        bar.addWidget(self.start_btn)
        self.pause_btn = QPushButton(tr("暂停"))
        self.pause_btn.setEnabled(False)
        self.pause_btn.clicked.connect(self.toggle_pause)
        bar.addWidget(self.pause_btn)
        bar.addWidget(self.stop_btn)
        bar.addSpacing(6)
        bar.addWidget(self.state_label)
        bar.addWidget(self.state_hint)
        bar.addStretch(1)
        self.hotkey_hint = hotkey_hint = QLabel()
        hotkey_hint.setProperty("role", "hint")
        bar.addWidget(hotkey_hint)
        self.pause_key = QPushButton(tr("暂停") + " · " + self.workspace.sync.pause_key.upper() + " ▾")
        self.pause_key.setToolTip(tr("暂停或继续同步"))
        self.pause_key.clicked.connect(self.edit_pause.emit)
        bar.addWidget(self.pause_key)
        root.addWidget(header)

        columns = QHBoxLayout()
        columns.setSpacing(10)
        root.addLayout(columns, 1)

        self.windows_view = self._build_windows_panel()
        self.options_view = self._build_settings_panel()
        columns.addWidget(self.windows_view)
        columns.addWidget(self.options_view, 1)
        self.debug_panel = self._build_debug_panel()
        columns.addWidget(self.debug_panel, 1)

    def _build_windows_panel(self) -> QWidget:
        panel = QFrame()
        panel.setObjectName("SidePanel")
        panel.setMinimumWidth(310)
        panel.setMaximumWidth(375)
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(10, 12, 10, 10)
        layout.setSpacing(8)

        title = QLabel(tr("被控窗口"))
        title.setProperty("role", "cardTitle")
        layout.addWidget(title)

        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText(tr("搜索窗口标题…"))
        self.search_edit.setClearButtonEnabled(True)
        layout.addWidget(self.search_edit)

        self.window_list = QListWidget()
        self.window_list.setUniformItemSizes(True)
        layout.addWidget(self.window_list, 1)

        buttons = QHBoxLayout()
        buttons.setSpacing(5)
        self.refresh_btn = QPushButton(tr("刷新"))
        self.all_btn = QPushButton(tr("全选"))
        self.invert_btn = QPushButton(tr("反选"))
        self.none_btn = QPushButton(tr("清空"))
        for button in (self.refresh_btn, self.all_btn, self.invert_btn, self.none_btn):
            button.setProperty("role", "ghost")
            buttons.addWidget(button)
        layout.addLayout(buttons)

        master_row = QHBoxLayout()
        master_row.setSpacing(6)
        master_label = QLabel(tr("主控"))
        master_label.setProperty("role", "muted")
        self.master_combo = QComboBox()
        self.master_combo.setMinimumContentsLength(10)
        self.master_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.master_combo.setToolTip(tr("从全部窗口中选择主控。主控会自动从被控列表排除。"))
        master_row.addWidget(master_label)
        master_row.addWidget(self.master_combo, 1)
        layout.addLayout(master_row)

        arrange_row = QHBoxLayout()
        arrange_row.setSpacing(6)
        arrange_label = QLabel(tr("排列"))
        arrange_label.setProperty("role", "muted")
        self.arrange_spin = QSpinBox()
        self.arrange_spin.setRange(1, 8)
        self.arrange_spin.setValue(3)
        self.arrange_spin.setSuffix(tr(" 列"))
        self.arrange_spin.setButtonSymbols(QAbstractSpinBox.NoButtons)
        self.arrange_spin.setFixedWidth(64)
        self.arrange_btn = QPushButton(tr("平铺窗口"))
        self.arrange_btn.setProperty("role", "ghost")
        self.arrange_btn.setToolTip(tr("把勾选的窗口平铺到主屏幕"))
        arrange_row.addWidget(arrange_label)
        arrange_row.addWidget(self.arrange_spin)
        arrange_row.addWidget(self.arrange_btn, 1)
        layout.addLayout(arrange_row)

        self.thumb_check = QCheckBox(tr("窗口缩略图"))
        layout.addWidget(self.thumb_check)
        self.thumb_scroll = QScrollArea()
        self.thumb_scroll.setWidgetResizable(True)
        self.thumb_scroll.setFixedHeight(190)
        self.thumb_scroll.setVisible(False)
        self.thumb_scroll.setFrameShape(QFrame.NoFrame)
        layout.addWidget(self.thumb_scroll)
        return panel

    def _build_settings_panel(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        card, body = self._card(tr("后台静默"))
        self.only_master_check = QCheckBox(tr("仅主控窗口聚焦时同步"))
        body.addWidget(self.only_master_check)
        hint = QLabel(tr("按客户区比例映射，不切换或还原窗口。最小化时仍发送消息，响应取决于目标程序。"))
        hint.setWordWrap(True)
        hint.setProperty("role", "hint")
        body.addWidget(hint)
        layout.addWidget(card)

        card, body = self._card(tr("屏蔽键"))
        self.pick_btn = QPushButton(tr("选择按键"))
        self.block_label = QLabel()
        self.block_label.setTextFormat(Qt.PlainText)
        self.block_label.setWordWrap(True)
        self.block_label.setProperty("role", "blocked")
        self.local_check = QCheckBox(tr("只发给被控，拦截主控输入"))
        self.local_check.setToolTip(
            tr("默认只在主控生效，不转发红键。开启后仅在指定主控内拦截，鼠标移动除外。")
        )
        body.addWidget(self.pick_btn)
        body.addWidget(self.block_label)
        body.addWidget(self.local_check)
        layout.addWidget(card)

        # 鼠标
        card, body = self._card(tr("鼠标同步"))
        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(4)
        self.move_check = QCheckBox(tr("移动"))
        self.left_check = QCheckBox(tr("左键"))
        self.right_check = QCheckBox(tr("右键"))
        self.middle_check = QCheckBox(tr("中键"))
        self.side_check = QCheckBox(tr("侧键"))
        self.wheel_check = QCheckBox(tr("滚轮"))
        for index, box in enumerate(
            (
                self.move_check,
                self.left_check,
                self.right_check,
                self.middle_check,
                self.wheel_check,
                self.side_check,
            )
        ):
            grid.addWidget(box, index // 3, index % 3)
        body.addLayout(grid)

        interval_row = QHBoxLayout()
        interval_row.setSpacing(6)
        interval_label = QLabel(tr("广播间隔"))
        interval_label.setProperty("role", "muted")
        self.interval_spin = QSpinBox()
        self.interval_spin.setRange(5, 200)
        self.interval_spin.setSuffix(" ms")
        self.interval_spin.setButtonSymbols(QAbstractSpinBox.NoButtons)
        self.interval_spin.setFixedWidth(84)
        interval_row.addWidget(interval_label)
        interval_row.addWidget(self.interval_spin)
        interval_row.addStretch(1)
        body.addLayout(interval_row)
        layout.addWidget(card)

        # 键盘
        card, body = self._card(tr("键盘同步"))
        self.keyboard_check = QCheckBox(tr("同步键盘按键"))
        body.addWidget(self.keyboard_check)
        layout.addWidget(card)

        # 自动化广播
        card, body = self._card(tr("自动化广播"))
        self.broadcast_check = QCheckBox(tr("多窗口自动化"))
        self.broadcast_check.setToolTip(tr("关闭后，自动化只作用于顶部选择的目标窗口"))
        body.addWidget(self.broadcast_check)
        hint = QLabel(tr("连点、工作流和宏分别在勾选的窗口运行。启动时锁定列表。"))
        hint.setProperty("role", "hint")
        hint.setWordWrap(True)
        body.addWidget(hint)
        layout.addWidget(card)

        layout.addStretch(1)
        scroll.setWidget(container)
        return scroll

    def _build_debug_panel(self) -> QWidget:
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        card, body = self._card(tr("输入调试"))
        row = QGridLayout()
        row.setSpacing(8)
        self.debug_check = QCheckBox(tr("显示调试日志"))
        self.debug_check.setChecked(True)
        self.verbose_check = QCheckBox(tr("包含鼠标移动"))
        self.clear_log_btn = QPushButton(tr("清空"))
        self.clear_log_btn.setProperty("role", "ghost")
        row.addWidget(self.debug_check, 0, 0)
        row.addWidget(self.verbose_check, 1, 0)
        row.addWidget(self.clear_log_btn, 0, 1)
        body.addLayout(row)
        self.stats_label = QLabel(tr("捕获 0 · 广播 0 · 延迟 —"))
        self.stats_label.setProperty("role", "hint")
        body.addWidget(self.stats_label)
        self.stats_label.setWordWrap(True)
        self.log_console = QPlainTextEdit()
        self.log_console.setObjectName("Log")
        self.log_console.setReadOnly(True)
        self.log_console.setMaximumBlockCount(300)
        self.log_console.setPlaceholderText(tr("启动同步后，这里显示捕获与广播事件"))
        body.addWidget(self.log_console, 1)
        layout.addWidget(card, 1)

        card, body = self._card(tr("测试广播"))
        click_row = QHBoxLayout()
        click_row.setSpacing(6)
        self.x_spin = self._spin(0, 32767, 400)
        self.y_spin = self._spin(0, 32767, 300)
        self.test_click_btn = QPushButton(tr("广播点击"))
        click_row.addWidget(QLabel("X"))
        click_row.addWidget(self.x_spin)
        click_row.addWidget(QLabel("Y"))
        click_row.addWidget(self.y_spin)
        click_row.addWidget(self.test_click_btn)
        click_row.addStretch(1)
        body.addLayout(click_row)

        key_row = QHBoxLayout()
        key_row.setSpacing(6)
        self.test_key_edit = QLineEdit("f1")
        self.test_key_btn = QPushButton(tr("广播按键"))
        key_row.addWidget(self.test_key_edit, 1)
        key_row.addWidget(self.test_key_btn)
        body.addLayout(key_row)
        hint = QLabel(tr("使用后台消息测试，被控窗口使用相同的客户区坐标。"))
        hint.setProperty("role", "hint")
        hint.setWordWrap(True)
        body.addWidget(hint)
        layout.addWidget(card)
        return panel

    def _card(self, title: str) -> tuple[QFrame, QVBoxLayout]:
        from .ornaments import Panel

        card = Panel()
        card.setObjectName("Card")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(14, 10, 14, 12)
        layout.setSpacing(7)
        label = QLabel(title)
        label.setProperty("role", "cardTitle")
        layout.addWidget(label)
        return card, layout

    def _spin(self, minimum: int, maximum: int, value: int) -> QSpinBox:
        spin = QSpinBox()
        spin.setRange(minimum, maximum)
        spin.setValue(value)
        spin.setButtonSymbols(QAbstractSpinBox.NoButtons)
        spin.setFixedWidth(66)
        return spin

    def _wire(self) -> None:
        self.start_btn.clicked.connect(self.start_sync)
        self.stop_btn.clicked.connect(self.stop_sync)
        self.refresh_btn.clicked.connect(self.refresh_windows)
        self.all_btn.clicked.connect(lambda: self._set_all(True))
        self.none_btn.clicked.connect(lambda: self._set_all(False))
        self.invert_btn.clicked.connect(self._invert)
        self.search_edit.textChanged.connect(self._apply_filter)
        self.window_list.itemChanged.connect(self._on_item_changed)
        self.master_combo.currentIndexChanged.connect(self._on_option_changed)
        self.arrange_btn.clicked.connect(self._arrange_windows)
        self.thumb_check.toggled.connect(self._on_thumbs_toggled)
        self.clear_log_btn.clicked.connect(self.log_console.clear)
        self.test_click_btn.clicked.connect(self._test_click)
        self.test_key_btn.clicked.connect(self._test_key)
        self.pick_btn.clicked.connect(self._pick_keys)
        for box in (
            self.move_check,
            self.left_check,
            self.right_check,
            self.middle_check,
            self.wheel_check,
            self.keyboard_check,
            self.only_master_check,
            self.local_check,
            self.side_check,
            self.broadcast_check,
            self.debug_check,
            self.verbose_check,
        ):
            box.toggled.connect(self._on_option_changed)
        for spin in (self.interval_spin, self.arrange_spin):
            spin.valueChanged.connect(self._on_option_changed)

    def _pick_keys(self):
        dialog = KeyPicker(self.workspace.sync.block_keys, self)
        if dialog.exec():
            self.workspace.sync.block_keys = dialog.value()
            self._show_keys()
            self._apply_settings()
        dialog.deleteLater()

    def _show_keys(self):
        text = summary(self.workspace.sync.block_keys)
        self.block_label.setText(text or tr("无屏蔽键"))
        self.block_label.setProperty("role", "blocked" if text else "hint")
        self.block_label.style().unpolish(self.block_label)
        self.block_label.style().polish(self.block_label)
        self.block_label.setToolTip(text)

    # ------------------------------------------------------------------- data
    def refresh_windows(self) -> None:
        sync = self.workspace.sync
        windows = winapi.list_windows()
        saved = dict(zip(sync.hwnds, sync.titles))
        checked = [(w.hwnd, w.title) for w in windows if saved.get(w.hwnd) == w.title]
        if not any(w.hwnd == sync.master_hwnd and w.title == sync.master_title for w in windows):
            sync.master_hwnd = 0
        self._loading = True
        try:
            self.window_list.clear()
            for window in windows:
                item = QListWidgetItem(f"{window.title}  ·  {window.hwnd:X}")
                item.setData(Qt.UserRole + 1, window.title)
                item.setData(Qt.UserRole, window.hwnd)
                item.setToolTip(f"{window.class_name} · PID {winapi.window_pid(window.hwnd)}")
                item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
                is_checked = any(hwnd == window.hwnd for hwnd, _ in checked)
                item.setCheckState(Qt.Checked if is_checked else Qt.Unchecked)
                self.window_list.addItem(item)
            self._load_settings()
        finally:
            self._loading = False
        self._apply_filter(self.search_edit.text())
        self._persist_selection()
        if sync.show_thumbs and self._thumb_worker is None:
            self._on_thumbs_toggled(True)
        self._log_message(tr("窗口列表已刷新，共 {0} 个窗口", len(windows)))
        self.changed.emit()

    def _load_settings(self) -> None:
        sync = self.workspace.sync
        self.side_check.setChecked(sync.mouse_side)
        self.local_check.setChecked(sync.block_local)
        self.move_check.setChecked(sync.mouse_move)
        self.left_check.setChecked(sync.mouse_left)
        self.right_check.setChecked(sync.mouse_right)
        self.middle_check.setChecked(sync.mouse_middle)
        self.wheel_check.setChecked(sync.mouse_wheel)
        self.keyboard_check.setChecked(sync.keyboard)
        self._show_keys()
        self.only_master_check.setChecked(sync.only_master)
        self.broadcast_check.setChecked(sync.enabled)
        self.debug_check.setChecked(True)
        self.verbose_check.setChecked(sync.debug_verbose)
        self.interval_spin.setValue(sync.move_interval_ms)
        self.arrange_spin.setValue(sync.arrange_cols)
        self.thumb_check.setChecked(sync.show_thumbs)

    def selected_hwnds(self) -> list[int]:
        result: list[int] = []
        for index in range(self.window_list.count()):
            item = self.window_list.item(index)
            if item.checkState() == Qt.Checked:
                hwnd = int(item.data(Qt.UserRole))
                if winapi.is_window(hwnd) and hwnd != self.workspace.sync.master_hwnd:
                    result.append(hwnd)
        return result

    def _on_item_changed(self, _item: QListWidgetItem) -> None:
        if self._loading:
            return
        self._persist_selection()
        self.changed.emit()

    def _persist_selection(self) -> None:
        self._refresh_master_combo()
        self._mark_source()
        self._update_status()
        self._engine.set_config(self._config_snapshot())
        if self.is_running() and (
            not self.selected_hwnds()
            or (self.workspace.sync.only_master and not self.workspace.sync.master_hwnd)
        ):
            self.stop_sync()
        self._refresh_thumb_targets()

    def _refresh_master_combo(self) -> None:
        sync = self.workspace.sync
        previous = int(sync.master_hwnd or 0)
        self.master_combo.blockSignals(True)
        try:
            self.master_combo.clear()
            self.master_combo.addItem(tr("选择主控窗口"), 0)
            for i in range(self.window_list.count()):
                item = self.window_list.item(i)
                self.master_combo.addItem(
                    f"{item.data(Qt.UserRole + 1)}  ·  {item.data(Qt.UserRole):X}", item.data(Qt.UserRole)
                )
                self.master_combo.setItemData(i + 1, item.data(Qt.UserRole + 1), Qt.UserRole + 1)
            index = 0
            if previous:
                for i in range(1, self.master_combo.count()):
                    if int(self.master_combo.itemData(i) or 0) == previous:
                        index = i
                        break
            self.master_combo.setCurrentIndex(index)
            data = int(self.master_combo.currentData() or 0)
            sync.master_hwnd = data
            sync.master_title = "" if data == 0 else self.master_combo.currentData(Qt.UserRole + 1)
        finally:
            self.master_combo.blockSignals(False)

    def _mark_source(self):
        """A selected source cannot also be an automation target."""
        sync = self.workspace.sync
        self.window_list.blockSignals(True)
        try:
            targets = []
            for i in range(self.window_list.count()):
                item = self.window_list.item(i)
                hwnd = int(item.data(Qt.UserRole))
                title = item.data(Qt.UserRole + 1)
                is_source = hwnd == sync.master_hwnd
                if is_source:
                    item.setCheckState(Qt.Unchecked)
                item.setFlags(
                    item.flags() & ~Qt.ItemIsEnabled if is_source else item.flags() | Qt.ItemIsEnabled
                )
                item.setText((tr("主控") + "  ·  " if is_source else "") + f"{title}  ·  {hwnd:X}")
                if item.checkState() == Qt.Checked:
                    targets.append((hwnd, title))
            sync.hwnds = [h for h, _ in targets]
            sync.titles = [t for _, t in targets]
        finally:
            self.window_list.blockSignals(False)

    def _set_all(self, checked: bool) -> None:
        self._loading = True
        try:
            for index in range(self.window_list.count()):
                item = self.window_list.item(index)
                if item.isHidden():
                    continue
                item.setCheckState(Qt.Checked if checked else Qt.Unchecked)
        finally:
            self._loading = False
        self._persist_selection()
        self.changed.emit()

    def _invert(self) -> None:
        self._loading = True
        try:
            for index in range(self.window_list.count()):
                item = self.window_list.item(index)
                if item.isHidden():
                    continue
                checked = item.checkState() == Qt.Checked
                item.setCheckState(Qt.Unchecked if checked else Qt.Checked)
        finally:
            self._loading = False
        self._persist_selection()
        self.changed.emit()

    def _apply_filter(self, text: str) -> None:
        needle = (text or "").strip().lower()
        for index in range(self.window_list.count()):
            item = self.window_list.item(index)
            item.setHidden(bool(needle) and needle not in item.text().lower())

    # ----------------------------------------------------------------- options
    def _apply_settings(self) -> None:
        if self._loading:
            return
        sync = self.workspace.sync
        sync.background_only = True
        sync.mode = "message"
        sync.mouse_side = self.side_check.isChecked()
        sync.block_local = self.local_check.isChecked()
        sync.mouse_move = self.move_check.isChecked()
        sync.mouse_left = self.left_check.isChecked()
        sync.mouse_right = self.right_check.isChecked()
        sync.mouse_middle = self.middle_check.isChecked()
        sync.mouse_wheel = self.wheel_check.isChecked()
        sync.keyboard = self.keyboard_check.isChecked()
        sync.only_master = self.only_master_check.isChecked()
        sync.enabled = self.broadcast_check.isChecked()
        sync.debug_verbose = self.verbose_check.isChecked()
        sync.move_interval_ms = self.interval_spin.value()
        sync.arrange_cols = self.arrange_spin.value()
        sync.show_thumbs = self.thumb_check.isChecked()
        master = self.master_combo.currentData()
        changed_source = sync.master_hwnd != int(master or 0)
        sync.master_hwnd = int(master or 0)
        sync.master_title = "" if not master else self.master_combo.currentData(Qt.UserRole + 1)
        if changed_source:
            self.stop_sync()
            self._mark_source()
            self._refresh_thumb_targets()
        if self.is_running() and sync.only_master and not sync.master_hwnd:
            self.stop_sync()
        self._engine.set_config(self._config_snapshot())
        self._update_status()
        self.changed.emit()

    def _on_option_changed(self, _value=None) -> None:
        if self._loading:
            return
        self._apply_settings()

    def _effective_mode(self) -> str:
        return "message"

    def _config_snapshot(self) -> dict:
        sync = self.workspace.sync
        master = int(sync.master_hwnd or 0)
        return {
            "hwnds": [hwnd for hwnd in self.selected_hwnds() if hwnd != master],
            "master_hwnd": master,
            "mode": self._effective_mode(),
            "mouse_move": sync.mouse_move,
            "mouse_left": sync.mouse_left,
            "mouse_right": sync.mouse_right,
            "mouse_middle": sync.mouse_middle,
            "mouse_wheel": sync.mouse_wheel,
            "relative_move": sync.relative_move,
            "keyboard": sync.keyboard,
            "only_master": sync.only_master,
            "pause_on_ui": sync.pause_on_ui,
            "restore_cursor": sync.restore_cursor,
            "restore_focus": sync.restore_focus,
            "move_interval_ms": sync.move_interval_ms,
            "key_tap_ms": sync.key_tap_ms,
            "debug_verbose": sync.debug_verbose,
            "_block_vks": blocked_codes(sync.block_keys),
            "block_local": sync.block_local,
            "mouse_side": sync.mouse_side,
        }

    def set_app_hotkeys(self, start: str, stop: str, extra: Optional[list[str]] = None) -> None:
        self.hotkey_hint.setText(f"{start.upper()}   /   {stop.upper()}")
        self._app_hotkeys = (start or "", stop or "")
        self._extra_hotkeys = list(extra or [])
        self._engine.set_shortcuts(self._shortcuts())

    def _shortcuts(self):
        return {
            parsed
            for combo in (*self._app_hotkeys, *self._extra_hotkeys)
            if (parsed := parse_hotkey(combo)) is not None
        }

    # ------------------------------------------------------------------ engine
    def is_running(self) -> bool:
        return self._engine.is_running()

    def on_shown(self) -> None:
        self._engine.set_config(self._config_snapshot())
        self._update_status()

    def start_sync(self) -> bool:
        if self._engine.is_running():
            return True
        self._apply_settings()
        targets = self._config_snapshot()["hwnds"]
        if not targets:
            QMessageBox.information(
                self, tr("窗口同步"), tr("请先勾选至少一个被控窗口（主控窗口不会被发送）。")
            )
            return False
        sync = self.workspace.sync
        if sync.only_master and not sync.master_hwnd:
            QMessageBox.information(self, tr("窗口同步"), tr("已启用“仅主控聚焦”，请先在左侧指定主控窗口。"))
            return False
        if not (
            sync.mouse_move
            or sync.mouse_left
            or sync.mouse_right
            or sync.mouse_middle
            or sync.keyboard
            or sync.mouse_side
            or sync.mouse_wheel
        ):
            QMessageBox.information(self, tr("窗口同步"), tr("请至少启用一种同步内容。"))
            return False
        if sync.block_local and sync.block_keys and not sync.master_hwnd:
            QMessageBox.information(self, tr("窗口同步"), tr("选择主控窗口"))
            return False
        self._engine.set_shortcuts(self._shortcuts())
        ok, message = self._engine.start()
        if not ok:
            QMessageBox.warning(self, tr("窗口同步"), message)
            self._log_message(message)
            return False
        mode_text = tr("前台物理") if self._effective_mode() == "physical" else tr("后台消息")
        self._log_message(tr("{0} · {1} 个被控窗口 · {2}", message, len(targets), mode_text))
        return True

    def stop_sync(self) -> None:
        if not self._engine.is_running():
            return
        self._engine.stop()
        self._log_message(tr("同步已停止"))

    def toggle_pause(self):
        if not self.is_running():
            return
        self._engine.toggle_pause()
        paused = self._engine.paused
        self.pause_btn.setText(tr("继续") if paused else tr("暂停"))
        self.state_label.setText(tr("已暂停") if paused else tr("运行中"))
        self._log_message(self.state_label.text())

    def _on_engine_state(self, running: bool) -> None:
        self.pause_btn.setEnabled(running)
        self.pause_btn.setText(tr("暂停"))
        self.start_btn.setEnabled(not running)
        self.stop_btn.setEnabled(running)
        self.stop_btn.setProperty("role", "danger" if running else "ghost")
        style = self.stop_btn.style()
        style.unpolish(self.stop_btn)
        style.polish(self.stop_btn)
        self.state_label.setText(tr("运行中") if running else tr("待机"))
        self._update_status()

    def _on_engine_stats(self, captured: int, sent: int, latency: float) -> None:
        latency_text = "—" if latency <= 0 else f"{latency:.1f} ms"
        self.stats_label.setText(tr("捕获 {0} · 广播 {1} · 延迟 {2}", captured, sent, latency_text))

    def _on_engine_message(self, text: str) -> None:
        if not self.debug_check.isChecked():
            return
        if not self.verbose_check.isChecked() and text.startswith("move "):
            return
        self._append_debug(text)

    # -------------------------------------------------------------------- misc
    def _update_status(self) -> None:
        master = int(self.workspace.sync.master_hwnd or 0)
        targets = [hwnd for hwnd in self.selected_hwnds() if hwnd != master]
        mode_text = tr("前台物理") if self._effective_mode() == "physical" else tr("后台消息")
        if self._engine.is_running():
            self.state_hint.setText(tr("{0} 个被控窗口 · {1}", len(targets), mode_text))
        else:
            self.state_hint.setText(tr("已选 {0} 个被控窗口 · 待启动", len(targets)))

    def _log_message(self, message: str) -> None:
        self._append_debug(message)
        self.log.emit(message)

    def _append_debug(self, message: str) -> None:
        stamp = datetime.now().strftime("%H:%M:%S")
        self.log_console.appendPlainText(f"[{stamp}] {message}")

    def _make_sink(self) -> Optional[SyncSink]:
        hwnds = self.selected_hwnds()
        if not hwnds:
            QMessageBox.information(self, tr("窗口同步"), tr("请先勾选至少一个窗口。"))
            return None
        sync = self.workspace.sync
        return SyncSink(hwnds, self._effective_mode(), sync.restore_cursor, sync.restore_focus)

    def _test_click(self) -> None:
        sink = self._make_sink()
        if sink is None:
            return
        x, y = self.x_spin.value(), self.y_spin.value()
        self._log_message(tr("测试广播点击 ({0}, {1}) 到 {2} 个窗口", x, y, len(sink.hwnds)))
        if not sink.click(x, y, "left", 0):
            self._log_message(tr("点击发送失败，目标窗口可能已失效"))

    def _test_key(self) -> None:
        sink = self._make_sink()
        if sink is None:
            return
        combo = self.test_key_edit.text().strip() or "f1"
        self._log_message(tr("测试广播按键 {0} 到 {1} 个窗口", combo, len(sink.hwnds)))
        if not parse_combo(combo) or not sink.key_tap(combo, 30):
            self._log_message(tr("按键发送失败"))

    def _arrange_windows(self) -> None:
        hwnds = self.selected_hwnds()
        if not hwnds:
            QMessageBox.information(self, tr("窗口同步"), tr("请先勾选要排列的窗口。"))
            return
        screen = QGuiApplication.primaryScreen()
        if screen is None:
            return
        area = screen.availableGeometry()
        cols = self.arrange_spin.value()
        rows = max(1, math.ceil(len(hwnds) / cols))
        gap = 6
        cell_w = max(200, (area.width() - gap * (cols + 1)) // cols)
        cell_h = max(150, (area.height() - gap * (rows + 1)) // rows)
        for index, hwnd in enumerate(hwnds):
            row, col = divmod(index, cols)
            x = area.x() + gap + col * (cell_w + gap)
            y = area.y() + gap + row * (cell_h + gap)
            winapi.restore_window(hwnd)
            user32.MoveWindow(wt.HWND(int(hwnd)), int(x), int(y), int(cell_w), int(cell_h), True)
        self.workspace.sync.arrange_cols = cols
        self._log_message(tr("已平铺 {0} 个窗口（{1} 列）", len(hwnds), cols))
        self.changed.emit()

    # -------------------------------------------------------------- thumbnails
    def _on_thumbs_toggled(self, enabled: bool) -> None:
        self.thumb_scroll.setVisible(enabled)
        self.workspace.sync.show_thumbs = enabled
        if self._loading:
            return
        if enabled:
            if self._thumb_worker is None:
                self._thumb_worker = _ThumbWorker(self)
                self._thumb_worker.captured.connect(self._on_thumb_captured)
                self._thumb_worker.start()
            self._refresh_thumb_targets()
        else:
            self.thumb_worker_stop_if_needed()
        self.changed.emit()

    def thumb_worker_stop_if_needed(self) -> None:
        worker = self._thumb_worker
        if worker is not None:
            self._thumb_worker = None
            worker.captured.disconnect()
            worker.finished.connect(worker.deleteLater)
            worker.stop()
            if not worker.isRunning():
                worker.deleteLater()

    def _refresh_thumb_targets(self) -> None:
        if not self.workspace.sync.show_thumbs:
            return
        targets = self.selected_hwnds()[:6]
        container = QWidget()
        grid = QGridLayout(container)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(6)
        self._thumbs.clear()
        if not targets:
            label = QLabel(tr("勾选窗口后显示缩略图"))
            label.setProperty("role", "hint")
            label.setAlignment(Qt.AlignCenter)
            grid.addWidget(label, 0, 0, 1, 2)
        for index, hwnd in enumerate(targets):
            label = QLabel(winapi.get_window_title(hwnd)[:18] or tr("窗口 {0}", hwnd))
            label.setFixedSize(150, 90)
            label.setAlignment(Qt.AlignCenter)
            label.setWordWrap(True)
            label.setStyleSheet(
                "background:#12151d;border:1px solid #232a3a;border-radius:6px;color:#6d778c;font-size:11px;"
            )
            grid.addWidget(label, index // 2, index % 2)
            self._thumbs[int(hwnd)] = label
        self.thumb_scroll.setWidget(container)
        if self._thumb_worker is not None:
            self._thumb_worker.set_targets(targets)

    def _on_thumb_captured(self, hwnd: int, image: QImage) -> None:
        label = self._thumbs.get(int(hwnd))
        if label is None:
            return
        pixmap = QPixmap.fromImage(image).scaled(label.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation)
        label.setPixmap(pixmap)
