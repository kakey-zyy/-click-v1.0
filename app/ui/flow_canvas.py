"""Draggable node graph canvas (QGraphicsView based)."""

from __future__ import annotations

import copy
import math
from typing import Optional

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QPainter,
    QPainterPath,
    QPen,
    QPolygonF,
)
from PySide6.QtWidgets import (
    QGraphicsEllipseItem,
    QGraphicsItem,
    QGraphicsObject,
    QGraphicsPathItem,
    QGraphicsScene,
    QGraphicsView,
    QMenu,
)

from app.i18n import tr

from ..automation.flow import NODE_DEFS, Flow, FlowNode, new_id
from . import theme

NODE_MIME = "application/x-foxhole-node"
NODE_WIDTH = 208
HEADER_H = 32
SUMMARY_H = 26
PORT_TOP = 68
PORT_STEP = 22
PORT_RADIUS = 5.5

_PORT_COLORS = {
    "success": "#4cc38a",
    "true": "#4cc38a",
    "fail": "#e26055",
    "false": "#e26055",
    "body": "#d9a441",
    "done": "#7d8aa5",
    "out": "#8b94a7",
}


class PortItem(QGraphicsEllipseItem):
    def __init__(self, node_item: "NodeItem", name: str, label: str, output: bool, index: int) -> None:
        super().__init__(-PORT_RADIUS, -PORT_RADIUS, PORT_RADIUS * 2, PORT_RADIUS * 2, node_item)
        self.node_item = node_item
        self.port_name = name
        self.port_label = label
        self.is_output = output
        color = QColor(_PORT_COLORS.get(name, "#d9a441"))
        self._color = color
        self.setBrush(QBrush(color))
        self.setPen(QPen(QColor("#0f1117"), 1.2))
        self.setZValue(3)
        self.setAcceptedMouseButtons(Qt.NoButton)
        self.setToolTip(f"{'→' if output else '←'} {label}")
        x = NODE_WIDTH if output else 0.0
        self.setPos(x, node_item.port_y(index))


