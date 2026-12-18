from __future__ import annotations

import copy
import uuid
from datetime import datetime
from typing import Optional

from PySide6.QtCore import QPointF, QRectF, Qt, QThread, QTimer
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QApplication,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QSplitter,
    QStackedWidget,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from app.i18n import tr

from .. import VERSION_TAG, preferences, storage, winapi
from ..automation import keys as input_keys
from ..automation.sink import RuntimeTarget, SingleSink, SyncSink
from ..config import CAPTURE_BACKENDS, CLICK_MODES, RULE_TYPES, TEMPLATE_DIR
from ..engine import Engine
from ..hotkeys import HotkeyManager
from ..keycodes import MOUSE_KEYS
from ..models import Rect, Rule
from .. import workflows
from . import theme
from .editor import RuleEditor
from .workflow_page import WorkflowPage
from .gallery import TemplateGallery
from .macro_page import MacroPage
from .preview import PreviewWidget, PreviewWorker

from .settings_dialog import SettingsDialog
from .controls import Navigation, icon_button, refresh_icons
from .sync_page import SyncPage
from .projection import Projection, label as projection_label

ACCENT = "#d9a441"
GREEN = "#4cc38a"
RED = "#e26055"


def build_app_icon(size: int = 64) -> QIcon:
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)
    margin = size * 0.06
    painter.setBrush(QColor("#151a24"))
    painter.setPen(QPen(QColor(ACCENT), max(1.0, size / 34)))
    painter.drawRoundedRect(
        QRectF(margin, margin, size - 2 * margin, size - 2 * margin),
        size * 0.22,
        size * 0.22,
    )
    painter.setBrush(Qt.NoBrush)
    painter.setPen(QPen(QColor(ACCENT), max(1.4, size / 26)))
    center = size / 2.0
    radius = size * 0.19
    painter.drawEllipse(QPointF(center, center), radius, radius)
    painter.drawLine(QPointF(center - radius * 1.7, center), QPointF(center - radius * 0.55, center))
    painter.drawLine(QPointF(center + radius * 0.55, center), QPointF(center + radius * 1.7, center))
    painter.drawLine(QPointF(center, center - radius * 1.7), QPointF(center, center - radius * 0.55))
    painter.drawLine(QPointF(center, center + radius * 0.55), QPointF(center, center + radius * 1.7))
    painter.end()
    return QIcon(pixmap)


