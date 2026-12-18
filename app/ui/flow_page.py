"""Flow editor page: palette, node canvas and parameter inspector."""

from __future__ import annotations

import copy
from typing import Callable, Optional

from PySide6.QtCore import QMimeData, QPointF, Qt, QTimer, Signal
from PySide6.QtGui import QDrag, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QDialog,
    QDialogButtonBox,
    QListWidget,
    QListWidgetItem,
    QCheckBox,
    QComboBox,
    QGridLayout,
    QMenu,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from app.i18n import tr

from .. import storage
from ..automation.flow import NODE_DEFS, PALETTE_ORDER, Flow, FlowNode, ParamDef
from ..automation.sink import RuntimeTarget
from .flow_canvas import NODE_MIME, FlowCanvas

TargetProvider = Callable[[], tuple[Optional[RuntimeTarget], float, str]]


class PaletteButton(QPushButton):
    def __init__(self, node_type: str, parent=None) -> None:
        definition = NODE_DEFS[node_type]
        super().__init__(tr(definition.title), parent)
        self.node_type = node_type
        self.setCursor(Qt.OpenHandCursor)
        self.setToolTip(tr("拖动到画布，或点击添加「{0}」", tr(definition.title)))
        self.setStyleSheet(
            "QPushButton { text-align: left; padding: 8px 10px; border-left: 3px solid "
            f"{definition.color}; border-radius: 7px; }}"
        )
        self._press_pos = None

    def mousePressEvent(self, event) -> None:
        self._press_pos = event.position().toPoint()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if (
            self._press_pos is not None
            and event.buttons() & Qt.LeftButton
            and (event.position().toPoint() - self._press_pos).manhattanLength() > 6
        ):
            drag = QDrag(self)
            mime = QMimeData()
            mime.setData(NODE_MIME, self.node_type.encode("utf-8"))
            drag.setMimeData(mime)
            drag.exec(Qt.CopyAction)
            self._press_pos = None
            return
        super().mouseMoveEvent(event)


class FlowPalette(QWidget):
    add_requested = Signal(str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("FlowPalette")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 10, 8, 10)
        layout.setSpacing(6)
        title = QLabel(tr("节点库"))
        title.setProperty("role", "cardTitle")
        layout.addWidget(title)
        self.search = QLineEdit()
        self.search.setClearButtonEnabled(True)
        self.search.setPlaceholderText(tr("搜索节点"))
        layout.addWidget(self.search)
        self.entries = []
        self.headings = {}
        for category in ("操作", "识别", "流程", "数据"):
            heading = QLabel(tr(category))
            heading.setProperty("role", "accent")
            self.headings[category] = heading
            layout.addWidget(heading)
            for node_type in PALETTE_ORDER:
                d = NODE_DEFS[node_type]
                if d.category != category:
                    continue
                button = PaletteButton(node_type)
                button.clicked.connect(lambda _checked=False, t=node_type: self.add_requested.emit(t))
                layout.addWidget(button)
                self.entries.append(
                    (category, button, " ".join((tr(d.title), tr(category), node_type)).casefold())
                )
        layout.addStretch(1)
        self.search.textChanged.connect(self._filter)

    def _filter(self, text):
        active = set()
        for category, button, words in self.entries:
            visible = text.strip().casefold() in words
            button.setVisible(visible)
            if visible:
                active.add(category)
        for category, heading in self.headings.items():
            heading.setVisible(category in active)


