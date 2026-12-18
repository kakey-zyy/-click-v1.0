from __future__ import annotations

import threading
import time
from typing import Optional

import numpy as np
from PySide6.QtCore import QPoint, QRect, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QImage, QPainter, QPen
from PySide6.QtWidgets import QWidget

from app.i18n import tr

from ..capture import CaptureManager
from ..models import Rect, Rule
from . import theme


class PreviewWorker(QThread):
    frame_ready = Signal(object)
    error = Signal(str)

    def __init__(self, hwnd: int, backend: str, interval_ms: int, parent=None) -> None:
        super().__init__(parent)
        self._hwnd = int(hwnd)
        self._backend = backend
        self._interval = max(0.08, interval_ms / 1000.0)
        self._stop_event = threading.Event()
        self._last_error = ""
        self._last_error_time = 0.0

    def run(self) -> None:
        capture = CaptureManager(self._backend)
        while not self._stop_event.is_set():
            try:
                frame = capture.capture(self._hwnd)
                self._last_error = ""
                self.frame_ready.emit(frame)
            except Exception as exc:
                now = time.monotonic()
                message = str(exc)
                if message != self._last_error or now - self._last_error_time > 4.0:
                    self._last_error = message
                    self._last_error_time = now
                    self.error.emit(message)
            self._stop_event.wait(self._interval)

    def stop(self) -> None:
        self._stop_event.set()
        self.wait(2500)