class NodeItem(QGraphicsObject):
    def __init__(self, canvas: "FlowCanvas", node: FlowNode) -> None:
        super().__init__()
        self.canvas = canvas
        self.node = node
        self._ports: list[PortItem] = []
        self._highlight = ""
        self.setFlags(
            QGraphicsItem.ItemIsMovable
            | QGraphicsItem.ItemIsSelectable
            | QGraphicsItem.ItemSendsGeometryChanges
        )
        self.setZValue(2)
        self.setPos(node.x, node.y)
        self._build_ports()

    def _build_ports(self) -> None:
        for index, (name, label) in enumerate(self.node.definition.inputs):
            self._ports.append(PortItem(self, name, tr(label), False, index))
        for index, (name, label) in enumerate(self.node.definition.outputs):
            self._ports.append(PortItem(self, name, tr(label), True, index))

    @property
    def definition(self):
        return NODE_DEFS.get(self.node.type, NODE_DEFS["stop"])

    def port_y(self, index: int) -> float:
        return PORT_TOP + index * PORT_STEP

    def _port_count(self) -> int:
        definition = self.definition
        return max(1, len(definition.inputs), len(definition.outputs))

    def height(self) -> float:
        return max(84.0, PORT_TOP + self._port_count() * PORT_STEP - 4)

    def boundingRect(self) -> QRectF:
        return QRectF(-3, -3, NODE_WIDTH + 6, self.height() + 6)

    def port_point(self, name: str, output: bool) -> Optional[QPointF]:
        ports = self.definition.outputs if output else self.definition.inputs
        for index, (port_name, _label) in enumerate(ports):
            if port_name == name:
                x = NODE_WIDTH if output else 0.0
                return self.pos() + QPointF(x, self.port_y(index))
        return None

    def set_highlight(self, state: str) -> None:
        self._highlight = state or ""
        self.update()

    def refresh(self) -> None:
        self.prepareGeometryChange()
        self.update()

    def paint(self, painter: QPainter, option, widget=None) -> None:
        painter.setRenderHint(QPainter.Antialiasing)
        definition = self.definition
        color = QColor(definition.color)
        rect = QRectF(0, 0, NODE_WIDTH, self.height())

        path = QPainterPath()
        path.addRoundedRect(rect, 10, 10)
        painter.fillPath(path, theme.color("surface"))
        painter.save()
        painter.setClipPath(path)
        painter.fillRect(
            QRectF(0, 0, NODE_WIDTH, HEADER_H), QColor(color.red(), color.green(), color.blue(), 46)
        )
        painter.fillRect(QRectF(0, HEADER_H - 2, NODE_WIDTH, 2), color)
        painter.restore()

        if self.isSelected():
            border = theme.color("accent")
            width = 4.2
            tint = QColor(border)
            tint.setAlpha(38)
            painter.fillPath(path, tint)
        elif self._highlight == "run":
            border = theme.color("accent")
            width = 2.0
        elif self._highlight == "error":
            border = QColor("#e26055")
            width = 2.0
        elif self._highlight == "ok":
            border = QColor("#4cc38a")
            width = 1.6
        else:
            border = theme.color("line")
            width = 1.2
        painter.setPen(QPen(border, width))
        painter.setBrush(Qt.NoBrush)
        painter.drawPath(path)

        if self.isSelected():
            painter.setPen(QPen(theme.color("surface"), 1.5))
            painter.setBrush(border)
            for x in (6, NODE_WIDTH - 6):
                for y in (6, self.height() - 6):
                    painter.drawEllipse(QPointF(x, y), 4.3, 4.3)
        if self.node.breakpoint:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor("#d44245"))
            painter.drawEllipse(QPointF(NODE_WIDTH - 14, HEADER_H / 2), 5, 5)
        painter.setPen(theme.color("ink"))
        painter.setFont(QFont("Microsoft YaHei UI", 10, QFont.Bold))
        painter.drawText(
            QRectF(12, 0, NODE_WIDTH - 24, HEADER_H),
            Qt.AlignLeft | Qt.AlignVCenter,
            painter.fontMetrics().elidedText(tr(definition.title), Qt.ElideRight, NODE_WIDTH - 34),
        )

        painter.setPen(theme.color("muted"))
        painter.setFont(QFont("Microsoft YaHei UI", 9))
        summary_rect = QRectF(12, HEADER_H + 4, NODE_WIDTH - 22, SUMMARY_H - 2)
        painter.drawText(
            summary_rect,
            Qt.AlignLeft | Qt.AlignVCenter,
            painter.fontMetrics().elidedText(self.node.summary(), Qt.ElideRight, NODE_WIDTH - 22),
        )

        font = QFont("Microsoft YaHei UI", 8)
        painter.setFont(font)
        for port in self._ports:
            if port.is_output:
                painter.setPen(theme.color("muted"))
                painter.drawText(
                    QRectF(0, port.y() - 9, NODE_WIDTH - 16, 18),
                    Qt.AlignRight | Qt.AlignVCenter,
                    port.port_label,
                )
            else:
                painter.setPen(theme.color("muted"))
                painter.drawText(
                    QRectF(16, port.y() - 9, NODE_WIDTH - 24, 18),
                    Qt.AlignLeft | Qt.AlignVCenter,
                    port.port_label,
                )

    @staticmethod
    def _elided(text: str) -> str:
        return text if len(text) <= 22 else text[:21] + "…"

    def itemChange(self, change, value):
        if (
            change == QGraphicsItem.ItemPositionChange
            and self.scene()
            and self.canvas.snap
            and not self.canvas._loading
        ):
            return QPointF(round(value.x() / 20) * 20, round(value.y() / 20) * 20)
        if change == QGraphicsItem.ItemPositionHasChanged:
            self.node.x = float(self.pos().x())
            self.node.y = float(self.pos().y())
            self.canvas.node_moved(self)
        return super().itemChange(change, value)