class FlowInspector(QScrollArea):
    changed = Signal(object)  # FlowNode
    pick_requested = Signal(object)
    script_requested = Signal(object, str)
    model_requested = Signal(object)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWidgetResizable(True)
        self.setMinimumWidth(290)
        self._node: Optional[FlowNode] = None
        self._loading = False
        self._content = QWidget()
        self._layout = QVBoxLayout(self._content)
        self._layout.setContentsMargins(12, 12, 12, 12)
        self._layout.setSpacing(10)
        self.setWidget(self._content)
        self._show_empty()

    def set_node(self, node: Optional[FlowNode]) -> None:
        self._node = node
        self._loading = True
        try:
            self._clear()
            if node is None:
                self._show_empty()
                return
            self._build(node)
        finally:
            self._loading = False

    def _clear(self) -> None:
        while self._layout.count():
            item = self._layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()

    def _show_empty(self) -> None:
        icon = QLabel(tr("未选择节点"))
        icon.setObjectName("EmptyTitle")
        icon.setAlignment(Qt.AlignCenter)
        self._layout.addWidget(icon)
        hint = QLabel(tr("在画布上点选一个节点即可编辑参数。"))
        hint.setObjectName("EmptyHint")
        hint.setAlignment(Qt.AlignCenter)
        hint.setWordWrap(True)
        self._layout.addWidget(hint)
        from .ornaments import Panel

        panel = Panel()
        panel.setObjectName("Card")
        tips = QVBoxLayout(panel)
        tips.setContentsMargins(12, 14, 12, 14)
        tips.setSpacing(10)
        for label in (
            "选中节点后单击节点库，可接入下一步。",
            "从右侧出口拖向下个节点的入口。",
            "中键拖动画布，Ctrl + 滚轮缩放。",
            "F2 切换断点，Delete 删除选中项。",
        ):
            line = QLabel(tr(label))
            line.setWordWrap(True)
            line.setProperty("role", "hint")
            tips.addWidget(line)
        self._layout.addWidget(panel)
        self._layout.addStretch(1)

    def _build(self, node: FlowNode) -> None:
        definition = node.definition
        header = QLabel(tr(definition.title))
        header.setProperty("role", "cardTitle")
        self._layout.addWidget(header)
        if node.type != "start":
            debug = QCheckBox(tr("在此暂停") + "  ·  F2")
            debug.setChecked(node.breakpoint)

            def toggle(checked):
                node.breakpoint = checked
                self.changed.emit(node)

            debug.toggled.connect(toggle)
            self._layout.addWidget(debug)
        if {"x", "region"} & set(node.params):
            pick = QPushButton(tr("从窗口取点或框选"))
            pick.clicked.connect(lambda: self.pick_requested.emit(node))
            self._layout.addWidget(pick)
        if definition.type in ("start", "stop", "end_loop", "break_loop"):
            hint = QLabel(tr(_NODE_HINTS.get(definition.type, tr("该节点没有可调参数。"))))
            hint.setProperty("role", "hint")
            hint.setWordWrap(True)
            self._layout.addWidget(hint)
            self._layout.addStretch(1)
            return

        from .ornaments import Panel

        card = Panel()
        card.setObjectName("Card")
        form = QFormLayout(card)
        form.setContentsMargins(12, 12, 12, 12)
        form.setHorizontalSpacing(10)
        form.setVerticalSpacing(9)
        form.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)

        form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        self.fields = {}
        self.form = form
        for param in definition.params:
            widget = self._make_widget(node, param)
            if widget is None:
                continue
            self.fields[param.key] = widget
            form.addRow(self._label(tr(param.label)), widget)
        self._update_rows(node)
        self._layout.addWidget(card)

        if definition.type in ("find", "wait_find"):
            hint = QLabel(tr("区域 W/H 为 0 时搜索整个窗口；支持从图库选择模板。"))
        elif definition.type == "click":
            hint = QLabel(tr("「识别位置」会点击最近一次图像识别的中心点。"))
        elif definition.type == "detect":
            hint = QLabel(tr("仅使用可信的本地 ONNX 模型。类别 -1 匹配全部。工程包不含模型。"))
        elif definition.type == "subflow":
            hint = QLabel(tr("串行时共享变量。并行时使用两份独立变量，等待两个分支结束后继续。"))
        elif definition.type == "condition":
            hint = QLabel(tr("条件基于最近一次识别的结果或变量。"))
        elif definition.type == "loop":
            hint = QLabel(tr("次数的 0 表示无限循环；循环体末尾需连接「循环结束」。"))
        else:
            hint = QLabel("")
        if hint.text():
            hint.setProperty("role", "hint")
            hint.setWordWrap(True)
            self._layout.addWidget(hint)

        node_id = QLabel(tr("节点 ID：{0}", node.id))
        node_id.setProperty("role", "hint")
        self._layout.addWidget(node_id)
        self._layout.addStretch(1)

    def _update_rows(self, node):
        p = node.params
        kind = p.get("kind", "found")
        target = p.get("target", "point")
        show = {}
        if node.type == "click":
            show = {
                "x": target == "point",
                "y": target == "point",
                "offset_x": target == "match",
                "offset_y": target == "match",
                "region": target == "area",
            }
        elif node.type == "condition":
            show = {
                "var": kind in ("var_compare", "counter"),
                "op": kind in ("var_compare", "clock"),
                "reset": kind == "counter",
                "value": kind in ("var_compare", "counter", "clock"),
                "percent": kind == "chance",
            }
            self.fields["value"].setPlaceholderText("HH:mm" if kind == "clock" else "")
        elif node.type == "subflow":
            show = {"second": p.get("parallel", False)}
        elif node.type == "key":
            show = {"hold_ms": p.get("mode") == "hold"}
        elif node.type == "region_change":
            show = {"still": p.get("mode") == "still", "timeout": p.get("mode") != "check"}
        for key, visible in show.items():
            self.form.setRowVisible(self.fields[key], visible)

    @staticmethod
    def _label(text: str) -> QLabel:
        label = QLabel(text)
        label.setProperty("role", "muted")
        return label

    def _make_widget(self, node: FlowNode, param: ParamDef) -> Optional[QWidget]:
        value = node.params.get(param.key, param.default)
        kind = param.kind
        if kind == "text":
            widget = QLineEdit(str(value))
            widget.setPlaceholderText(tr(param.hint))
            widget.textEdited.connect(lambda text, key=param.key: self._set(node, key, text))
            return widget
        if kind == "model":
            w = QPushButton(tr("选择模型"))
            if value:
                w.setText(w.fontMetrics().elidedText(str(value), Qt.ElideMiddle, 145))
            w.setToolTip(str(value or "ONNX"))
            w.clicked.connect(lambda: self.model_requested.emit(node))
            return w
        if kind == "script":
            w = QPushButton(
                tr("编辑或载入快照") if not value else tr("编辑脚本 · {0} 行", len(value.splitlines()))
            )
            w.clicked.connect(lambda: self.script_requested.emit(node, param.key))
            return w
        if kind == "multiline":
            widget = QPlainTextEdit(str(value))
            widget.setFixedHeight(66)
            widget.textChanged.connect(lambda w=widget, key=param.key: self._set(node, key, w.toPlainText()))
            return widget
        if kind in ("int", "float") and (
            isinstance(value, str) or param.key in ("x", "y", "x2", "y2", "offset_x", "offset_y")
        ):
            widget = QLineEdit(str(value))
            widget.setToolTip("100   /   $width / 2   /   $height / 2")
            widget.textEdited.connect(lambda text, key=param.key: self._set(node, key, text))
            return widget
        if kind == "int":
            widget = QSpinBox()
            widget.setRange(int(param.minimum), int(param.maximum))
            try:
                widget.setValue(int(value))
            except (TypeError, ValueError):
                widget.setValue(int(param.default))
            widget.setButtonSymbols(QAbstractSpinBox.NoButtons)
            if param.suffix:
                widget.setSuffix(param.suffix)
            widget.valueChanged.connect(lambda number, key=param.key: self._set(node, key, number))
            return widget
        if kind == "float":
            widget = QDoubleSpinBox()
            widget.setRange(float(param.minimum), float(param.maximum))
            widget.setDecimals(4 if node.type == "region_change" else 3)
            widget.setSingleStep(0.01)
            try:
                widget.setValue(float(value))
            except (TypeError, ValueError):
                widget.setValue(float(param.default))
            widget.setButtonSymbols(QAbstractSpinBox.NoButtons)
            widget.valueChanged.connect(lambda number, key=param.key: self._set(node, key, number))
            return widget
        if kind == "bool":
            widget = QCheckBox(tr("启用"))
            widget.setChecked(bool(value))
            widget.toggled.connect(lambda checked, key=param.key: self._set(node, key, bool(checked)))
            return widget
        if kind == "combo":
            widget = QComboBox()
            for key, label in param.options:
                widget.addItem(tr(label), key)
            index = widget.findData(value)
            widget.setCurrentIndex(max(0, index))
            widget.currentIndexChanged.connect(
                lambda _i, w=widget, key=param.key: self._set(node, key, w.currentData())
            )
            return widget
        if kind == "template":
            widget = QComboBox()
            widget.addItem(tr("— 选择模板 —"), "")
            for path in storage.list_templates():
                widget.addItem(path.stem, path.name)
            index = widget.findData(value)
            if index < 0 and value:
                if "|" in value:
                    widget.addItem(tr("{0} 张模板", len(value.split("|"))), value)
                else:
                    widget.addItem(tr("{0}（缺失）", value), value)
                index = widget.count() - 1
            widget.setCurrentIndex(max(0, index))
            widget.currentIndexChanged.connect(
                lambda _i, w=widget, key=param.key: self._set(node, key, w.currentData() or "")
            )
            panel = QWidget()
            row = QHBoxLayout(panel)
            row.setContentsMargins(0, 0, 0, 0)
            widget.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            widget.setMinimumWidth(90)
            row.addWidget(widget, 1)
            multi = QPushButton(tr("多选"))
            multi.clicked.connect(lambda: self._pick_images(node))
            row.addWidget(multi)
            return panel
        if kind == "rect":
            container = QWidget()
            row = QGridLayout(container)
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(5)
            values = list(value) if isinstance(value, (list, tuple)) else [0, 0, 0, 0]
            while len(values) < 4:
                values.append(0)
            spins: list[QLineEdit] = []
            for index, name in enumerate(("X", "Y", "W", "H")):
                spin = QLineEdit(str(values[index]))
                spin.setPlaceholderText(name)
                spin.setToolTip(name)
                spin.textEdited.connect(lambda _v, s=spins, key=param.key: self._rect_changed(node, key, s))
                spins.append(spin)
                row.addWidget(QLabel(name), index // 2, 2 * (index % 2))
                row.addWidget(spin, index // 2, 2 * (index % 2) + 1)
            return container
        return None

    def _pick_images(self, node):
        dialog = QDialog(self)
        dialog.resize(460, 400)
        dialog.setWindowTitle(tr("多选"))
        box = QVBoxLayout(dialog)
        tip = QLabel(tr("同一画面中使用分数最高的模板，最多选择 64 张。"))
        tip.setWordWrap(True)
        box.addWidget(tip)
        listing = QListWidget()
        current = node.get("template", "").split("|")
        for name in dict.fromkeys(current + [p.name for p in storage.list_templates()]):
            if not name:
                continue
            item = QListWidgetItem(name)
            item.setCheckState(Qt.Checked if name in current else Qt.Unchecked)
            listing.addItem(item)
        box.addWidget(listing)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        box.addWidget(buttons)

        def updated():
            count = sum(listing.item(i).checkState() == Qt.Checked for i in range(listing.count()))
            buttons.button(QDialogButtonBox.Ok).setEnabled(count <= 64)

        listing.itemChanged.connect(updated)
        if dialog.exec():
            selected = [
                listing.item(i).text()
                for i in range(listing.count())
                if listing.item(i).checkState() == Qt.Checked
            ]
            self._set(node, "template", "|".join(selected))
            self.set_node(node)
        dialog.deleteLater()

    def _rect_changed(self, node: FlowNode, key: str, spins) -> None:
        values = []
        for w in spins:
            try:
                values.append(int(w.text() or 0))
            except ValueError:
                values.append(w.text())
        self._set(node, key, values)

    def _set(self, node: FlowNode, key: str, value) -> None:
        if self._loading or self._node is not node:
            return
        if node.params.get(key) == value:
            return
        if key in ("x", "y", "x2", "y2", "offset_x", "offset_y") and isinstance(value, str):
            try:
                value = int(value.strip())
            except ValueError:
                pass
        node.params[key] = value
        if key in ("target", "kind", "mode", "parallel"):
            self._update_rows(node)
        self.changed.emit(node)


_NODE_HINTS = {
    "start": "流程从这里开始，连接到第一个节点。",
    "stop": "执行到该节点会结束流程。",
    "end_loop": "把执行跳回最近的循环开始；通常放在循环体末尾。",
    "break_loop": "跳出最近一层循环，继续执行这条连线后的节点。",
}


class FlowPage(QWidget):
    changed = Signal()

    def __init__(self, workspace, parent=None):
        super().__init__(parent)
        self.workspace = workspace
        self._past = []
        self._future = []
        self._history_timer = QTimer(self)
        self._history_timer.setSingleShot(True)
        self._history_timer.setInterval(280)
        self._history_timer.timeout.connect(self._snapshot)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        self.toolbar = QWidget()
        actions = QHBoxLayout(self.toolbar)
        actions.setContentsMargins(0, 0, 0, 0)
        actions.setSpacing(5)
        self.canvas = FlowCanvas()
        self.status_label = QLabel()
        self.status_label.setProperty("role", "hint")
        actions.addWidget(self.status_label)
        actions.addStretch(1)
        self.undo_button = QPushButton("↶")
        self.redo_button = QPushButton("↷")
        for button, shortcut, direction in (
            (self.undo_button, "Ctrl+Z", -1),
            (self.redo_button, "Ctrl+Y", 1),
        ):
            button.setToolTip(shortcut)
            button.setAccessibleName(shortcut)
            button.clicked.connect(lambda _, d=direction: self._restore(d))
            key = QShortcut(QKeySequence(shortcut), self.canvas)
            key.setContext(Qt.WidgetWithChildrenShortcut)
            key.activated.connect(lambda d=direction: self._restore(d))
            actions.addWidget(button)
        for label, factor in (("−", 1 / 1.2), ("+", 1.2)):
            button = QPushButton(label)
            button.setFixedWidth(34)
            from app.i18n import language
            button.setToolTip(("放大" if factor > 1 else "缩小") if language == "zh" else
                              ("Zoom in" if factor > 1 else "Zoom out"))
            button.clicked.connect(lambda _, z=factor: self._zoom(z))
            actions.addWidget(button)
        self.fit_btn = QPushButton(tr("适应画布"))
        self.fit_btn.clicked.connect(self.canvas.zoom_to_fit)
        actions.addWidget(self.fit_btn)
        tidy = QPushButton(tr("自动布局"))
        tidy.clicked.connect(self._arrange)
        actions.addWidget(tidy)
        settings = QPushButton("···")
        settings.setToolTip(tr("画布设置"))
        menu = QMenu(settings)
        for label, prop in (("显示网格", "grid"), ("对齐网格", "snap")):
            action = menu.addAction(tr(label))
            action.setCheckable(True)
            action.setChecked(getattr(self.canvas, prop))
            action.toggled.connect(lambda checked, k=prop: self._option(k, checked))
        menu.addAction("100%  ·  " + tr("开始"), self._to_start)
        menu.addSeparator()
        menu.addAction(tr("切换断点") + "    F2", self.canvas.toggle_breakpoint)
        menu.addAction(tr("删除") + "    Del", self.canvas.remove_selected)
        settings.setMenu(menu)
        actions.addWidget(settings)
        splitter = QSplitter(Qt.Horizontal)
        splitter.setChildrenCollapsible(False)
        self.palette = FlowPalette()
        palette_scroll = QScrollArea()
        palette_scroll.setWidgetResizable(True)
        palette_scroll.setMinimumWidth(157)
        palette_scroll.setMaximumWidth(280)
        palette_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        palette_scroll.setWidget(self.palette)
        self.inspector = FlowInspector()
        self.splitter = splitter
        splitter.addWidget(palette_scroll)
        splitter.addWidget(self.canvas)
        splitter.addWidget(self.inspector)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setStretchFactor(2, 0)
        splitter.setSizes([176, 700, 320])
        layout.addWidget(splitter, 1)

        self.palette.add_requested.connect(self._add_at_center)
        self.canvas.changed.connect(self._record)
        self.canvas.node_selected.connect(self.inspector.set_node)
        self.inspector.changed.connect(self._on_param_changed)

    # ------------------------------------------------------------------ flows
    def _to_start(self):
        self.canvas.resetTransform()
        self.canvas.select_node(self.current_flow().start_node().id)

    def _zoom(self, z):
        if 0.02 < self.canvas.transform().m11() * z < 2.6:
            self.canvas.scale(z, z)

    def _arrange(self):
        from ..automation.graph import arrange

        flow = self.current_flow()
        if not flow:
            return
        self._snapshot()
        arrange(flow)
        self.canvas.set_flow(flow)
        self.inspector.set_node(None)
        self.canvas.zoom_to_fit()
        self._record()

    def _option(self, key, value):
        setattr(self.canvas, key, value)
        self.canvas.viewport().update()

    def _stats(self):
        flow = self.current_flow()
        self.status_label.setText(
            tr("{0} 个节点 · {1} 条连线", len(flow.nodes), len(flow.edges)) if flow else ""
        )

    def _record(self):
        self._stats()
        self._history_timer.start()
        self.undo_button.setEnabled(True)
        self.changed.emit()

    def _snapshot(self):
        flow = self.current_flow()
        self._history_timer.stop()
        if flow:
            now = copy.deepcopy(flow.to_dict())
            if not self._past or self._past[-1] != now:
                self._past.append(now)
                self._past = self._past[-60:]
                self._future.clear()
        self.undo_button.setEnabled(len(self._past) > 1)
        self.redo_button.setEnabled(bool(self._future))

    def _restore(self, direction):
        if self.canvas.locked:
            return
        self._snapshot()
        flow = self.current_flow()
        if not flow:
            return
        if direction < 0 and len(self._past) > 1:
            self._future.append(self._past.pop())
        elif direction > 0 and self._future:
            self._past.append(self._future.pop())
        else:
            return
        restored = Flow.from_dict(copy.deepcopy(self._past[-1]))
        flow.nodes, flow.edges = restored.nodes, restored.edges
        self._stats()
        self.canvas.set_flow(flow, fit=False)
        self.inspector.set_node(None)
        self._snapshot()
        self.changed.emit()

    def current_flow(self) -> Optional[Flow]:
        return self.workspace.flow(self.workspace.active_flow_id)

    def show_flow(self, flow, reset=True):
        self._history_timer.stop()
        self.inspector.set_node(None)
        self.canvas.set_flow(flow)
        if reset:
            self._past.clear()
            self._future.clear()
        self._snapshot()
        self._stats()

    def _add_at_center(self, node_type: str) -> None:
        flow = self.current_flow()
        if not flow:
            return
        source = self.inspector._node
        if source is None and len(flow.nodes) == 1:
            source = flow.start_node()
        free = [p for p, _ in source.definition.outputs if not flow.next_id(source.id, p)] if source else []
        if free:
            pos = QPointF(source.x + 280, source.y)
        else:
            pos = self.canvas.mapToScene(self.canvas.viewport().rect().center()) - QPointF(100, 50)
        while any(abs(n.x - pos.x()) < 226 and abs(n.y - pos.y()) < 135 for n in flow.nodes):
            pos += QPointF(0, 160)
        self._snapshot()
        node = self.canvas.add_node(node_type, pos)
        if node:
            if free:
                self.canvas.connect_nodes(source.id, free[0], node.id)
            self.canvas.select_node(node.id)

    def _on_param_changed(self, node: FlowNode) -> None:
        self.canvas.refresh_node(node.id)
        self._record()