class PreviewWidget(QWidget):
    region_selected = Signal(object)  # (x, y, w, h)
    point_selected = Signal(int, int)
    selection_cancelled = Signal()

    ACCENT = QColor("#d9a441")
    BLUE = QColor("#5aa9e6")
    GREEN = QColor("#4cc38a")
    CLICK = QColor("#ff9f43")
    MUTED = QColor("#7a849a")
    BG = QColor("#0b0d12")
    BORDER = QColor("#252b39")
    ERROR = QColor("#e26055")

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setMinimumSize(360, 240)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMouseTracking(True)

        self._frame: Optional[np.ndarray] = None
        self._qimage: Optional[QImage] = None
        self._overlay: Optional[Rule] = None
        self._matches: list[dict] = []
        self._pulses: list[tuple[int, int, float]] = []
        self._mode: Optional[str] = None
        self._drag_start: Optional[QPoint] = None
        self._drag_now: Optional[QPoint] = None
        self._error = ""
        self._paused = False
        self._live_text = ""
        self._coord_scale = 1.0

        self._pulse_timer = QTimer(self)
        self._pulse_timer.setInterval(33)
        self._pulse_timer.timeout.connect(self._on_pulse_tick)

    # ------------------------------------------------------------------ data
    def set_frame(self, frame: np.ndarray) -> None:
        if self._mode is not None:
            return  # freeze the image while the user is selecting
        self._frame = frame
        height, width = frame.shape[:2]
        rgb = np.ascontiguousarray(frame[:, :, ::-1])
        self._qimage = QImage(rgb.data, width, height, 3 * width, QImage.Format_RGB888).copy()
        self._error = ""
        self.update()

    def clear(self) -> None:
        self._frame = None
        self._qimage = None
        self._matches = []
        self._overlay = None
        self._error = ""
        self.update()

    def set_overlay(self, rule: Optional[Rule]) -> None:
        self._overlay = rule
        self.update()

    def set_matches(self, matches: list[dict]) -> None:
        self._matches = matches or []
        self.update()

    def set_error(self, message: str) -> None:
        self._error = message or ""
        self.update()

    def set_paused(self, paused: bool) -> None:
        self._paused = paused
        self.update()

    def set_coord_scale(self, percent: int) -> None:
        self._coord_scale = max(0.1, min(4.0, float(percent) / 100.0))
        self.update()

    @property
    def _scale_active(self) -> bool:
        return abs(self._coord_scale - 1.0) > 1e-6

    def _scaled(self, x: float, y: float) -> tuple[float, float]:
        return x * self._coord_scale, y * self._coord_scale

    def add_pulse(self, x: int, y: int) -> None:
        self._pulses.append((int(x), int(y), time.monotonic()))
        if not self._pulse_timer.isActive():
            self._pulse_timer.start()
        self.update()

    def has_frame(self) -> bool:
        return self._qimage is not None

    def frame(self) -> Optional[np.ndarray]:
        return self._frame

    # -------------------------------------------------------------- selection
    def start_select(self, mode: str) -> None:
        self._mode = mode
        self._drag_start = None
        self._drag_now = None
        self.setFocus(Qt.MouseFocusReason)
        self.setCursor(Qt.CrossCursor)
        self.update()

    def cancel_select(self) -> None:
        if self._mode is None:
            return
        self._mode = None
        self._drag_start = None
        self._drag_now = None
        self.unsetCursor()
        self.selection_cancelled.emit()
        self.update()

    @property
    def selecting(self) -> bool:
        return self._mode is not None

    # ------------------------------------------------------------------ paint
    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)

        outer = self.rect().adjusted(1, 1, -1, -1)
        painter.setBrush(theme.color("field"))
        painter.setPen(QPen(theme.color("line"), 1))
        painter.drawRoundedRect(outer, 10, 10)

        if self._qimage is None:
            self._paint_placeholder(painter)
            self._paint_error(painter)
            return

        img_rect, _ = self._fit_metrics()
        painter.save()
        path_rect = img_rect.adjusted(-1, -1, 1, 1)
        painter.setPen(Qt.NoPen)
        painter.drawRoundedRect(path_rect, 4, 4)
        painter.drawImage(img_rect, self._qimage)
        painter.restore()

        frame_w, frame_h = self._qimage.width(), self._qimage.height()
        painter.setClipRect(img_rect)
        self._paint_overlay(painter, img_rect, frame_w, frame_h)
        self._paint_matches(painter)
        self._paint_pulses(painter)
        self._paint_drag(painter)
        painter.setClipping(False)

        self._paint_hint(painter, img_rect)
        self._paint_error(painter)
        if self._scale_active:
            self._paint_badge(
                painter,
                tr("坐标缩放 {0}%", f"{self._coord_scale * 100:.0f}"),
                self.CLICK,
                align_right=False,
            )
        if self._paused:
            self._paint_badge(painter, tr("预览已暂停"), self.MUTED)

    def _paint_placeholder(self, painter: QPainter) -> None:
        area = self.rect().adjusted(8, 8, -8, -8)
        center = area.center()
        if theme.art:
            theme.paint_art(painter, area.adjusted(20, 20, -20, -106))
            from .ornaments import picture_frame

            picture_frame(painter, area)
            top = max(8, area.height() - 95)
        else:
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(theme.color("line"), 1))
            painter.drawRect(area.adjusted(6, 6, -6, -6))
            y = center.y() - 52
            painter.setPen(QPen(theme.color("accent"), 1.5))
            painter.drawEllipse(QPoint(center.x(), y), 23, 23)
            painter.drawEllipse(QPoint(center.x(), y), 4, 4)
            for sign in (-1, 1):
                painter.drawLine(center.x() + sign * 14, y, center.x() + sign * 38, y)
                painter.drawLine(center.x(), y + sign * 14, center.x(), y + sign * 38)
            top = area.height() // 2 + 4

        if self._paused:
            title_text = tr("实时预览已关闭")
            hint_text = tr("勾选右上角的「实时预览」后显示画面")
        else:
            title_text = tr("选择目标窗口")
            hint_text = tr("选中窗口后，这里会显示实时画面\n可以拖拽框选识别区域，或截取模板")

        painter.setPen(theme.color("ink"))
        font = QFont(self.font())
        font.setPointSizeF(11)
        font.setBold(True)
        painter.setFont(font)
        painter.drawText(area.adjusted(0, top, 0, 0), Qt.AlignHCenter | Qt.AlignTop, title_text)
        font.setPointSizeF(9)
        font.setBold(False)
        painter.setFont(font)
        painter.setPen(theme.color("muted"))
        painter.drawText(
            area.adjusted(10, top + 28, -10, 0),
            Qt.AlignHCenter | Qt.AlignTop | Qt.TextWordWrap,
            hint_text,
        )

    def _paint_overlay(self, painter: QPainter, img_rect: QRect, frame_w: int, frame_h: int) -> None:
        rule = self._overlay
        if rule is None:
            return
        if rule.type in ("template_click", "template_watch"):
            color = self.BLUE if rule.type == "template_watch" else self.ACCENT
            region = rule.region
            if not region.is_empty():
                self._draw_region(painter, region, color, tr("搜索区域"))
        elif rule.type == "area_click":
            region = rule.region
            if region.is_empty():
                region = Rect(0, 0, frame_w, frame_h)
                self._draw_region(painter, region, self.ACCENT, tr("随机点击区域（全窗口）"), fill_alpha=14)
            else:
                self._draw_region(painter, region, self.ACCENT, tr("随机点击区域"))
            if self._scale_active:
                sx, sy = self._scaled(region.x, region.y)
                self._draw_region(
                    painter,
                    Rect(
                        sx,
                        sy,
                        region.w * self._coord_scale,
                        region.h * self._coord_scale,
                    ),
                    self.CLICK,
                    tr("实际点击范围 {0}%", f"{self._coord_scale * 100:.0f}"),
                    fill_alpha=10,
                )
        elif rule.type == "point_click":
            self._draw_point(painter, rule.point_x, rule.point_y)
            if self._scale_active:
                ex, ey = self._scaled(rule.point_x, rule.point_y)
                self._draw_connector(painter, rule.point_x, rule.point_y, ex, ey)
                self._draw_click_marker(
                    painter, ex, ey, tr("实际点击 {0}%", f"{self._coord_scale * 100:.0f}")
                )

    def _draw_region(
        self, painter: QPainter, region, color: QColor, label: str, fill_alpha: int = 26
    ) -> None:
        rect = self._map_rect(region.x, region.y, region.w, region.h)
        if rect.width() <= 0 or rect.height() <= 0:
            return
        fill = QColor(color)
        fill.setAlpha(fill_alpha)
        pen = QPen(color, 1.4, Qt.DashLine)
        painter.setPen(pen)
        painter.setBrush(fill)
        painter.drawRect(rect)

        if rect.width() > 60 and rect.height() > 20:
            painter.setPen(QColor(color).lighter(120))
            font = QFont(self.font())
            font.setPointSizeF(8)
            painter.setFont(font)
            text_rect = QRect(rect.x() + 6, rect.y() + 4, max(10, rect.width() - 12), 16)
            painter.drawText(text_rect, Qt.AlignLeft | Qt.AlignTop, label)

    def _draw_point(self, painter: QPainter, x: int, y: int) -> None:
        point = self._map_point(x, y)
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(self.GREEN, 1.6))
        painter.drawEllipse(point, 8, 8)
        painter.drawLine(point.x() - 13, point.y(), point.x() - 3, point.y())
        painter.drawLine(point.x() + 3, point.y(), point.x() + 13, point.y())
        painter.drawLine(point.x(), point.y() - 13, point.x(), point.y() - 3)
        painter.drawLine(point.x(), point.y() + 3, point.x(), point.y() + 13)
        font = QFont(self.font())
        font.setPointSizeF(8)
        painter.setFont(font)
        painter.setPen(self.GREEN)
        painter.drawText(point.x() + 12, point.y() - 10, f"({x}, {y})")

    def _paint_matches(self, painter: QPainter) -> None:
        if not self._matches:
            return
        painter.setBrush(Qt.NoBrush)
        pen = QPen(self.GREEN, 1.4)
        painter.setPen(pen)
        font = QFont(self.font())
        font.setPointSizeF(7.5)
        painter.setFont(font)
        rule = self._overlay
        for match in self._matches:
            rect = self._map_rect(
                int(match.get("x", 0)),
                int(match.get("y", 0)),
                int(match.get("w", 0)),
                int(match.get("h", 0)),
            )
            painter.drawRect(rect)
            if rect.width() > 34:
                painter.drawText(
                    rect.x() + 2,
                    rect.y() - 3,
                    f"{float(match.get('score', 0)) * 100:.0f}%",
                )
            if rule is not None and rule.type == "template_click":
                cx = float(match.get("cx", match.get("x", 0) + match.get("w", 0) / 2))
                cy = float(match.get("cy", match.get("y", 0) + match.get("h", 0) / 2))
                ex, ey = self._scaled(cx + rule.offset_x, cy + rule.offset_y)
                self._draw_connector(painter, cx, cy, ex, ey)
                self._draw_click_marker(painter, ex, ey)

    def _paint_pulses(self, painter: QPainter) -> None:
        now = time.monotonic()
        pen = QPen(QColor(217, 164, 65, 200), 1.6)
        painter.setPen(pen)
        painter.setBrush(Qt.NoBrush)
        for x, y, stamp in self._pulses:
            age = now - stamp
            if age > 0.6:
                continue
            point = self._map_point(x, y)
            radius = int(4 + age * 26)
            color = QColor(217, 164, 65)
            color.setAlpha(max(0, int(220 * (1 - age / 0.6))))
            painter.setPen(QPen(color, 1.6))
            painter.drawEllipse(point, radius, radius)

    def _paint_drag(self, painter: QPainter) -> None:
        if self._mode != "region" or self._drag_start is None or self._drag_now is None:
            if self._mode == "point" and self._drag_now is not None:
                point = self._map_point(self._drag_now.x(), self._drag_now.y())
                painter.setPen(QPen(self.ACCENT, 1.4, Qt.DashLine))
                painter.setBrush(Qt.NoBrush)
                painter.drawEllipse(point, 7, 7)
                painter.drawLine(point.x() - 14, point.y(), point.x() + 14, point.y())
                painter.drawLine(point.x(), point.y() - 14, point.x(), point.y() + 14)
            return

        x0 = min(self._drag_start.x(), self._drag_now.x())
        y0 = min(self._drag_start.y(), self._drag_now.y())
        x1 = max(self._drag_start.x(), self._drag_now.x())
        y1 = max(self._drag_start.y(), self._drag_now.y())
        rect = self._map_rect(x0, y0, x1 - x0, y1 - y0)
        fill = QColor(self.ACCENT)
        fill.setAlpha(45)
        painter.setBrush(fill)
        painter.setPen(QPen(self.ACCENT, 1.5, Qt.DashLine))
        painter.drawRect(rect)
        painter.setPen(QColor("#f4dca8"))
        font = QFont(self.font())
        font.setPointSizeF(8)
        painter.setFont(font)
        painter.drawText(rect.x(), rect.y() - 5, f"{x1 - x0} × {y1 - y0}")

    def _paint_hint(self, painter: QPainter, img_rect: QRect) -> None:
        text = ""
        if self._mode == "region":
            text = tr("拖拽框选区域    Esc 取消")
        elif self._mode == "point":
            text = tr("单击画面取点    Esc 取消")
        if not text:
            return
        font = QFont(self.font())
        font.setPointSizeF(9)
        painter.setFont(font)
        metrics = QFontMetrics(font)
        width = metrics.horizontalAdvance(text) + 26
        height = 28
        box = QRect(img_rect.center().x() - width // 2, img_rect.top() + 14, width, height)
        painter.setBrush(QColor(16, 18, 25, 230))
        painter.setPen(QPen(QColor(217, 164, 65, 160), 1))
        painter.drawRoundedRect(box, 14, 14)
        painter.setPen(QColor("#f0c877"))
        painter.drawText(box, Qt.AlignCenter, text)

    def _paint_error(self, painter: QPainter) -> None:
        if not self._error:
            return
        font = QFont(self.font())
        font.setPointSizeF(8.5)
        painter.setFont(font)
        metrics = QFontMetrics(font)
        text = metrics.elidedText(self._error, Qt.ElideRight, self.width() - 60)
        width = min(self.width() - 36, metrics.horizontalAdvance(text) + 28)
        box = QRect(18, self.height() - 42, width, 26)
        painter.setBrush(QColor(90, 32, 30, 225))
        painter.setPen(QPen(QColor(226, 96, 85, 180), 1))
        painter.drawRoundedRect(box, 8, 8)
        painter.setPen(QColor("#ffb3ac"))
        painter.drawText(box.adjusted(10, 0, -10, 0), Qt.AlignVCenter | Qt.AlignLeft, text)

    def _draw_connector(self, painter: QPainter, x0: float, y0: float, x1: float, y1: float) -> None:
        if abs(x1 - x0) < 2 and abs(y1 - y0) < 2:
            return
        color = QColor(self.CLICK)
        color.setAlpha(170)
        painter.setPen(QPen(color, 1.0, Qt.DashLine))
        painter.setBrush(Qt.NoBrush)
        painter.drawLine(self._map_point(x0, y0), self._map_point(x1, y1))

    def _draw_click_marker(self, painter: QPainter, x: float, y: float, label: str | None = None) -> None:
        point = self._map_point(x, y)
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(self.CLICK, 1.5))
        painter.drawEllipse(point, 5, 5)
        painter.drawLine(point.x() - 9, point.y(), point.x() + 9, point.y())
        painter.drawLine(point.x(), point.y() - 9, point.x(), point.y() + 9)
        if label:
            font = QFont(self.font())
            font.setPointSizeF(8)
            painter.setFont(font)
            painter.setPen(self.CLICK)
            painter.drawText(point.x() + 9, point.y() - 7, label)

    def _paint_badge(self, painter: QPainter, text: str, color: QColor, align_right: bool = True) -> None:
        font = QFont(self.font())
        font.setPointSizeF(8)
        painter.setFont(font)
        metrics = QFontMetrics(font)
        width = metrics.horizontalAdvance(text) + 20
        x = self.width() - width - 16 if align_right else 16
        box = QRect(x, 14, width, 24)
        painter.setBrush(QColor(16, 18, 25, 220))
        painter.setPen(QPen(color, 1))
        painter.drawRoundedRect(box, 12, 12)
        painter.setPen(color)
        painter.drawText(box, Qt.AlignCenter, text)

    # --------------------------------------------------------- mouse/keyboard
    def mousePressEvent(self, event) -> None:
        if self._mode is None:
            return super().mousePressEvent(event)
        if event.button() == Qt.RightButton:
            self.cancel_select()
            return
        if event.button() != Qt.LeftButton or self._qimage is None:
            return
        point = self._widget_to_client(event.position().toPoint())
        self._drag_start = point
        self._drag_now = point
        self.update()

    def mouseMoveEvent(self, event) -> None:
        if self._mode is None:
            return super().mouseMoveEvent(event)
        if self._drag_start is not None:
            self._drag_now = self._widget_to_client(event.position().toPoint())
            self.update()

    def mouseReleaseEvent(self, event) -> None:
        if self._mode is None:
            return super().mouseReleaseEvent(event)
        if event.button() != Qt.LeftButton:
            return
        if self._qimage is None or self._drag_start is None:
            return
        end = self._widget_to_client(event.position().toPoint())
        start = self._drag_start
        mode = self._mode
        self._mode = None
        self._drag_start = None
        self._drag_now = None
        self.unsetCursor()

        if mode == "point":
            self.point_selected.emit(end.x(), end.y())
        else:
            x0 = min(start.x(), end.x())
            y0 = min(start.y(), end.y())
            x1 = max(start.x(), end.x())
            y1 = max(start.y(), end.y())
            width, height = x1 - x0, y1 - y0
            if width >= 4 and height >= 4:
                self.region_selected.emit((x0, y0, width, height))
            else:
                self.selection_cancelled.emit()
        self.update()

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key_Escape and self._mode is not None:
            self.cancel_select()
            return
        super().keyPressEvent(event)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.update()

    # ------------------------------------------------------------------ utils
    def _fit_metrics(self) -> tuple[QRect, float]:
        if self._qimage is None:
            return QRect(), 1.0
        frame_w = self._qimage.width()
        frame_h = self._qimage.height()
        area = self.rect().adjusted(14, 14, -14, -14)
        if area.width() <= 0 or area.height() <= 0:
            return QRect(), 1.0
        scale = min(area.width() / frame_w, area.height() / frame_h)
        scale = min(scale, 2.5)
        width = max(1, int(frame_w * scale))
        height = max(1, int(frame_h * scale))
        x = area.x() + (area.width() - width) // 2
        y = area.y() + (area.height() - height) // 2
        return QRect(x, y, width, height), scale

    def _map_point(self, x: float, y: float) -> QPoint:
        rect, scale = self._fit_metrics()
        return QPoint(int(rect.x() + x * scale), int(rect.y() + y * scale))

    def _map_rect(self, x: int, y: int, w: int, h: int) -> QRect:
        rect, scale = self._fit_metrics()
        return QRect(
            int(rect.x() + x * scale),
            int(rect.y() + y * scale),
            max(1, int(w * scale)),
            max(1, int(h * scale)),
        )

    def _widget_to_client(self, point: QPoint) -> QPoint:
        if self._qimage is None:
            return QPoint(0, 0)
        rect, scale = self._fit_metrics()
        if scale <= 0:
            return QPoint(0, 0)
        x = int((point.x() - rect.x()) / scale)
        y = int((point.y() - rect.y()) / scale)
        x = min(max(0, x), self._qimage.width() - 1)
        y = min(max(0, y), self._qimage.height() - 1)
        return QPoint(x, y)

    def _on_pulse_tick(self) -> None:
        now = time.monotonic()
        self._pulses = [p for p in self._pulses if now - p[2] <= 0.6]
        if not self._pulses:
            self._pulse_timer.stop()
        self.update()
