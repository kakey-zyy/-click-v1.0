from __future__ import annotations

from typing import Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QCheckBox,
    QComboBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSlider,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from app.i18n import tr

from ..config import RULE_TYPES
from ..models import Rect, Rule
from ..storage import template_path


class RuleEditor(QWidget):
    changed = Signal()
    request_pick = Signal(str)  # region | point | template
    import_requested = Signal()
    crop_requested = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._rule: Optional[Rule] = None
        self._loading = False
        self._view_size = (0, 0)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(12)

        self._build_basic_card(root)
        self._build_image_card(root)
        self._build_region_card(root)
        self._build_point_card(root)
        self._build_click_card(root)

        tip = QLabel(tr("修改会立即保存，并在挂机运行时实时生效。"))
        tip.setProperty("role", "hint")
        tip.setWordWrap(True)
        root.addWidget(tip)
        root.addStretch(1)

    # ------------------------------------------------------------------ build
    @staticmethod
    def _label(text: str, role: str = "muted") -> QLabel:
        label = QLabel(text)
        label.setProperty("role", role)
        return label

    def _card(self, title: str, parent_layout: QVBoxLayout):
        from .ornaments import Panel

        card = Panel()
        card.setObjectName("Card")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(14, 12, 14, 14)
        layout.setSpacing(10)
        header = QLabel(title)
        header.setProperty("role", "cardTitle")
        layout.addWidget(header)
        parent_layout.addWidget(card)
        return card, layout

    def _form(self) -> QFormLayout:
        form = QFormLayout()
        form.setContentsMargins(0, 0, 0, 0)
        form.setHorizontalSpacing(10)
        form.setVerticalSpacing(9)
        form.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        return form

    def _spin(self, minimum: int, maximum: int, value: int, suffix: str = "", width: int = 88) -> QSpinBox:
        spin = QSpinBox()
        spin.setRange(minimum, maximum)
        spin.setValue(value)
        spin.setButtonSymbols(QAbstractSpinBox.NoButtons)
        if suffix:
            spin.setSuffix(suffix)
        spin.setFixedWidth(width)
        return spin

    def _hint(self, text: str) -> QLabel:
        label = QLabel(text)
        label.setProperty("role", "hint")
        label.setWordWrap(True)
        return label

    def _build_basic_card(self, root: QVBoxLayout) -> None:
        _card, layout = self._card(tr("规则"), root)
        form = self._form()

        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText(tr("例如：采集铁矿"))
        self.name_edit.textEdited.connect(self._on_name_edited)
        form.addRow(self._label(tr("名称")), self.name_edit)

        self.type_combo = QComboBox()
        for key, (label, _short, _color) in RULE_TYPES.items():
            self.type_combo.addItem(tr(label), key)
        self.type_combo.currentIndexChanged.connect(self._on_type_changed)
        form.addRow(self._label(tr("类型")), self.type_combo)

        self.enabled_check = QCheckBox(tr("启用该规则"))
        self.enabled_check.toggled.connect(self._on_enabled_toggled)
        form.addRow(self.enabled_check)
        layout.addLayout(form)

    def _build_image_card(self, root: QVBoxLayout) -> None:
        self.image_card, layout = self._card(tr("图像匹配"), root)
        form = self._form()

        template_row = QWidget()
        template_layout = QHBoxLayout(template_row)
        template_layout.setContentsMargins(0, 0, 0, 0)
        template_layout.setSpacing(6)
        self.template_combo = QComboBox()
        self.template_combo.setMinimumWidth(80)
        self.template_combo.currentIndexChanged.connect(self._on_template_changed)
        self.template_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        form.addRow(self._label(tr("模板")), self.template_combo)
        self.import_button = QPushButton(tr("导入"))
        self.import_button.setToolTip(tr("从本地图片文件导入模板"))
        self.import_button.clicked.connect(lambda: self.import_requested.emit())
        template_layout.addWidget(self.import_button)
        self.crop_button = QPushButton(tr("截取"))
        self.crop_button.setToolTip(tr("在实时画面上截取模板"))
        self.crop_button.clicked.connect(lambda: self.crop_requested.emit())
        template_layout.addWidget(self.crop_button)
        form.addRow(template_row)

        self.template_thumb = QLabel(tr("无"))
        self.template_thumb.setAlignment(Qt.AlignCenter)
        self.template_thumb.setFixedSize(64, 64)
        self.template_thumb.setProperty("role", "pill")
        form.addRow(self._label(tr("预览")), self.template_thumb)

        threshold_row = QWidget()
        threshold_layout = QHBoxLayout(threshold_row)
        threshold_layout.setContentsMargins(0, 0, 0, 0)
        threshold_layout.setSpacing(8)
        self.threshold_slider = QSlider(Qt.Horizontal)
        self.threshold_slider.setRange(50, 99)
        self.threshold_slider.setValue(85)
        self.threshold_slider.valueChanged.connect(self._on_threshold_changed)
        threshold_layout.addWidget(self.threshold_slider, 1)
        self.threshold_value = QLabel("85%")
        self.threshold_value.setProperty("role", "accent")
        self.threshold_value.setFixedWidth(38)
        self.threshold_value.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        threshold_layout.addWidget(self.threshold_value)
        form.addRow(self._label(tr("相似度")), threshold_row)

        self.grayscale_check = QCheckBox(tr("灰度匹配（更快）"))
        self.grayscale_check.toggled.connect(lambda v: self._set("grayscale", bool(v)))
        form.addRow(self.grayscale_check)

        self.recog_spin = self._spin(50, 60000, 300, " ms", 100)
        self.recog_spin.valueChanged.connect(lambda v: self._set("recog_interval", int(v)))
        form.addRow(self._label(tr("识别间隔")), self.recog_spin)

        layout.addLayout(form)
        layout.addWidget(self._hint(tr("识别间隔控制多久检测一次图像，与点击节奏相互独立。")))

    def _build_region_card(self, root: QVBoxLayout) -> None:
        self.region_card, layout = self._card(tr("区域设置"), root)

        self.rx = self._spin(0, 20000, 0, "", 78)
        self.ry = self._spin(0, 20000, 0, "", 78)
        self.rw = self._spin(0, 20000, 0, "", 78)
        self.rh = self._spin(0, 20000, 0, "", 78)
        for spin in (self.rx, self.ry, self.rw, self.rh):
            spin.valueChanged.connect(self._on_region_changed)

        layout.addWidget(self._line(self._label("X"), self.rx, self._label("Y"), self.ry))
        layout.addWidget(self._line(self._label("W"), self.rw, self._label("H"), self.rh))

        buttons = QWidget()
        button_layout = QHBoxLayout(buttons)
        button_layout.setContentsMargins(0, 0, 0, 0)
        button_layout.setSpacing(8)
        pick = QPushButton(tr("在画面上框选"))
        pick.clicked.connect(lambda: self.request_pick.emit("region"))
        button_layout.addWidget(pick)
        self.full_region_button = QPushButton(tr("全窗口"))
        self.full_region_button.clicked.connect(self._use_full_window)
        button_layout.addWidget(self.full_region_button)
        layout.addWidget(buttons)

        self.region_hint = self._hint("")
        layout.addWidget(self.region_hint)

    def _build_point_card(self, root: QVBoxLayout) -> None:
        self.point_card, layout = self._card(tr("固定坐标"), root)
        self.px = self._spin(0, 20000, 0, "", 88)
        self.py = self._spin(0, 20000, 0, "", 88)
        self.px.valueChanged.connect(self._on_point_changed)
        self.py.valueChanged.connect(self._on_point_changed)
        layout.addWidget(self._line(self._label("X"), self.px, self._label("Y"), self.py))
        pick = QPushButton(tr("在画面上取点"))
        pick.clicked.connect(lambda: self.request_pick.emit("point"))
        layout.addWidget(pick)
        layout.addWidget(self._hint(tr("坐标为相对于窗口客户区左上角的像素位置。")))

    def _build_click_card(self, root: QVBoxLayout) -> None:
        self.click_card, layout = self._card(tr("点击行为"), root)
        self._click_form = self._form()
        form = self._click_form

        self.button_combo = QComboBox()
        self.button_combo.addItem(tr("鼠标左键"), "left")
        self.button_combo.addItem(tr("鼠标右键"), "right")
        self.button_combo.addItem(tr("中键"), "middle")
        self.button_combo.currentIndexChanged.connect(self._on_button_changed)
        form.addRow(self._label(tr("按键")), self.button_combo)

        self.offset_x = self._spin(-10000, 10000, 0, "", 78)
        self.offset_y = self._spin(-10000, 10000, 0, "", 78)
        self.offset_x.valueChanged.connect(lambda v: self._set("offset_x", int(v)))
        self.offset_y.valueChanged.connect(lambda v: self._set("offset_y", int(v)))
        self.offset_row = self._line(self.offset_x, self.offset_y)
        form.addRow(self._label(tr("点击偏移")), self.offset_row)

        self.jitter_spin = self._spin(0, 2000, 0, " px", 88)
        self.jitter_spin.valueChanged.connect(lambda v: self._set("click_jitter", int(v)))
        form.addRow(self._label(tr("位置抖动")), self.jitter_spin)

        self.interval_spin = self._spin(20, 60000, 200, " ms", 92)
        self.interval_spin.valueChanged.connect(lambda v: self._set("click_interval", int(v)))
        self.interval_jitter_spin = self._spin(0, 10000, 0, " ms", 82)
        self.interval_jitter_spin.valueChanged.connect(lambda v: self._set("click_interval_jitter", int(v)))
        self.plus_minus = self._label("±")
        interval_row = self._line(self.interval_spin, self.plus_minus, self.interval_jitter_spin)
        form.addRow(self._label(tr("点击间隔")), interval_row)

        self.max_clicks_spin = self._spin(0, 9999, 0, "", 88)
        self.max_clicks_spin.setSpecialValueText(tr("不限"))
        self.max_clicks_spin.valueChanged.connect(lambda v: self._set("max_clicks", int(v)))
        form.addRow(self._label(tr("单次上限")), self.max_clicks_spin)

        self.click_all_check = QCheckBox(tr("点击所有匹配目标（轮流）"))
        self.click_all_check.toggled.connect(lambda v: self._set("click_all", bool(v)))
        form.addRow(self.click_all_check)

        layout.addLayout(form)
        self.click_hint = self._hint("")
        layout.addWidget(self.click_hint)

        self._click_form = form

    @staticmethod
    def _line(*widgets) -> QWidget:
        container = QWidget()
        layout = QHBoxLayout(container)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(7)
        for widget in widgets:
            layout.addWidget(widget)
        layout.addStretch(0)
        return container

    # ------------------------------------------------------------------ state
    @property
    def rule(self) -> Optional[Rule]:
        return self._rule

    def set_rule(self, rule: Optional[Rule]) -> None:
        self._rule = rule
        self._loading = True
        try:
            if rule is None:
                return
            self.name_edit.setText(rule.name)
            index = self.type_combo.findData(rule.type)
            self.type_combo.setCurrentIndex(index if index >= 0 else 0)
            self.enabled_check.setChecked(rule.enabled)

            index = self.template_combo.findData(rule.template)
            if index < 0 and rule.template:
                self.template_combo.addItem(tr("{0}（缺失）", rule.template), rule.template)
                index = self.template_combo.count() - 1
            self.template_combo.setCurrentIndex(max(0, index))

            self.threshold_slider.setValue(int(round(rule.threshold * 100)))
            self.threshold_value.setText(f"{int(round(rule.threshold * 100))}%")
            self.grayscale_check.setChecked(rule.grayscale)
            self.recog_spin.setValue(rule.recog_interval)

            self.rx.setValue(rule.region.x)
            self.ry.setValue(rule.region.y)
            self.rw.setValue(rule.region.w)
            self.rh.setValue(rule.region.h)

            self.px.setValue(rule.point_x)
            self.py.setValue(rule.point_y)

            index = self.button_combo.findData(rule.click_button)
            self.button_combo.setCurrentIndex(max(0, index))
            self.offset_x.setValue(rule.offset_x)
            self.offset_y.setValue(rule.offset_y)
            self.jitter_spin.setValue(rule.click_jitter)
            self.interval_spin.setValue(max(20, rule.click_interval))
            self.interval_jitter_spin.setValue(rule.click_interval_jitter)
            self.max_clicks_spin.setValue(rule.max_clicks)
            self.click_all_check.setChecked(rule.click_all)

            self._sync_visibility()
            self._update_thumb()
        finally:
            self._loading = False

    def refresh_templates(self, files) -> None:
        current = self._rule.template if self._rule else self.template_combo.currentData()
        self._loading = True
        try:
            self.template_combo.clear()
            self.template_combo.addItem(tr("— 选择模板 —"), "")
            for path in files:
                self.template_combo.addItem(path.stem, path.name)
            if current:
                index = self.template_combo.findData(current)
                if index < 0:
                    self.template_combo.addItem(tr("{0}（缺失）", current), current)
                    index = self.template_combo.count() - 1
                self.template_combo.setCurrentIndex(index)
            else:
                self.template_combo.setCurrentIndex(0)
            self._update_thumb()
        finally:
            self._loading = False

    def set_view_size(self, width: int, height: int) -> None:
        self._view_size = (int(width), int(height))

    def sync_enabled(self, enabled: bool) -> None:
        self._loading = True
        try:
            self.enabled_check.setChecked(bool(enabled))
        finally:
            self._loading = False

    def _sync_visibility(self) -> None:
        rule = self._rule
        if rule is None:
            return
        is_template = rule.type in ("template_click", "template_watch")
        is_click = rule.type in ("template_click", "area_click", "point_click")

        self.image_card.setVisible(is_template)
        self.region_card.setVisible(rule.type in ("template_click", "template_watch", "area_click"))
        self.point_card.setVisible(rule.type == "point_click")
        self.click_card.setVisible(is_click)
        self.full_region_button.setVisible(is_template)

        for form, field, visible in (
            (self._click_form, self.offset_row, rule.type == "template_click"),
            (self._click_form, self.click_all_check, rule.type == "template_click"),
        ):
            try:
                form.setRowVisible(field, visible)
            except Exception:
                field.setVisible(visible)

        if rule.type == "template_click":
            self.region_hint.setText(tr("仅在框选区域内搜索图片；W/H 为 0 时搜索整个窗口。"))
            self.click_hint.setText(tr("识别到目标后，按点击间隔点击「匹配中心 + 偏移」。"))
        elif rule.type == "template_watch":
            self.region_hint.setText(tr("监控区域：只识别、不点击，可用来测试阈值与模板。"))
        elif rule.type == "area_click":
            self.region_hint.setText(tr("在此区域内随机取点；区域为空时对整个窗口随机点击。"))
            self.click_hint.setText(tr("按点击间隔在区域内随机点击。"))
        else:
            self.click_hint.setText(tr("按点击间隔在固定坐标重复点击。"))

    def _update_thumb(self) -> None:
        filename = self._rule.template if self._rule else ""
        if filename:
            path = template_path(filename)
            if path.exists():
                pixmap = QPixmap(str(path))
                if not pixmap.isNull():
                    self.template_thumb.setPixmap(
                        pixmap.scaled(
                            60,
                            60,
                            Qt.KeepAspectRatio,
                            Qt.SmoothTransformation,
                        )
                    )
                    self.template_thumb.setToolTip(filename)
                    return
                self.template_thumb.setText(tr("损坏"))
            else:
                self.template_thumb.setText(tr("缺失"))
        else:
            self.template_thumb.setText(tr("无"))
        self.template_thumb.setPixmap(QPixmap())

    # ----------------------------------------------------------------- events
    def _set(self, attr: str, value) -> None:
        if self._loading or self._rule is None:
            return
        if getattr(self._rule, attr) == value:
            return
        setattr(self._rule, attr, value)
        self.changed.emit()

    def _on_name_edited(self, text: str) -> None:
        self._set("name", text.strip() or tr("未命名"))

    def _on_enabled_toggled(self, checked: bool) -> None:
        self._set("enabled", bool(checked))

    def _on_type_changed(self, _index: int) -> None:
        if self._loading or self._rule is None:
            return
        rule_type = self.type_combo.currentData()
        self._rule.type = rule_type
        if rule_type == "area_click":
            if self._rule.region.is_empty() and self._view_size[0] > 0:
                fw, fh = self._view_size
                width = min(600, max(80, fw // 2))
                height = min(400, max(60, fh // 2))
                self._rule.region = Rect(max(0, (fw - width) // 2), max(0, (fh - height) // 2), width, height)
                self._loading = True
                self.rx.setValue(self._rule.region.x)
                self.ry.setValue(self._rule.region.y)
                self.rw.setValue(self._rule.region.w)
                self.rh.setValue(self._rule.region.h)
                self._loading = False
        elif rule_type == "point_click" and self._rule.point_x == 0 and self._rule.point_y == 0:
            if self._view_size[0] > 0:
                self._rule.point_x = self._view_size[0] // 2
                self._rule.point_y = self._view_size[1] // 2
                self._loading = True
                self.px.setValue(self._rule.point_x)
                self.py.setValue(self._rule.point_y)
                self._loading = False
        self._sync_visibility()
        self.changed.emit()

    def _on_template_changed(self, _index: int) -> None:
        if self._loading or self._rule is None:
            return
        filename = self.template_combo.currentData() or ""
        if filename == self._rule.template:
            return
        self._rule.template = filename
        self._update_thumb()
        self.changed.emit()

    def _on_threshold_changed(self, value: int) -> None:
        self.threshold_value.setText(f"{value}%")
        if self._loading or self._rule is None:
            return
        threshold = value / 100.0
        if abs(threshold - self._rule.threshold) < 1e-6:
            return
        self._rule.threshold = threshold
        self.changed.emit()

    def _on_region_changed(self, _value: int) -> None:
        if self._loading or self._rule is None:
            return
        region = Rect(self.rx.value(), self.ry.value(), self.rw.value(), self.rh.value())
        if region == self._rule.region:
            return
        self._rule.region = region
        self.changed.emit()

    def _on_point_changed(self, _value: int) -> None:
        if self._loading or self._rule is None:
            return
        x, y = self.px.value(), self.py.value()
        if x == self._rule.point_x and y == self._rule.point_y:
            return
        self._rule.point_x = x
        self._rule.point_y = y
        self.changed.emit()

    def _on_button_changed(self, _index: int) -> None:
        if self._loading or self._rule is None:
            return
        button = self.button_combo.currentData() or "left"
        if button == self._rule.click_button:
            return
        self._rule.click_button = button
        self.changed.emit()

    def _use_full_window(self) -> None:
        if self._rule is None:
            return
        self._rule.region = Rect(0, 0, 0, 0)
        self._loading = True
        for spin in (self.rx, self.ry, self.rw, self.rh):
            spin.setValue(0)
        self._loading = False
        self.changed.emit()

    def apply_region(self, region: tuple[int, int, int, int]) -> None:
        if self._rule is None:
            return
        x, y, w, h = region
        self._rule.region = Rect(int(x), int(y), int(w), int(h))
        self._loading = True
        self.rx.setValue(int(x))
        self.ry.setValue(int(y))
        self.rw.setValue(int(w))
        self.rh.setValue(int(h))
        self._loading = False
        self.changed.emit()

    def apply_point(self, x: int, y: int) -> None:
        if self._rule is None:
            return
        self._rule.point_x = int(x)
        self._rule.point_y = int(y)
        self._loading = True
        self.px.setValue(int(x))
        self.py.setValue(int(y))
        self._loading = False
        self.changed.emit()