class _WorkspaceLayout(QVBoxLayout):
    def hasHeightForWidth(self):
        # Wrapped hints in inactive pages must not enlarge the current page.
        return False


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle(f"安可click {VERSION_TAG}")
        self.setWindowIcon(build_app_icon(64))
        self.setMinimumSize(820, 520)
        width, height = 1320, 840
        screen = QApplication.primaryScreen()
        if screen is not None:
            available = screen.availableGeometry()
            width = max(820, min(width, available.width() - 40))
            height = max(520, min(height, available.height() - 60))
        self.resize(width, height)

        self.config = storage.load_config()
        self.workspace = storage.load_workspace()
        self.rules: list[Rule] = self.config.rules
        self._current_rule_id: Optional[str] = None
        self._frame = None
        self._frozen_frame = None
        self._pending_action: Optional[str] = None
        self._preview_worker: Optional[PreviewWorker] = None
        self._last_preview_error = ""
        self._refreshing_rules = False
        self._rule_icons: dict[str, QIcon] = {}
        self._last_detections: dict[str, list] = {}
        self._mode = "click"
        self._mode_buttons: dict[str, QPushButton] = {}
        self._mouse_state: dict[str, bool] = {}

        self._closing = False
        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(600)
        self._save_timer.timeout.connect(self._save_now)

        self._mouse_timer = QTimer(self)
        self._mouse_timer.setInterval(40)
        self._mouse_timer.timeout.connect(self._poll_mouse_triggers)

        self._engine = Engine(self)
        self._hotkeys = HotkeyManager(self)

        self._build_ui()
        self._wire_signals()
        self._load_session()
        self._install_icons()

    # ------------------------------------------------------------------ build
    def _build_ui(self) -> None:
        root = QWidget()
        root.setObjectName("Root")
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(root)
        self.setCentralWidget(scroll)
        outer = _WorkspaceLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        accent = QFrame()
        accent.setObjectName("AccentStrip")
        accent.setFixedHeight(3)
        outer.addWidget(accent)

        outer.addWidget(self._build_mode_bar())
        content = QHBoxLayout()
        content.setSpacing(0)
        outer.addLayout(content, 1)
        content.addWidget(self.rail)
        work = QVBoxLayout()
        work.setSpacing(0)
        content.addLayout(work, 1)
        self.header = self._build_header()
        work.addWidget(self.header)

        self.stack = QStackedWidget()
        self.click_page = self._build_click_page()
        self.workflow_page = WorkflowPage(self.workspace, self._provide_target)
        self.flow_page = self.workflow_page.flow_page
        self.script_page = self.workflow_page.script_page
        self.macro_page = MacroPage(self.workspace, self._provide_target)
        self.sync_page = SyncPage(self.workspace)
        self.stack.addWidget(self.click_page)
        self.stack.addWidget(self.workflow_page)
        self.stack.addWidget(self.macro_page)
        self.stack.addWidget(self.sync_page)
        self.projection = Projection()
        self.stack.addWidget(self.projection)
        work.addWidget(self.stack, 1)
        outer.addWidget(self._build_footer())

    def _build_mode_bar(self) -> QWidget:
        from .ornaments import Ribbon

        bar = QFrame()
        bar.setObjectName("ModeBar")
        bar.setFixedHeight(64)
        layout = QHBoxLayout(bar)
        layout.setContentsMargins(0, 0, 16, 0)
        layout.addWidget(theme.Masthead())
        self.page_title = QLabel()
        self.page_title.setObjectName("PageTitle")
        layout.addWidget(self.page_title)
        self.rail = QFrame()
        self.rail.setObjectName("Rail")
        rail = QVBoxLayout(self.rail)
        rail.setContentsMargins(4, 10, 4, 8)
        rail.setSpacing(6)
        group = QButtonGroup(self)
        group.setExclusive(True)
        for key, label in (
            ("click", tr("连点器")),
            ("workflow", tr("工作流")),
            ("macro", tr("宏")),
            ("sync", tr("键鼠同步")),
            ("projection", projection_label("屏幕投射", "Project")),
        ):
            button = Navigation(key, label)
            group.addButton(button)
            rail.addWidget(button)
            self._mode_buttons[key] = button
            button.clicked.connect(lambda _checked=False, m=key: self._set_mode(m))
        self._mode_buttons["click"].setChecked(True)
        rail.addStretch(1)
        layout.addWidget(Ribbon(), 1)
        self.theme_combo = QComboBox()
        self.theme_combo.setToolTip(tr("界面主题"))
        for key, (name, values, _) in theme.THEMES.items():
            tile = QPixmap(16, 16)
            tile.fill(QColor("#" + values.split()[6]))
            self.theme_combo.addItem(QIcon(tile), tr(name), key)
        self.theme_combo.setCurrentIndex(self.theme_combo.findData(theme.current))
        self.theme_combo.currentIndexChanged.connect(self._change_theme)
        layout.addWidget(self.theme_combo)
        layout.addSpacing(6)
        self.language_combo = QComboBox()
        self.language_combo.setToolTip("Language")
        for key, name in preferences.LANGUAGES.items():
            self.language_combo.addItem(name, key)
        self.language_combo.setCurrentIndex(
            max(0, self.language_combo.findData(preferences.load().get("language", "zh")))
        )
        self.language_combo.activated.connect(self._change_language)
        layout.addWidget(self.language_combo)
        layout.addSpacing(6)
        self.settings_btn = QPushButton(tr("设置"))
        layout.addWidget(self.settings_btn)
        return bar

    def _change_theme(self, index):
        key = self.theme_combo.itemData(index)
        if not key:
            return
        theme.apply_theme(QApplication.instance(), key)
        refresh_icons(self)
        preferences.save(theme=key)
        self.script_page.highlighter.update_colors()
        self.flow_page.canvas.viewport().update()
        self.preview.update()

    def _change_language(self, index):
        key = self.language_combo.itemData(index)
        if key and key != preferences.load().get("language", "zh"):
            if any(
                p.is_running() for p in (self._engine, self.workflow_page, self.macro_page, self.sync_page)
            ):
                self.language_combo.setCurrentIndex(
                    self.language_combo.findData(preferences.load().get("language", "zh"))
                )
                QMessageBox.information(self, "Language", tr("请停止运行后再切换语言"))
                return
            preferences.save(language=key)
            QTimer.singleShot(0, lambda: self._reload_language(key))

    def _reload_language(self, key):
        from ..i18n import set_language

        self._save_now()
        self._hotkeys.clear()
        self._stop_preview()
        set_language(key)
        app = QApplication.instance()
        window = MainWindow()
        window.restoreGeometry(self.saveGeometry())
        window.splitter.restoreState(self.splitter.saveState())
        window.side_tabs.setCurrentIndex(self.side_tabs.currentIndex())
        index = window.window_combo.findData(self._selected_hwnd())
        if index >= 0:
            window.window_combo.setCurrentIndex(index)
        window._refresh_rule_list(self._current_rule_id)
        app.main_window = window
        window.show()
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.close()

    def _build_click_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(0)
        splitter = QSplitter(Qt.Horizontal)
        splitter.setChildrenCollapsible(False)
        splitter.addWidget(self._build_side_panel())
        splitter.addWidget(self._build_center_panel())
        splitter.addWidget(self._build_editor_panel())
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setStretchFactor(2, 0)
        splitter.setSizes([300, 650, 370])
        self.splitter = splitter
        layout.addWidget(splitter)
        return page

    def _build_header(self) -> QWidget:
        header = QFrame()
        header.setObjectName("Header")
        header.setFixedHeight(80)
        layout = QHBoxLayout(header)
        layout.setContentsMargins(20, 10, 20, 10)
        layout.setSpacing(12)

        self.window_combo = QComboBox()
        self.window_combo.setMinimumWidth(150)
        self.window_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.window_combo.setToolTip(tr("选择要操作的目标窗口"))
        self.refresh_btn = QPushButton(tr("刷新"))
        self.refresh_btn.setToolTip(tr("重新扫描当前打开的窗口"))
        target_wrap = QWidget()
        target_layout = QHBoxLayout(target_wrap)
        target_layout.setContentsMargins(0, 0, 0, 0)
        target_layout.setSpacing(4)
        target_layout.addWidget(self.window_combo, 1)
        target_layout.addWidget(self.refresh_btn)
        self.target_group = self._field_group(tr("目标窗口"), target_wrap)
        layout.addWidget(self.target_group, 1)

        self.backend_combo = QComboBox()
        for key, label in CAPTURE_BACKENDS.items():
            self.backend_combo.addItem(tr(label), key)
        self.backend_combo.setMinimumWidth(192)
        self.backend_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.backend_combo.setToolTip(tr("后台截图不需要窗口置顶；屏幕截图对游戏兼容性更好，但窗口必须可见"))
        self.backend_group = self._field_group(tr("截图方式"), self.backend_combo)
        layout.addWidget(self.backend_group)

        self.click_mode_combo = QComboBox()
        for key, label in CLICK_MODES.items():
            self.click_mode_combo.addItem(tr(label), key)
        self.click_mode_combo.setMinimumWidth(210)
        self.click_mode_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.click_mode_combo.setToolTip(
            tr(
                "后台点击直接向窗口发送鼠标消息，不移动光标也不抢焦点；前台点击会短暂移动真实光标，可在设置中控制是否还原鼠标位置和前台窗口"
            )
        )
        self.click_mode_group = self._field_group(tr("点击方式"), self.click_mode_combo)
        layout.addWidget(self.click_mode_group)
        self.route_label = QPushButton()
        self.route_label.setProperty("role", "primary")
        self.route_label.setToolTip(tr("多窗口自动化"))
        self.route_label.clicked.connect(lambda: self._set_mode("sync"))
        layout.addWidget(self.route_label)

        self.start_btn = QPushButton(tr("开始挂机"))
        self.start_btn.setProperty("role", "primary")
        self.start_btn.setMinimumWidth(120)
        self.start_btn.setFixedHeight(40)
        self.start_btn.setEnabled(False)

        self.multi_check = QCheckBox(tr("多窗口自动化"))
        self.multi_check.setChecked(self.workspace.sync.enabled)
        self.multi_check.toggled.connect(self._toggle_multiple)
        layout.addWidget(self.multi_check)
        self.choose_targets = QPushButton(tr("选择窗口"))
        self.choose_targets.clicked.connect(self._choose_targets)
        layout.addWidget(self.choose_targets)
        layout.addWidget(self.start_btn, 0, Qt.AlignVCenter)
        return header

    @staticmethod
    def _field_group(label_text: str, widget: QWidget) -> QWidget:
        group = QWidget()
        layout = QVBoxLayout(group)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(3)
        label = QLabel(label_text)
        label.setProperty("role", "hint")
        layout.addWidget(label)
        layout.addWidget(widget)
        return group

    def _build_side_panel(self) -> QWidget:
        from .ornaments import Panel

        panel = Panel()
        panel.setObjectName("SidePanel")
        panel.setMinimumWidth(270)
        panel.setMaximumWidth(360)
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(10, 12, 10, 10)
        layout.setSpacing(8)

        self.side_tabs = QTabWidget()
        self.side_tabs.setObjectName("SideTabs")

        rules_page = QWidget()
        rules_layout = QVBoxLayout(rules_page)
        rules_layout.setContentsMargins(0, 8, 0, 0)
        rules_layout.setSpacing(8)
        self.rule_list = QListWidget()
        self.rule_list.setObjectName("RuleList")
        self.rule_list.setSelectionMode(QListWidget.SingleSelection)
        rules_layout.addWidget(self.rule_list, 1)
        rule_buttons = QHBoxLayout()
        rule_buttons.setSpacing(6)
        self.add_rule_btn = QPushButton(tr("+ 新建规则"))
        self.duplicate_rule_btn = QPushButton(tr("复制"))
        self.duplicate_rule_btn.setProperty("role", "ghost")
        self.delete_rule_btn = QPushButton(tr("删除"))
        self.delete_rule_btn.setProperty("role", "ghost")
        rule_buttons.addWidget(self.add_rule_btn, 1)
        rule_buttons.addWidget(self.duplicate_rule_btn)
        rule_buttons.addWidget(self.delete_rule_btn)
        rules_layout.addLayout(rule_buttons)
        self.side_tabs.addTab(rules_page, tr("规则"))

        self.gallery = TemplateGallery()
        self.side_tabs.addTab(self.gallery, tr("图库"))

        log_page = QWidget()
        log_layout = QVBoxLayout(log_page)
        log_layout.setContentsMargins(0, 8, 0, 0)
        log_layout.setSpacing(6)
        self.log_view = QPlainTextEdit()
        self.log_view.setObjectName("Log")
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumBlockCount(500)
        log_layout.addWidget(self.log_view, 1)
        self.side_tabs.addTab(log_page, tr("日志"))

        layout.addWidget(self.side_tabs, 1)
        return panel

    def _build_center_panel(self) -> QWidget:
        panel = QWidget()
        panel.setObjectName("CenterPanel")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(16, 14, 16, 10)
        layout.setSpacing(10)

        top = QHBoxLayout()
        top.setSpacing(10)
        title = QLabel(tr("实时画面"))
        title.setProperty("role", "cardTitle")
        top.addWidget(title)
        self.size_label = QLabel("—")
        self.size_label.setProperty("role", "pill")
        top.addWidget(self.size_label)

        scale_label = QLabel(tr("坐标缩放"))
        scale_label.setProperty("role", "hint")
        top.addWidget(scale_label)
        self.scale_spin = QSpinBox()
        self.scale_spin.setRange(10, 400)
        self.scale_spin.setValue(int(self.config.coord_scale))
        self.scale_spin.setSuffix(" %")
        self.scale_spin.setButtonSymbols(QAbstractSpinBox.NoButtons)
        self.scale_spin.setFixedWidth(84)
        self.scale_spin.setToolTip(
            tr(
                "预览/识别坐标 × 该比例 = 实际点击坐标。\n100% 为不缩放；若点击位置呈整体比例偏移，可在此微调。"
            )
        )
        top.addWidget(self.scale_spin)
        self.scale_hint = QLabel(tr("橙色 = 实际点击落点"))
        self.scale_hint.setProperty("role", "hint")
        self.scale_hint.setStyleSheet("color:#ff9f43;")
        self.scale_hint.setVisible(int(self.config.coord_scale) != 100)
        layout.addWidget(self.scale_hint)

        top.addStretch(1)
        self.preview_check = QCheckBox(tr("实时预览"))
        top.addWidget(self.preview_check)
        layout.addLayout(top)

        self.preview = PreviewWidget()
        layout.addWidget(self.preview, 1)

        self.preview_hint = QLabel(tr("左键拖拽框选区域；右键或 Esc 取消。"))
        self.preview_hint.setProperty("role", "hint")
        self.preview_hint.setWordWrap(True)
        layout.addWidget(self.preview_hint)
        return panel

    def _build_editor_panel(self) -> QWidget:
        from .ornaments import Panel

        panel = Panel()
        panel.setObjectName("EditorPanel")
        panel.setMinimumWidth(320)
        panel.setMaximumWidth(430)
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(12, 14, 12, 12)
        layout.setSpacing(10)

        header = QHBoxLayout()
        title = QLabel(tr("规则设置"))
        title.setProperty("role", "cardTitle")
        header.addWidget(title)
        header.addStretch(1)
        auto_save = QLabel(tr("自动保存"))
        auto_save.setProperty("role", "pill")
        header.addWidget(auto_save)
        layout.addLayout(header)

        self.editor_stack = QStackedWidget()
        self.editor_stack.addWidget(self._build_empty_editor())
        self.editor = RuleEditor()
        self.editor_scroll = QScrollArea()
        self.editor_scroll.setWidgetResizable(True)
        self.editor_scroll.setWidget(self.editor)
        self.editor_stack.addWidget(self.editor_scroll)
        layout.addWidget(self.editor_stack, 1)
        return panel

    def _build_empty_editor(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.addStretch(1)
        from .ornaments import Emblem

        icon = Emblem(build_app_icon(54).pixmap(54, 54))
        layout.addWidget(icon)
        title = QLabel(tr("未选择规则"))
        title.setObjectName("EmptyTitle")
        title.setAlignment(Qt.AlignCenter)
        layout.addWidget(title)
        hint = QLabel(tr("在左侧新建或选择一条规则开始配置。"))
        hint.setObjectName("EmptyHint")
        hint.setAlignment(Qt.AlignCenter)
        hint.setWordWrap(True)
        layout.addWidget(hint)
        button = QPushButton(tr("+ 新建规则"))
        button.setProperty("role", "primary")
        button.clicked.connect(self._add_rule)
        layout.addWidget(button, 0, Qt.AlignHCenter)
        layout.addStretch(1)
        return page

    def _build_footer(self) -> QWidget:
        footer = QFrame()
        footer.setObjectName("Footer")
        footer.setFixedHeight(44)
        layout = QHBoxLayout(footer)
        layout.setContentsMargins(18, 0, 18, 0)
        layout.setSpacing(10)

        self.credit = QLabel("Made by：Kakey | QQ：1284791072")
        self.credit.setProperty("role", "hint")
        self.credit.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(self.credit)
        self.status_dot = QLabel()
        self.status_dot.setFixedSize(9, 9)
        self.status_dot.setStyleSheet(f"background-color:{ACCENT};border-radius:4px;")
        layout.addWidget(self.status_dot)
        self.status_label = QLabel(tr("已停止"))
        self.status_label.setProperty("role", "muted")
        layout.addWidget(self.status_label)
        self.separator = separator = QFrame()
        separator.setFixedSize(1, 14)
        separator.setStyleSheet("background-color:#2a3040;")
        layout.addWidget(separator)
        self.stats_label = QLabel(tr("点击 0 次 · 识别 0.0 次/秒"))
        self.stats_label.setProperty("role", "hint")
        layout.addWidget(self.stats_label)
        from .ornaments import Ribbon

        layout.addWidget(Ribbon(True), 1)
        self.active_label = QLabel()
        self.active_label.setProperty("role", "accent")
        self.active_label.setMaximumWidth(320)
        layout.addWidget(self.active_label)
        self.stop_all_button = QPushButton(tr("全部停止"))
        self.stop_all_button.setProperty("role", "danger")
        self.stop_all_button.clicked.connect(self._stop_all)
        self.stop_all_button.hide()
        layout.addWidget(self.stop_all_button)
        self.activity_timer = QTimer(self)
        self.activity_timer.timeout.connect(self._refresh_activity)
        self.activity_timer.start(200)
        self.hotkey_label = QLabel(tr("F8 启动 · F9 停止"))
        self.hotkey_label.setProperty("role", "hint")
        layout.addWidget(self.hotkey_label)
        return footer

    # ------------------------------------------------------------------ wiring
    def _wire_signals(self) -> None:
        self.window_combo.currentIndexChanged.connect(self._on_window_changed)
        self.refresh_btn.clicked.connect(lambda: self._refresh_windows())
        self.backend_combo.currentIndexChanged.connect(self._on_backend_changed)
        self.click_mode_combo.currentIndexChanged.connect(self._on_click_mode_changed)
        self.start_btn.clicked.connect(self._toggle_engine)
        self.settings_btn.clicked.connect(self._open_settings)
        self.preview_check.toggled.connect(self._on_preview_toggled)

        self.rule_list.currentItemChanged.connect(self._on_rule_selected)
        self.rule_list.itemChanged.connect(self._on_rule_item_changed)
        self.add_rule_btn.clicked.connect(self._add_rule)
        self.duplicate_rule_btn.clicked.connect(self._duplicate_rule)
        self.delete_rule_btn.clicked.connect(self._delete_rule)

        self.editor.changed.connect(self._on_editor_changed)
        self.editor.request_pick.connect(self._begin_pick)
        self.editor.import_requested.connect(self._import_template_for_rule)
        self.editor.crop_requested.connect(lambda: self._begin_pick("template"))

        self.gallery.template_activated.connect(self._on_template_activated)
        self.gallery.imported.connect(self._on_templates_imported)
        self.gallery.renamed.connect(self._on_template_renamed)
        self.gallery.deleted.connect(self._on_template_deleted)
        self.gallery.changed.connect(self._on_gallery_changed)
        self.gallery.crop_requested.connect(lambda: self._begin_pick("template"))

        self.scale_spin.valueChanged.connect(self._on_coord_scale_changed)

        self.preview.region_selected.connect(self._on_region_selected)
        self.preview.point_selected.connect(self._on_point_selected)
        self.preview.selection_cancelled.connect(self._on_selection_cancelled)

        self._engine.sig_state.connect(self._on_engine_state)
        self._engine.sig_log.connect(self._on_engine_log)
        self._engine.sig_detection.connect(self._on_engine_detection)
        self._engine.sig_click.connect(self._on_engine_click)
        self._engine.sig_stats.connect(self._on_engine_stats)
        self._hotkeys.triggered.connect(self._on_hotkey)
        self.sync_page.edit_pause.connect(self._edit_pause)
        self.sync_page._engine.state_changed.connect(
            lambda _: self._register_hotkeys() if not self._closing else None
        )

        self.workflow_page.changed.connect(self._schedule_save)
        self.workflow_page.log.connect(self._log)
        self.workflow_page.gallery_changed.connect(self.gallery.refresh)
        self.macro_page.changed.connect(self._on_macro_changed)
        self.macro_page.log.connect(self._log)
        self.sync_page.changed.connect(self._routing_changed)
        self.sync_page.log.connect(self._log)

    def _load_session(self) -> None:
        for combo, value in (
            (self.backend_combo, self.config.capture_backend),
            (self.click_mode_combo, self.config.click_mode),
        ):
            index = combo.findData(value)
            if index >= 0:
                combo.blockSignals(True)
                combo.setCurrentIndex(index)
                combo.blockSignals(False)
        self.preview_check.blockSignals(True)
        self.preview_check.setChecked(self.config.preview_enabled)
        self.preview_check.blockSignals(False)
        self.preview.set_coord_scale(self.config.coord_scale)
        self.scale_hint.setVisible(self.config.coord_scale != 100)

        self._refresh_gallery()
        first = self.rules[0].id if self.rules else None
        self._refresh_rule_list(select_id=first)
        self._refresh_windows()
        self._register_hotkeys()
        self._mouse_timer.start()
        mode = self.workspace.active_mode
        if mode not in self._mode_buttons:
            mode = "click"
        self._set_mode(mode)
        self._log(tr("配置已加载"))
        if not self.rules:
            self._log(tr("还没有规则：点击左侧「+ 新建规则」开始。"))

    # ----------------------------------------------------------------- windows
    def _selected_hwnd(self) -> int:
        data = self.window_combo.currentData()
        try:
            return int(data) if data else 0
        except (TypeError, ValueError):
            return 0

    def _refresh_windows(self, preferred_title: Optional[str] = None) -> None:
        previous = self._selected_hwnd()
        self.window_combo.blockSignals(True)
        self.window_combo.clear()
        self.window_combo.addItem(tr("— 选择目标窗口 —"), None)
        windows = winapi.list_windows()
        for window in windows:
            self.window_combo.addItem(window.title, window.hwnd)
            index = self.window_combo.count() - 1
            self.window_combo.setItemData(index, tr("窗口类：{0}", window.class_name), Qt.ToolTipRole)

        target = 0
        if previous:
            index = self.window_combo.findData(previous)
            if index > 0:
                target = index
        if target == 0:
            title = preferred_title if preferred_title is not None else self.config.window_title
            if title:
                for index in range(1, self.window_combo.count()):
                    if self.window_combo.itemText(index) == title:
                        target = index
                        break
        self.window_combo.setCurrentIndex(target)
        self.window_combo.blockSignals(False)
        self._on_window_changed(target)

    def _on_window_changed(self, _index: int) -> None:
        hwnd = self._selected_hwnd()
        if hwnd and winapi.is_window(hwnd):
            title = winapi.get_window_title(hwnd)
            if title:
                self.config.window_title = title
            width, height = winapi.get_client_size(hwnd)
            if width > 0 and height > 0:
                self.editor.set_view_size(width, height)
                self.size_label.setText(f"{width} × {height}")
            self.preview_hint.setText(tr("左键拖拽框选区域；右键或 Esc 取消。"))
            self.preview.clear()
            if self.editor.rule is not None:
                self.preview.set_overlay(self.editor.rule)
            if self._mode == "click":
                self._restart_preview()
            self._update_start_enabled()
            if not self._engine.is_running():
                self._set_status(tr("就绪"), ACCENT)
            self._schedule_save()
            return

        self._stop_preview()
        self.preview.clear()
        self.size_label.setText("—")
        self._update_start_enabled()
        if not self._engine.is_running():
            self._set_status(tr("未选择窗口"), ACCENT)

    def _choose_targets(self):
        from PySide6.QtWidgets import QDialog, QDialogButtonBox, QListWidget, QLineEdit

        page = self.sync_page
        if page.is_running():
            self._set_mode("sync")
            return False
        page.refresh_windows()
        dialog = QDialog(self)
        dialog.setWindowTitle(tr("多选窗口"))
        dialog.resize(540, 455)
        box = QVBoxLayout(dialog)
        search = QLineEdit()
        search.setPlaceholderText(tr("选择窗口"))
        box.addWidget(search)
        view = QListWidget()
        box.addWidget(view)
        rows = []
        for i in range(page.window_list.count()):
            src = page.window_list.item(i)
            if not src.flags() & Qt.ItemIsEnabled:
                continue
            item = src.clone()
            view.addItem(item)
            rows.append((src, item))

        def filter_rows(query):
            for _, it in rows:
                it.setHidden(query.casefold() not in it.text().casefold())

        search.textChanged.connect(filter_rows)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        box.addWidget(buttons)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)

        def count():
            n = sum(it.checkState() == Qt.Checked for _, it in rows)
            ok = buttons.button(QDialogButtonBox.Ok)
            ok.setText(tr("多选窗口") + f" · {n}")
            ok.setEnabled(n > 0)

        view.itemChanged.connect(count)
        count()
        dialog.setAttribute(Qt.WA_DeleteOnClose, False)
        accepted = dialog.exec()
        dialog.deleteLater()
        if not accepted:
            return False
        page._loading = True
        try:
            for src, it in rows:
                src.setCheckState(it.checkState())
        finally:
            page._loading = False
        page._persist_selection()
        page.broadcast_check.setChecked(True)
        page.changed.emit()
        return True

    def _toggle_multiple(self, enabled):
        if enabled and not self.workspace.sync.enabled and not self.sync_page.selected_hwnds():
            if not self._choose_targets():
                self.multi_check.setChecked(False)
            return
        self.sync_page.broadcast_check.setChecked(enabled)

    def _routing_changed(self):
        self._schedule_save()
        self._update_start_enabled()
        multi = self.workspace.sync.enabled
        self.multi_check.setChecked(multi)
        self.choose_targets.setVisible(multi or self._mode == "click")
        self.choose_targets.setText(
            tr("多选窗口") + (f" · {len(self.sync_page.selected_hwnds())}" if multi else "")
        )
        self.target_group.setVisible(not multi or self._mode == "click")
        self.header.setVisible(self._mode not in ("sync", "projection"))
        self.click_mode_group.setVisible(not multi and self._mode not in ("sync", "projection"))
        self.route_label.setText(f"× {len(self.sync_page.selected_hwnds())}" if multi else "")
        self.route_label.setVisible(multi)

    def _update_start_enabled(self) -> None:
        if self._engine.is_running():
            self.start_btn.setEnabled(True)
            return
        hwnd = self._selected_hwnd()
        self.start_btn.setEnabled(
            bool(self.sync_page.selected_hwnds())
            if self.workspace.sync.enabled
            else bool(hwnd and winapi.is_window(hwnd))
        )

    # ----------------------------------------------------------------- preview
    def _restart_preview(self) -> None:
        if self.preview.selecting:
            self.preview.cancel_select()
        self._stop_preview()
        if not self.config.preview_enabled:
            self.preview.set_paused(True)
            return
        hwnd = self._selected_hwnd()
        if not hwnd or not winapi.is_window(hwnd):
            self.preview.set_paused(False)
            return
        self.preview.set_paused(False)
        worker = PreviewWorker(
            hwnd,
            self.config.capture_backend,
            self.config.preview_interval,
            self,
        )
        worker.frame_ready.connect(self._on_preview_frame)
        worker.error.connect(self._on_preview_error)
        self._preview_worker = worker
        self._last_preview_error = ""
        worker.start()

    def _stop_preview(self) -> None:
        worker = self._preview_worker
        self._preview_worker = None
        if worker is not None:
            worker.frame_ready.disconnect()
            worker.error.disconnect()
            worker.finished.connect(worker.deleteLater)
            worker.stop()
            if not worker.isRunning():
                worker.deleteLater()

    def _on_preview_frame(self, frame) -> None:
        if self.sender() is not None and self.sender() is not self._preview_worker:
            return
        self._frame = frame
        height, width = frame.shape[:2]
        self.size_label.setText(f"{width} × {height}")
        self.editor.set_view_size(width, height)
        self.preview.set_frame(frame)
        if self._last_preview_error:
            self._last_preview_error = ""

    def _on_preview_error(self, message: str) -> None:
        self.preview.set_error(message)
        if message != self._last_preview_error:
            self._last_preview_error = message
            self._log(tr("预览截图失败：{0}", message))

    def _on_preview_toggled(self, checked: bool) -> None:
        self.config.preview_enabled = bool(checked)
        if self.preview.selecting:
            self.preview.cancel_select()
        if checked:
            self._restart_preview()
        else:
            self._stop_preview()
            self.preview.set_paused(True)
        self._schedule_save()

    def _on_backend_changed(self, _index: int) -> None:
        backend = self.backend_combo.currentData()
        if backend == self.config.capture_backend:
            return
        self.config.capture_backend = backend
        self._restart_preview()
        self._schedule_save()

    def _on_click_mode_changed(self, _index: int) -> None:
        mode = self.click_mode_combo.currentData()
        if mode == self.config.click_mode:
            return
        self.config.click_mode = mode
        if mode == "foreground":
            self._log(tr("前台模拟点击会短暂移动鼠标，请避免同时操作鼠标。"))
        self._schedule_save()

    def _on_coord_scale_changed(self, value: int) -> None:
        self.config.coord_scale = int(value)
        self.preview.set_coord_scale(value)
        self.scale_hint.setVisible(int(value) != 100)
        if self._engine.is_running():
            self._engine.set_coord_scale(value)
        self._schedule_save()

    # ----------------------------------------------------------------- selection
    def _begin_pick(self, mode: str) -> None:
        if self._frame is None:
            QMessageBox.information(
                self, tr("框选"), tr("还没有实时画面。\n请先选择目标窗口，并确认预览截图正常。")
            )
            return
        if mode == "region" and self.editor.rule is None:
            QMessageBox.information(self, tr("框选"), tr("请先在左侧选中一条规则。"))
            return
        self._pending_action = mode
        self._frozen_frame = self._frame
        self.preview.set_matches([])
        self.preview.start_select("point" if mode == "point" else "region")
        if mode == "template":
            self._set_preview_hint(tr("在画面上拖拽框选模板区域；右键或 Esc 取消。"))
        elif mode == "region":
            self._set_preview_hint(tr("在画面上拖拽框选规则区域；右键或 Esc 取消。"))
        else:
            self._set_preview_hint(tr("在画面上单击取点；右键或 Esc 取消。"))

    def _on_region_selected(self, region) -> None:
        action = self._pending_action
        frame = self._frozen_frame
        self._pending_action = None
        self._frozen_frame = None
        self._set_preview_hint(tr("左键拖拽框选区域；右键或 Esc 取消。"))
        if action == "template":
            self._save_template_from_region(tuple(region), frame)
        elif action == "region" and self.editor.rule is not None:
            self.editor.apply_region(tuple(region))
            self.preview.set_overlay(self.editor.rule)

    def _on_point_selected(self, x: int, y: int) -> None:
        action = self._pending_action
        self._pending_action = None
        self._frozen_frame = None
        self._set_preview_hint(tr("左键拖拽框选区域；右键或 Esc 取消。"))
        if action == "point" and self.editor.rule is not None:
            self.editor.apply_point(x, y)
            self.preview.set_overlay(self.editor.rule)

    def _on_selection_cancelled(self) -> None:
        self._pending_action = None
        self._frozen_frame = None
        self._set_preview_hint(tr("左键拖拽框选区域；右键或 Esc 取消。"))

    def _set_preview_hint(self, text: str) -> None:
        self.preview_hint.setText(text)

    def _save_template_from_region(self, region, frame) -> None:
        if frame is None:
            return
        height, width = frame.shape[:2]
        x, y, w, h = region
        x0 = min(max(0, x), width)
        y0 = min(max(0, y), height)
        x1 = min(max(x0, x + w), width)
        y1 = min(max(y0, y + h), height)
        if x1 - x0 < 4 or y1 - y0 < 4:
            QMessageBox.information(self, tr("截取模板"), tr("框选区域太小，请重新框选。"))
            return
        image = frame[y0:y1, x0:x1].copy()
        name = tr("模板_{0}", datetime.now().strftime("%Y%m%d_%H%M%S"))
        try:
            filename = storage.save_template_image(image, name)
        except Exception as exc:
            QMessageBox.warning(self, tr("截取模板"), tr("保存模板失败：{0}", exc))
            return
        self._refresh_gallery()
        self._log(tr("已保存模板：{0}", filename))

        rule = self.editor.rule
        if rule is not None:
            rule.template = filename
            if rule.type not in ("template_click", "template_watch"):
                rule.type = "template_click"
            self.editor.set_rule(rule)
            self._refresh_rule_item(rule)
            self._push_rules_to_engine()
            self._schedule_save()
            self._log(tr("模板已应用到规则「{0}」", rule.name))

    # ------------------------------------------------------------------ rules
    def _find_rule(self, rule_id: str) -> Optional[Rule]:
        for rule in self.rules:
            if rule.id == rule_id:
                return rule
        return None

    def _rule_icon(self, rule_type: str) -> QIcon:
        if rule_type in self._rule_icons:
            return self._rule_icons[rule_type]
        color = RULE_TYPES.get(rule_type, (None, None, "#8b94a7"))[2]
        pixmap = QPixmap(12, 12)
        pixmap.fill(Qt.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(color))
        painter.drawRoundedRect(QRectF(1, 1, 10, 10), 3, 3)
        painter.end()
        icon = QIcon(pixmap)
        self._rule_icons[rule_type] = icon
        return icon

    def _refresh_rule_list(self, select_id: Optional[str] = None) -> None:
        if select_id is None:
            select_id = self._current_rule_id
        self._refreshing_rules = True
        self.rule_list.clear()
        for rule in self.rules:
            item = QListWidgetItem(rule.name or tr("未命名"))
            item.setData(Qt.UserRole, rule.id)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked if rule.enabled else Qt.Unchecked)
            item.setIcon(self._rule_icon(rule.type))
            item.setToolTip(f"{rule.description()} · {tr('启用') if rule.enabled else tr('（停用）')}")
            self.rule_list.addItem(item)
        self._refreshing_rules = False

        if self.rules:
            target = None
            for index in range(self.rule_list.count()):
                item = self.rule_list.item(index)
                if select_id and item.data(Qt.UserRole) == select_id:
                    target = item
                    break
            if target is None:
                target = self.rule_list.item(0)
            self.rule_list.setCurrentItem(target)
        else:
            self.editor_stack.setCurrentIndex(0)

    def _refresh_rule_item(self, rule: Rule) -> None:
        for index in range(self.rule_list.count()):
            item = self.rule_list.item(index)
            if item.data(Qt.UserRole) != rule.id:
                continue
            self._refreshing_rules = True
            item.setText(rule.name or tr("未命名"))
            item.setCheckState(Qt.Checked if rule.enabled else Qt.Unchecked)
            item.setIcon(self._rule_icon(rule.type))
            item.setToolTip(f"{rule.description()} · {tr('启用') if rule.enabled else tr('（停用）')}")
            self._refreshing_rules = False
            break

    def _on_rule_selected(self, item, _previous) -> None:
        if self._refreshing_rules:
            return
        if item is None:
            self._current_rule_id = None
            self.editor_stack.setCurrentIndex(0)
            self.preview.set_overlay(None)
            self.preview.set_matches([])
            return
        rule = self._find_rule(item.data(Qt.UserRole))
        if rule is None:
            return
        if self.preview.selecting:
            self.preview.cancel_select()
        self._current_rule_id = rule.id
        self.editor.set_rule(rule)
        self.editor.refresh_templates(storage.list_templates())
        self.editor_stack.setCurrentIndex(1)
        self.editor_scroll.verticalScrollBar().setValue(0)
        self.preview.set_overlay(rule)
        self.preview.set_matches(self._last_detections.get(rule.id, []))

    def _on_rule_item_changed(self, item: QListWidgetItem) -> None:
        if self._refreshing_rules:
            return
        rule = self._find_rule(item.data(Qt.UserRole))
        if rule is None:
            return
        enabled = item.checkState() == Qt.Checked
        if enabled == rule.enabled:
            return
        rule.enabled = enabled
        if self.editor.rule is rule:
            self.editor.sync_enabled(enabled)
        self._push_rules_to_engine()
        self._schedule_save()

    def _add_rule(self) -> None:
        default = Rect(0, 0, 0, 0)
        rule = Rule(name=tr("规则 {0}", len(self.rules) + 1), region=default)
        self.rules.append(rule)
        self._refresh_rule_list(select_id=rule.id)
        self._push_rules_to_engine()
        self._schedule_save()
        self._log(tr("已新建规则「{0}」", rule.name))

    def _duplicate_rule(self) -> None:
        source = self.editor.rule
        if source is None:
            return
        clone = copy.deepcopy(source)
        clone.id = uuid.uuid4().hex[:10]
        clone.name = tr("{0} 副本", source.name)
        index = self.rules.index(source) + 1
        self.rules.insert(index, clone)
        self._refresh_rule_list(select_id=clone.id)
        self._push_rules_to_engine()
        self._schedule_save()
        self._log(tr("已复制规则「{0}」", source.name))

    def _delete_rule(self) -> None:
        rule = self.editor.rule
        if rule is None:
            return
        answer = QMessageBox.question(
            self,
            tr("删除规则"),
            tr("确定删除规则「{0}」？", rule.name),
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return
        index = self.rules.index(rule)
        self.rules.remove(rule)
        next_id = None
        if self.rules:
            next_rule = self.rules[min(index, len(self.rules) - 1)]
            next_id = next_rule.id
        self._current_rule_id = next_id
        self._refresh_rule_list(select_id=next_id)
        self._push_rules_to_engine()
        self._schedule_save()
        self._log(tr("已删除规则「{0}」", rule.name))

    def _on_editor_changed(self) -> None:
        rule = self.editor.rule
        if rule is None:
            return
        self._refresh_rule_item(rule)
        if self._current_rule_id == rule.id:
            self.preview.set_overlay(rule)
            if rule.type not in ("template_click", "template_watch"):
                self._last_detections.pop(rule.id, None)
                self.preview.set_matches([])
        self._push_rules_to_engine()
        self._schedule_save()

    def _push_rules_to_engine(self) -> None:
        if self._engine.is_running():
            self._engine.set_rules(self.rules)

    # ----------------------------------------------------------------- gallery
    def _refresh_gallery(self) -> None:
        self.gallery.refresh()
        self.editor.refresh_templates(storage.list_templates())

    def _on_gallery_changed(self) -> None:
        self.editor.refresh_templates(storage.list_templates())

    def _on_templates_imported(self, names) -> None:
        self.editor.refresh_templates(storage.list_templates())
        if names:
            self._log(tr("已导入 {0} 个模板", len(names)))

    def _on_template_activated(self, filename: str) -> None:
        if self.editor.rule is None:
            QMessageBox.information(self, tr("应用模板"), tr("请先在「规则」标签中选中一条规则。"))
            return
        self._apply_template_to_rule(filename)
        self.side_tabs.setCurrentIndex(0)

    def _apply_template_to_rule(self, filename: str) -> None:
        rule = self.editor.rule
        if rule is None:
            return
        self.editor.refresh_templates(storage.list_templates())
        rule.template = filename
        if rule.type not in ("template_click", "template_watch"):
            rule.type = "template_click"
        self.editor.set_rule(rule)
        self._refresh_rule_item(rule)
        self.preview.set_overlay(rule)
        self._push_rules_to_engine()
        self._schedule_save()
        self._log(tr("已为规则「{0}」设置模板 {1}", rule.name, filename))

    def _import_template_for_rule(self) -> None:
        names = self.gallery.import_dialog()
        if names and self.editor.rule is not None:
            self._apply_template_to_rule(names[0])

    def _on_template_renamed(self, old: str, new: str) -> None:
        changed = False
        for rule in self.rules:
            if rule.template == old:
                rule.template = new
                changed = True
        for flow in self.workspace.flows:
            for node in flow.nodes:
                if old in node.params.get("template", "").split("|"):
                    node.params["template"] = "|".join(
                        new if s == old else s for s in node.params["template"].split("|")
                    )
                    doc = self.workspace.script(flow.id)
                    if doc and doc.dirty != "script":
                        doc.dirty = "graph"
                    changed = True
        if changed:
            inspector = self.flow_page.inspector
            inspector.set_node(inspector._node)
            self.flow_page.canvas.viewport().update()
            self.flow_page._record()
            flow = self.workflow_page.current()
            if self.workspace.workflow_view == "script" and self.workspace.script(flow.id).dirty == "graph":
                workflows.render(self.workspace, flow)
                self.script_page.show_doc()
        if self.editor.rule is not None and self.editor.rule.template == new:
            self.editor.refresh_templates(storage.list_templates())
        if changed:
            self._push_rules_to_engine()
            self._schedule_save()
            self._log(tr("模板已重命名：{0} → {1}", old, new))

    def _on_template_deleted(self, filename: str) -> None:
        affected = []
        for rule in self.rules:
            if rule.template == filename:
                rule.template = ""
                affected.append(rule.name)
        if affected:
            self.editor.refresh_templates(storage.list_templates())
            self._push_rules_to_engine()
            self._schedule_save()
            self._log(tr("模板已删除，以下规则需要重新选择模板：") + "、".join(affected))

    # ------------------------------------------------------------------ engine
    def _toggle_engine(self) -> None:
        if self._engine.is_running():
            self._engine.stop()
        else:
            self._start_engine()

    def _start_engine(self) -> None:
        if self._engine.is_running():
            return
        hwnd = self._selected_hwnd()
        multiple = self.workspace.sync.enabled
        targets = self.sync_page.selected_hwnds() if multiple else None
        if multiple and not targets:
            QMessageBox.warning(self, tr("无法启动"), tr("请先勾选被控窗口"))
            return
        if targets and hwnd not in targets:
            hwnd = targets[0]
            if self.window_combo.findData(hwnd) < 0:
                self._refresh_windows()
            self.window_combo.setCurrentIndex(self.window_combo.findData(hwnd))
        if not hwnd or not winapi.is_window(hwnd):
            QMessageBox.warning(self, tr("无法启动"), tr("请先选择一个有效的目标窗口。"))
            return
        if not any(rule.enabled for rule in self.rules):
            QMessageBox.warning(self, tr("无法启动"), tr("没有启用的规则，请先新建或启用一条规则。"))
            return

        skipped: list[str] = []
        runnable = 0
        for rule in self.rules:
            if not rule.enabled:
                continue
            if rule.type in ("template_click", "template_watch"):
                if not rule.template or not (TEMPLATE_DIR / rule.template).exists():
                    skipped.append(rule.name)
                    continue
            runnable += 1
        if runnable == 0:
            QMessageBox.warning(
                self,
                tr("无法启动"),
                tr("启用的规则都缺少模板图片。请先在「图库」导入或截取模板。"),
            )
            return
        if skipped:
            self._log(tr("以下规则缺少模板，本次将跳过：") + "、".join(skipped))

        if self.preview.selecting:
            self.preview.cancel_select()
        if winapi.is_minimized(hwnd):
            self._log(tr("窗口最小化时暂停识图，后台定点与区域点击仍会发送。"))
        self._last_detections.clear()
        self.preview.set_matches([])

        if self._engine.start(
            hwnd,
            self.rules,
            self.config.capture_backend,
            "background" if multiple else self.config.click_mode,
            self.config.restore_cursor,
            self.config.restore_focus,
            self.config.coord_scale,
            hwnds=targets,
        ):
            self._set_controls_running(True)
            self._set_status(tr("正在启动…"), ACCENT)
            self.stats_label.setText(tr("点击 0 次 · 识别 0.0 次/秒"))
            backend = tr(CAPTURE_BACKENDS.get(self.config.capture_backend, self.config.capture_backend))
            click_mode = (
                tr(CLICK_MODES["background"]) + f" × {len(targets)}"
                if targets
                else tr(CLICK_MODES.get(self.config.click_mode, self.config.click_mode))
            )
            self._log(tr("截图方式：{0}；点击方式：{1}", backend, click_mode))
            if self.config.coord_scale != 100:
                self._log(tr("坐标缩放 {0}%：预览中的橙色标记是实际点击位置。", self.config.coord_scale))
            if not multiple and self.config.click_mode == "foreground":
                self._log(tr("前台点击会短暂移动鼠标，请将本工具移开，确保目标窗口可见。"))
                if self.config.restore_cursor:
                    self._log(tr("已开启鼠标位置还原。"))
                if self.config.restore_focus:
                    self._log(tr("已开启前台窗口还原，尽量不影响你在其他窗口的键盘输入。"))
                if self.config.coord_scale != 100:
                    self._log(tr("注意：前台点击通常应保持坐标缩放 100%，仅在整体比例偏移时调整。"))
            else:
                self._log(tr("部分应用可能忽略后台消息。"))
        self._schedule_save()

    def _set_controls_running(self, running: bool) -> None:
        self.multi_check.setEnabled(not running)
        self.choose_targets.setEnabled(not running)
        self.sync_page.broadcast_check.setEnabled(not running)
        self.window_combo.setEnabled(not running)
        self.refresh_btn.setEnabled(not running)
        self.backend_combo.setEnabled(not running)
        self.click_mode_combo.setEnabled(not running)
        self.start_btn.setText(tr("停止挂机") if running else tr("开始挂机"))
        self.start_btn.setProperty("role", "danger" if running else "primary")
        self.start_btn.style().unpolish(self.start_btn)
        self.start_btn.style().polish(self.start_btn)
        self.start_btn.setEnabled(True)
        if not running:
            self._update_start_enabled()

    def _on_engine_state(self, running: bool) -> None:
        self._set_controls_running(running)
        if running:
            self._set_status(tr("挂机运行中"), GREEN)
        else:
            self._set_status(tr("已停止"), ACCENT)
            self._last_detections.clear()
            self.preview.set_matches([])

    def _on_engine_log(self, message: str) -> None:
        self._log(message)

    def _on_engine_detection(self, rule_id: str, matches) -> None:
        self._last_detections[rule_id] = matches
        if rule_id == self._current_rule_id:
            self.preview.set_matches(matches)

    def _on_engine_click(self, _rule_id: str, x: int, y: int) -> None:
        self.preview.add_pulse(x, y)

    def _on_engine_stats(self, clicks: int, rate: float) -> None:
        self.stats_label.setText(tr("点击 {0} 次 · 识别 {1} 次/秒", clicks, f"{rate:.1f}"))

    # ----------------------------------------------------------------- hotkeys
    def _edit_pause(self):
        from PySide6.QtWidgets import QInputDialog
        from ..hotkeys import parse_hotkey

        sync = self.workspace.sync
        key, ok = QInputDialog.getText(
            self, tr("暂停或继续同步"), "F10  /  Ctrl+Alt+P", text=sync.pause_key.upper()
        )
        if not ok:
            return
        key = key.strip().lower()
        old = sync.pause_key
        if not parse_hotkey(key):
            QMessageBox.warning(self, tr("热键设置"), tr("“{0}”不是有效组合键", key))
            return
        sync.pause_key = key
        error = self._register_hotkeys(False, True)
        if error:
            sync.pause_key = old
        self._register_hotkeys(False)
        if error:
            QMessageBox.warning(self, tr("热键设置"), error)
            return
        self.sync_page.pause_key.setText(tr("暂停") + " · " + key.upper() + " ▾")
        self._schedule_save()

    def _register_hotkeys(self, log_errors: bool = True, probe=False) -> Optional[str]:
        mapping: dict[str, str] = {
            "start": self.config.hotkey_start,
            "stop": self.config.hotkey_stop,
        }
        for combo, macro_id in self.macro_page.triggers().items():
            if combo:
                mapping[f"macro:{macro_id}"] = combo
        if probe or self.sync_page.is_running():
            mapping["sync_pause"] = self.workspace.sync.pause_key
        error = self._hotkeys.rebind(mapping)
        self.sync_page.set_app_hotkeys(
            self.config.hotkey_start,
            self.config.hotkey_stop,
            extra=[combo for combo in mapping.values() if combo],
        )
        if error:
            if log_errors:
                self._log(tr("全局热键部分不可用：{0}", error))
            self.hotkey_label.setText(tr("部分热键未启用"))
        else:
            self._refresh_hotkey_label()
        return error

    def _refresh_hotkey_label(self) -> None:
        start = self.config.hotkey_start.upper() if self.config.hotkey_start else "—"
        stop = self.config.hotkey_stop.upper() if self.config.hotkey_stop else "—"
        self.hotkey_label.setText(tr("{0} 启动 · {1} 停止", start, stop))

    def _on_hotkey(self, action: str) -> None:
        if self._closing or (action != "stop" and QApplication.activeModalWidget() is not None):
            return
        if action == "sync_pause":
            self.sync_page.toggle_pause()
        elif action == "start":
            self._start_active()
        elif action == "stop":
            self._stop_all()
        elif action.startswith("macro:"):
            self.macro_page.trigger(action.split(":", 1)[1])

    def _start_active(self) -> None:
        if self._mode == "click":
            if not self._engine.is_running():
                self._start_engine()
        elif self._mode == "workflow":
            if not self.workflow_page.is_running():
                self.workflow_page.run_workflow()
            elif self.workflow_page._runner.control.paused:
                self.workflow_page.pause()
        elif self._mode == "macro":
            self.macro_page.test_current()
        elif self._mode == "sync":
            self.sync_page.start_sync()

    def _refresh_activity(self):
        engines = {
            "click": self._engine,
            "workflow": self.workflow_page,
            "macro": self.macro_page,
            "sync": self.sync_page,
            "projection": self.projection,
        }
        active = [self._mode_buttons[m].text() for m, engine in engines.items() if engine.is_running()]
        for key, engine in engines.items():
            btn = self._mode_buttons[key]
            running = bool(engine.is_running())
            if btn.property("running") != running:
                btn.setProperty("running", running)
                btn.update()
        names = " · ".join(active)
        if self.sync_page.is_running() and self.sync_page._engine.paused:
            names += " (" + tr("已暂停") + ")"
        self.active_label.setToolTip(names)
        self.active_label.setText(self.active_label.fontMetrics().elidedText(names, Qt.ElideRight, 315))
        self.stop_all_button.setVisible(bool(active))

    def _stop_all(self) -> None:
        # Request cancellation on every worker before waiting on any one.
        self._engine._stop_event.set()
        self.workflow_page._runner._stop_event.set()
        for player in self.macro_page._players.values():
            player._stop_event.set()
        self.projection.stop()
        self.sync_page.stop_sync()
        if self._engine.is_running():
            self._engine.stop()
        self.workflow_page.stop()
        self.macro_page.stop_all()

    def _poll_mouse_triggers(self) -> None:
        if (
            QApplication.activeModalWidget()
            or winapi.window_pid(winapi.get_foreground_window()) == winapi._current_pid()
        ):
            return
        mapping = self.macro_page.mouse_triggers()
        if not mapping:
            return
        for token, macro_id in mapping.items():
            vk = MOUSE_KEYS.get(token)
            if vk is None:
                continue
            down = input_keys.async_key_down(vk)
            was = self._mouse_state.get(token, False)
            self._mouse_state[token] = down
            if down and not was:
                self.macro_page.trigger(macro_id, from_mouse=True)

    # --------------------------------------------------------------- multi-page
    def _set_mode(self, mode: str) -> None:
        if mode not in self._mode_buttons:
            mode = "click"
        self._mode = mode
        self.page_title.setText(self._mode_buttons[mode].text())
        self.workspace.active_mode = mode
        index = {"click": 0, "workflow": 1, "macro": 2, "sync": 3, "projection": 4}[mode]
        self.stack.setCurrentIndex(index)
        for key, button in self._mode_buttons.items():
            button.blockSignals(True)
            button.setChecked(key == mode)
            button.blockSignals(False)
        is_click = mode == "click"
        self.backend_group.setVisible(mode in ("click", "workflow"))
        self._routing_changed()
        self.start_btn.setVisible(is_click)
        for widget in (self.status_dot, self.status_label, self.stats_label, self.separator):
            widget.setVisible(is_click)
        if is_click:
            self._restart_preview()
        else:
            self._stop_preview()
            self.preview.set_paused(True)
        if mode == "workflow" and not getattr(self, "_fitted", False):
            self._fitted = True
            QTimer.singleShot(0, self.flow_page.canvas.zoom_to_fit)
        if mode == "sync":
            self.sync_page.on_shown()
        self._schedule_save()

    def _provide_target(self) -> tuple[Optional[RuntimeTarget], float, str]:
        hwnd = self._selected_hwnd()
        valid = []
        if self.workspace.sync.enabled:
            valid = self.sync_page.selected_hwnds()
            if not valid:
                return None, 1.0, tr("请先勾选被控窗口")
            hwnd = valid[0]
            sink = SyncSink(valid)
            label = tr("× {0} · 后台静默", len(valid))
        else:
            if not hwnd or not winapi.is_window(hwnd):
                return None, 1.0, tr("请先在顶部选择目标窗口")
            sink = SingleSink(
                hwnd,
                self.config.click_mode,
                self.config.restore_cursor,
                self.config.restore_focus,
            )
            mode_text = tr("前台物理") if self.config.click_mode == "foreground" else tr("后台消息")
            label = f"{winapi.get_window_title(hwnd)} · {mode_text}"
        target = RuntimeTarget(
            sink=sink,
            hwnd=hwnd,
            backend=self.config.capture_backend,
            label=label,
            extra_hwnds=valid,
        )
        return target, max(10, self.config.coord_scale) / 100.0, ""

    def _on_macro_changed(self) -> None:
        self._register_hotkeys(log_errors=False)
        self._schedule_save()

    def _install_icons(self):
        macro, flow, sync = self.macro_page, self.workflow_page, self.sync_page
        for key, buttons in {
            "settings": [self.settings_btn],
            "refresh": [self.refresh_btn, sync.refresh_btn],
            "delete": [self.delete_rule_btn, macro.del_btn, macro.action_del_btn, self.gallery.delete_btn],
            "copy": [self.duplicate_rule_btn, macro.dup_btn],
            "edit": [self.gallery.rename_btn, macro.action_edit_btn],
            "up": [macro.action_up_btn],
            "down": [macro.action_down_btn],
            "import": [flow.import_btn],
            "export": [flow.export_btn],
            "step": [flow.step_btn],
            "record": [flow.record_btn],
            "eye": [flow.preview_btn],
            "more": [flow.more],
            "undo": [self.flow_page.undo_button],
            "redo": [self.flow_page.redo_button],
            "fit": [self.flow_page.fit_btn],
        }.items():
            for btn in buttons:
                icon_button(btn, key)
        self.flow_page.undo_button.setToolTip(projection_label("撤销", "Undo") + " · Ctrl+Z")
        self.flow_page.redo_button.setToolTip(projection_label("重做", "Redo") + " · Ctrl+Y")

    def _open_settings(self) -> None:
        values = SettingsDialog.ask(
            self,
            self.config.hotkey_start,
            self.config.hotkey_stop,
            self.config.preview_interval,
            self.config.preview_enabled,
            self.config.restore_cursor,
            self.config.restore_focus,
        )
        if not values:
            return
        old_start = self.config.hotkey_start
        old_stop = self.config.hotkey_stop
        self.config.hotkey_start = values["hotkey_start"]
        self.config.hotkey_stop = values["hotkey_stop"]
        changed = (old_start, old_stop) != (self.config.hotkey_start, self.config.hotkey_stop)
        error = self._register_hotkeys(log_errors=False) if changed else None
        if error:
            self.config.hotkey_start = old_start
            self.config.hotkey_stop = old_stop
            self._register_hotkeys(log_errors=False)
            QMessageBox.warning(self, tr("热键设置"), error)
            return

        refresh_preview = (self.config.preview_interval, self.config.preview_enabled) != (
            int(values["preview_interval"]), bool(values["preview_enabled"]))
        self.config.preview_interval = int(values["preview_interval"])
        self.config.preview_enabled = bool(values["preview_enabled"])
        self.config.restore_cursor = bool(values["restore_cursor"])
        self.config.restore_focus = bool(values["restore_focus"])
        if self._engine.is_running():
            self._engine.set_input_options(self.config.restore_cursor, self.config.restore_focus)
        self.preview_check.blockSignals(True)
        self.preview_check.setChecked(self.config.preview_enabled)
        self.preview_check.blockSignals(False)
        self._refresh_hotkey_label()

        if not refresh_preview:
            self._schedule_save()
            self._log(tr("设置已保存"))
            return
        if self.preview.selecting:
            self.preview.cancel_select()
        if self._mode != "click":
            self._stop_preview()
        elif self.config.preview_enabled:
            self._restart_preview()
        else:
            self._stop_preview()
            self.preview.set_paused(True)
        self._schedule_save()
        self._log(tr("设置已保存"))

    # ------------------------------------------------------------------- misc
    def _set_status(self, text: str, color: str) -> None:
        self.status_label.setText(text)
        self.status_dot.setStyleSheet(f"background-color:{color};border-radius:4px;")

    def _schedule_save(self) -> None:
        self._save_timer.start()

    def _save_now(self) -> None:
        self.config.rules = self.rules
        try:
            storage.save_config(self.config)
        except Exception as exc:
            self._log(tr("保存配置失败：{0}", exc))
        try:
            storage.save_workspace(self.workspace)
        except Exception as exc:
            self._log(tr("保存流程/宏失败：{0}", exc))

    def _log(self, message: str) -> None:
        stamp = datetime.now().strftime("%H:%M:%S")
        self.log_view.appendPlainText(f"[{stamp}] {message}")

    def closeEvent(self, event) -> None:
        if not self._closing:
            self._closing = True
            self.projection.shutdown()
            self._save_timer.stop()
            self._mouse_timer.stop()
            self.activity_timer.stop()
            self._hotkeys.clear()
            self._stop_all()
            self.sync_page.thumb_worker_stop_if_needed()
            self._stop_preview()
            self._save_now()
        if (
            any(t.isRunning() for t in self.findChildren(QThread))
            or self._engine.is_running()
            or self.workflow_page.is_running()
        ):
            event.ignore()
            self.setEnabled(False)
            QTimer.singleShot(200, self.close)
            return
        super().closeEvent(event)