class EdgeItem(QGraphicsPathItem):
    def __init__(self, canvas: "FlowCanvas", src: NodeItem, port: str, dst: NodeItem) -> None:
        super().__init__()
        self.canvas = canvas
        self.src_item = src
        self.port = port
        self.dst_item = dst
        self.setFlag(QGraphicsItem.ItemIsSelectable, True)
        self.setZValue(1)
        self.setAcceptHoverEvents(True)
        self.setCursor(Qt.PointingHandCursor)
        color = QColor(_PORT_COLORS.get(port, "#d9a441"))
        self._color = color
        self.setPen(QPen(color, 2.0, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        self.update_path()

    def shape(self):
        from PySide6.QtGui import QPainterPathStroker

        stroker = QPainterPathStroker()
        stroker.setWidth(16)
        return stroker.createStroke(self.path())

    def boundingRect(self):
        return self.path().controlPointRect().adjusted(-10, -10, 10, 10)

    def update_path(self) -> None:
        start = self.src_item.port_point(self.port, True)
        end = self.dst_item.port_point("in", False)
        if start is None or end is None:
            if start is None:
                start = self.src_item.pos() + QPointF(NODE_WIDTH, 40)
            if end is None:
                end = self.dst_item.pos() + QPointF(0, 40)
        dx = max(50.0, abs(end.x() - start.x()) * 0.45)
        path = QPainterPath(start)
        path.cubicTo(start + QPointF(dx, 0), end - QPointF(dx, 0), end)
        self.setPath(path)

    def paint(self, painter: QPainter, option, widget=None) -> None:
        painter.setRenderHint(QPainter.Antialiasing)
        selected = self.isSelected()
        color = theme.color("accent") if selected else self._color
        if selected or self.isUnderMouse():
            painter.setPen(QPen(theme.color("surface"), 10, Qt.SolidLine, Qt.RoundCap))
            painter.setBrush(Qt.NoBrush)
            painter.drawPath(self.path())
        pen = QPen(color, 5.5 if selected else 3.8 if self.isUnderMouse() else 2.0)
        pen.setCapStyle(Qt.RoundCap)
        painter.setPen(pen)
        painter.setBrush(Qt.NoBrush)
        painter.drawPath(self.path())

        path = self.path()
        if path.elementCount() > 0:
            end = path.pointAtPercent(1.0)
            before = path.pointAtPercent(0.96)
            angle = math.atan2(end.y() - before.y(), end.x() - before.x())
            if selected:
                painter.setBrush(theme.color("surface"))
                painter.setPen(QPen(color, 3))
                painter.drawEllipse(path.pointAtPercent(0.5), 5, 5)
            size = 14.0 if selected else 7.0
            arrow = QPolygonF(
                [
                    end,
                    end - QPointF(math.cos(angle - 0.42) * size, math.sin(angle - 0.42) * size),
                    end - QPointF(math.cos(angle + 0.42) * size, math.sin(angle + 0.42) * size),
                ]
            )
            painter.setBrush(QBrush(color))
            painter.setPen(Qt.NoPen)
            painter.drawPolygon(arrow)


class FlowCanvas(QGraphicsView):
    changed = Signal()
    node_selected = Signal(object)  # FlowNode or None

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._scene = QGraphicsScene(self)
        self.setScene(self._scene)
        self.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
        self.setDragMode(QGraphicsView.RubberBandDrag)
        self.setViewportUpdateMode(QGraphicsView.BoundingRectViewportUpdate)
        self.setTransformationAnchor(QGraphicsView.AnchorUnderMouse)
        self.setAcceptDrops(True)
        self.setMouseTracking(True)
        self.setBackgroundBrush(theme.color("field"))
        self.setFrameShape(QGraphicsView.NoFrame)

        self._flow: Optional[Flow] = None
        self._node_items: dict[str, NodeItem] = {}
        self._edge_items: dict[tuple[str, str], EdgeItem] = {}
        self._loading = False
        self._pending_port: Optional[PortItem] = None
        self._temp_edge: Optional[QGraphicsPathItem] = None
        self._panning = False
        self.locked = False
        self.grid = True
        self.snap = False
        self._copied = None
        self._pan_start = QPointF()

        self._scene.selectionChanged.connect(self._on_selection)

    # ------------------------------------------------------------------ data
    def flow(self) -> Optional[Flow]:
        return self._flow

    def set_flow(self, flow: Optional[Flow], fit: bool = True) -> None:
        self._loading = True
        try:
            self._pending_port = None
            self._remove_temp_edge()
            self._scene.clear()
            self._node_items.clear()
            self._edge_items.clear()
            self._flow = flow
            if flow is None:
                return
            for node in flow.nodes:
                item = NodeItem(self, node)
                self._scene.addItem(item)
                self._node_items[node.id] = item
            for edge in flow.edges:
                src = self._node_items.get(edge.src)
                dst = self._node_items.get(edge.dst)
                if src is None or dst is None:
                    continue
                item = EdgeItem(self, src, edge.src_port, dst)
                self._scene.addItem(item)
                self._edge_items[(edge.src, edge.src_port)] = item
            self._scene.setSceneRect(self._scene.itemsBoundingRect().adjusted(-200, -200, 400, 400))
        finally:
            self._loading = False
        if fit:
            self.resetTransform()
            start = flow.start_node() if flow is not None else None
            if start is not None:
                self.centerOn(start.x + 320, start.y + 160)
            else:
                self.centerOn(0, 0)
        self.resetCachedContent()

    def zoom_to_fit(self) -> None:
        rect = self._scene.itemsBoundingRect()
        if rect.isNull() or rect.width() < 10:
            return
        self.fitInView(rect.adjusted(-20, -20, 20, 20), Qt.KeepAspectRatio)
        if self.transform().m11() > 1.0:
            self.resetTransform()
            self.centerOn(rect.center())
        elif self.transform().m11() < 0.025:
            self.scale(0.025 / self.transform().m11(), 0.025 / self.transform().m11())

    def node_moved(self, item: NodeItem) -> None:
        if self._loading:
            return
        self._scene.setSceneRect(
            self._scene.sceneRect().united(item.sceneBoundingRect().adjusted(-140, -140, 140, 140))
        )
        for edge_item in self._edge_items.values():
            if edge_item.src_item is item or edge_item.dst_item is item:
                edge_item.update_path()
        self.changed.emit()

    # --------------------------------------------------------------- editing
    def add_node(self, node_type: str, scene_pos: QPointF) -> Optional[FlowNode]:
        if self._flow is None or node_type not in NODE_DEFS or node_type == "start":
            return None
        if self.snap:
            scene_pos = QPointF(round(scene_pos.x() / 20) * 20, round(scene_pos.y() / 20) * 20)
        node = self._flow.add_node(node_type, scene_pos.x(), scene_pos.y())
        if node is None:
            return None
        item = NodeItem(self, node)
        self._scene.addItem(item)
        self._node_items[node.id] = item
        self._scene.clearSelection()
        item.setSelected(True)
        self._scene.setSceneRect(
            self._scene.sceneRect().united(item.sceneBoundingRect().adjusted(-150, -100, 150, 100))
        )
        self.changed.emit()
        self.node_selected.emit(node)
        return node

    def connect_nodes(self, src_id: str, port: str, dst_id: str) -> None:
        if self._flow is None or src_id == dst_id:
            return
        a, b = self._flow.get_node(src_id), self._flow.get_node(dst_id)
        if not a or not b or not b.definition.inputs or port not in dict(a.definition.outputs):
            return
        self._flow.set_edge(src_id, port, dst_id)
        self._rebuild_edge(src_id, port)
        self.changed.emit()

    def _rebuild_edge(self, src_id: str, port: str) -> None:
        old = self._edge_items.pop((src_id, port), None)
        if old is not None:
            self._scene.removeItem(old)
        edge = self._flow.outgoing(src_id, port) if self._flow else None
        if edge is None:
            return
        src = self._node_items.get(edge.src)
        dst = self._node_items.get(edge.dst)
        if src is None or dst is None:
            return
        item = EdgeItem(self, src, port, dst)
        self._scene.addItem(item)
        self._edge_items[(edge.src, edge.src_port)] = item

    def remove_selected(self) -> None:
        if self._flow is None:
            return
        removed = False
        for item in list(self._scene.selectedItems()):
            if isinstance(item, EdgeItem):
                self._flow.remove_edge(item.src_item.node.id, item.port)
                self._scene.removeItem(item)
                self._edge_items.pop((item.src_item.node.id, item.port), None)
                removed = True
            elif isinstance(item, NodeItem):
                if item.node.type == "start":
                    continue
                node_id = item.node.id
                self._flow.remove_node(node_id)
                for key in [
                    k for k in self._edge_items if k[0] == node_id or self._edge_items[k].dst_item is item
                ]:
                    edge_item = self._edge_items.pop(key, None)
                    if edge_item is not None:
                        self._scene.removeItem(edge_item)
                self._node_items.pop(node_id, None)
                self._scene.removeItem(item)
                removed = True
        if removed:
            self.changed.emit()
            self.node_selected.emit(None)

    def highlight(self, node_id: str, state: str) -> None:
        item = self._node_items.get(node_id)
        if item is not None:
            item.set_highlight(state)

    def refresh_node(self, node_id: str) -> None:
        item = self._node_items.get(node_id)
        if item is not None:
            item.refresh()

    def clear_highlights(self) -> None:
        for item in self._node_items.values():
            item.set_highlight("")

    # ---------------------------------------------------------------- events
    def _on_selection(self) -> None:
        if self._loading:
            return
        selected = self._scene.selectedItems()
        if len(selected) == 1 and isinstance(selected[0], NodeItem):
            self.node_selected.emit(selected[0].node)
        else:
            self.node_selected.emit(None)

    def _port_at(self, view_pos) -> Optional[PortItem]:
        pt = view_pos.toPoint() if hasattr(view_pos, "toPoint") else view_pos
        for item in self._scene.items(self.mapToScene(pt)):
            if isinstance(item, PortItem):
                return item
        return None

    def mousePressEvent(self, event) -> None:
        if self.locked:
            return
        if event.button() == Qt.MiddleButton:
            self._panning = True
            self._pan_start = event.position()
            self.setCursor(Qt.ClosedHandCursor)
            event.accept()
            return
        if event.button() == Qt.LeftButton:
            port = self._port_at(event.position())
            if port is not None and port.is_output:
                self._pending_port = port
                self._start_temp_edge(port)
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._panning:
            delta = event.position() - self._pan_start
            self._pan_start = event.position()
            self.horizontalScrollBar().setValue(self.horizontalScrollBar().value() - int(delta.x()))
            self.verticalScrollBar().setValue(self.verticalScrollBar().value() - int(delta.y()))
            event.accept()
            return
        if self._pending_port is not None:
            self._update_temp_edge(event.position())
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if self._panning and event.button() == Qt.MiddleButton:
            self._panning = False
            self.setCursor(Qt.ArrowCursor)
            event.accept()
            return
        if self._pending_port is not None and event.button() == Qt.LeftButton:
            port = self._port_at(event.position())
            if port is not None and not port.is_output and port.node_item is not self._pending_port.node_item:
                self.connect_nodes(
                    self._pending_port.node_item.node.id,
                    self._pending_port.port_name,
                    port.node_item.node.id,
                )
            self._pending_port = None
            self._remove_temp_edge()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def select_node(self, nid, focus=True):
        item = self._node_items.get(nid)
        if item:
            self._scene.clearSelection()
            item.setSelected(True)
            if focus:
                if self.transform().m11() < 0.55:
                    self.resetTransform()
                self.ensureVisible(item, 38, 28)
                self.setFocus()

    def copy_nodes(self):
        selected = [
            i.node for i in self._scene.selectedItems() if isinstance(i, NodeItem) and i.node.type != "start"
        ]
        if not selected:
            return
        ids = {n.id for n in selected}
        self._copied = copy.deepcopy(
            (selected, [e for e in self._flow.edges if e.src in ids and e.dst in ids])
        )

    def paste_nodes(self, point=None):
        if not self._copied or not self._flow:
            return
        nodes, edges = copy.deepcopy(self._copied)
        remap = {n.id: new_id() for n in nodes}
        if point is None:
            point = self.mapToScene(self.viewport().rect().center()) - QPointF(100, 50)
        dx = point.x() - min(n.x for n in nodes)
        dy = point.y() - min(n.y for n in nodes)
        while any(
            abs(nodes[0].x + dx - n.x) < 80 and abs(nodes[0].y + dy - n.y) < 60 for n in self._flow.nodes
        ):
            dx += 40
            dy += 120
        for n in nodes:
            n.id = remap[n.id]
            n.x += dx
            n.y += dy
            n.line = 0
        self._flow.nodes.extend(nodes)
        for edge in edges:
            self._flow.set_edge(remap[edge.src], edge.src_port, remap[edge.dst])
        self.set_flow(self._flow, fit=False)
        for n in nodes:
            self._node_items[n.id].setSelected(True)
        self.ensureVisible(self._node_items[nodes[0].id])
        self.changed.emit()

    def toggle_breakpoint(self):
        for item in self._scene.selectedItems():
            if isinstance(item, NodeItem) and item.node.type != "start":
                item.node.breakpoint = not item.node.breakpoint
                item.refresh()
                self.changed.emit()
        self._on_selection()

    def contextMenuEvent(self, event):
        if self.locked:
            return
        item = self.itemAt(event.pos())
        if isinstance(item, PortItem):
            item = item.node_item
        if item and not item.isSelected():
            self._scene.clearSelection()
            item.setSelected(True)
        menu = QMenu(self)
        menu.addAction(tr("复制") + "    Ctrl+C", self.copy_nodes).setEnabled(
            bool(self._scene.selectedItems())
        )
        point = self.mapToScene(event.pos())
        menu.addAction(tr("粘贴") + "    Ctrl+V", lambda: self.paste_nodes(point)).setEnabled(
            bool(self._copied)
        )
        menu.addAction(tr("切换断点") + "    F2", self.toggle_breakpoint).setEnabled(
            isinstance(item, NodeItem)
        )
        menu.addAction(tr("删除") + "    Del", self.remove_selected).setEnabled(
            bool(self._scene.selectedItems())
        )
        menu.addSeparator()
        menu.addAction(tr("适应画布"), self.zoom_to_fit)
        menu.exec(event.globalPos())
        menu.deleteLater()

    def keyPressEvent(self, event) -> None:
        if self.locked:
            return
        if event.key() == Qt.Key_F2:
            self.toggle_breakpoint()
            return
        if event.modifiers() & Qt.ControlModifier:
            if event.key() == Qt.Key_C:
                self.copy_nodes()
                return
            if event.key() == Qt.Key_V:
                self.paste_nodes()
                return
            if event.key() == Qt.Key_A:
                for item in self._node_items.values():
                    item.setSelected(True)
                return
        if event.key() == Qt.Key_Escape:
            self._pending_port = None
            self._remove_temp_edge()
            self._scene.clearSelection()
            return
        if event.key() in (Qt.Key_Delete, Qt.Key_Backspace):
            self.remove_selected()
            event.accept()
            return
        super().keyPressEvent(event)

    def wheelEvent(self, event) -> None:
        if event.modifiers() & Qt.ControlModifier:
            factor = 1.15 if event.angleDelta().y() > 0 else 1 / 1.15
            scale = self.transform().m11() * factor
            if 0.02 <= scale <= 2.5:
                self.scale(factor, factor)
            event.accept()
            return
        super().wheelEvent(event)

    def dragEnterEvent(self, event) -> None:
        if event.mimeData().hasFormat(NODE_MIME):
            event.acceptProposedAction()
            return
        super().dragEnterEvent(event)

    def dragMoveEvent(self, event) -> None:
        if event.mimeData().hasFormat(NODE_MIME):
            event.acceptProposedAction()
            return
        super().dragMoveEvent(event)

    def dropEvent(self, event) -> None:
        if self.locked:
            return
        if event.mimeData().hasFormat(NODE_MIME):
            node_type = bytes(event.mimeData().data(NODE_MIME)).decode("utf-8")
            self.add_node(node_type, self.mapToScene(event.position().toPoint()))
            event.acceptProposedAction()
            return
        super().dropEvent(event)

    # ------------------------------------------------------------- temp edge
    def _start_temp_edge(self, port: PortItem) -> None:
        self._remove_temp_edge()
        start = port.node_item.port_point(port.port_name, True)
        path = QPainterPath(start or QPointF())
        item = QGraphicsPathItem(path)
        color = QColor(_PORT_COLORS.get(port.port_name, "#d9a441"))
        item.setPen(QPen(color, 2, Qt.DashLine))
        item.setZValue(0)
        self._scene.addItem(item)
        self._temp_edge = item

    def _update_temp_edge(self, view_pos) -> None:
        if self._temp_edge is None or self._pending_port is None:
            return
        start = self._pending_port.node_item.port_point(self._pending_port.port_name, True)
        pt = view_pos.toPoint() if hasattr(view_pos, "toPoint") else view_pos
        end = self.mapToScene(pt)
        if start is None:
            return
        dx = max(40.0, abs(end.x() - start.x()) * 0.45)
        path = QPainterPath(start)
        path.cubicTo(start + QPointF(dx, 0), end - QPointF(dx, 0), end)
        self._temp_edge.setPath(path)

    def _remove_temp_edge(self) -> None:
        if self._temp_edge is not None:
            self._scene.removeItem(self._temp_edge)
            self._temp_edge = None

    def drawBackground(self, painter: QPainter, rect: QRectF) -> None:
        painter.fillRect(rect, theme.color("field"))
        if not self.grid:
            return
        grid = 20 if self.transform().m11() > 0.38 else (100 if self.transform().m11() > 0.08 else 500)
        left = int(rect.left()) - (int(rect.left()) % grid)
        top = int(rect.top()) - (int(rect.top()) % grid)
        line = theme.color("line")
        line.setAlpha(45 if theme.art else 65)
        pen = QPen(line, 1)
        painter.setPen(pen)
        x = left
        while x < rect.right():
            painter.drawLine(QPointF(x, rect.top()), QPointF(x, rect.bottom()))
            x += grid
        y = top
        while y < rect.bottom():
            painter.drawLine(QPointF(rect.left(), y), QPointF(rect.right(), y))
            y += grid
        if theme.art and grid == 20:
            from .ornaments import seal

            painter.save()
            painter.setOpacity(0.28)
            painter.setRenderHint(QPainter.Antialiasing)
            for x in range((left // 160) * 160, int(rect.right()) + 161, 160):
                for y in range((top // 160) * 160, int(rect.bottom()) + 161, 160):
                    seal(painter, x, y, 6)
            painter.restore()
