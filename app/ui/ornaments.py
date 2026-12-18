"""Scalable ornaments drawn in Qt logical pixels and confined to chrome."""

import math
from PySide6.QtCore import Qt, QPointF, QRectF
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import QWidget, QPushButton, QFrame
from . import theme

PAIRS = {
    "luna": ("#f2cc88", "#ac9bed"),
    "iris": ("#845197", "#ce719b"),
    "rose": ("#ad3446", "#477463"),
    "stars": ("#85dafe", "#ffdd9c"),
}


def ink(i=0):
    return QColor(PAIRS[theme.current][i])


def star(p, x, y, r, c):
    p.setPen(Qt.NoPen)
    p.setBrush(c)
    p.drawPolygon(
        QPolygonF(
            [
                QPointF(
                    x + math.cos(i * math.pi / 4) * r * (0.27 if i % 2 else 1),
                    y + math.sin(i * math.pi / 4) * r * (0.27 if i % 2 else 1),
                )
                for i in range(8)
            ]
        )
    )


def seal(p, x, y, r):
    p.save()
    p.translate(x, y)
    p.scale(r / 12, r / 12)
    a, b = ink(), ink(1)
    p.setPen(Qt.NoPen)
    if theme.current == "luna":
        path = QPainterPath()
        path.addEllipse(QPointF(), 11, 11)
        cut = QPainterPath()
        cut.addEllipse(QPointF(4, -4), 10, 10)
        p.fillPath(path.subtracted(cut), a)
        star(p, 5, -4, 6, b)
    elif theme.current == "stars":
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(a, 1))
        p.drawEllipse(QPointF(), 8, 8)
        p.rotate(45)
        star(p, 0, 0, 10, a)
        p.rotate(-45)
        star(p, 0, 0, 14, b)
    elif theme.current == "iris":
        for i in range(5):
            p.setBrush(a if i % 2 else b)
            p.drawEllipse(QRectF(-3.7, -11, 7.4, 10))
            p.rotate(72)
        p.setBrush(QColor("#ffe0a3"))
        p.drawEllipse(QPointF(), 2.8, 2.8)
    else:
        for angle in (-45, 45):
            p.save()
            p.rotate(angle)
            p.setBrush(b)
            p.drawEllipse(QRectF(-3.7, -13, 7.4, 13))
            p.restore()
        for dx, dy in ((-4, 2), (4, 2), (0, 8)):
            p.setBrush(a)
            p.drawEllipse(QPointF(dx, dy), 4, 4)
            p.setBrush(QColor("#ffdabc"))
            p.drawEllipse(QPointF(dx - 1, dy - 1), 1, 1)
    p.restore()


class Ribbon(QWidget):
    def __init__(self, small=False):
        super().__init__()
        self.small = small
        self.setAttribute(Qt.WA_TransparentForMouseEvents)

    def paintEvent(self, event):
        if not theme.art or self.width() < 54:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.translate(self.width() / 2, self.height() / 2)
        w = min(self.width() / 2 - 10, 210)
        a, b = ink(), ink(1)
        if self.small or w < 68:
            p.setPen(QPen(a, 1))
            for sign in (1, -1):
                p.drawLine(QPointF(15 * sign, 0), QPointF(w * sign, 0))
                star(p, sign * (w - 3), 0, 4, b)
                p.setPen(QPen(a, 1))
            seal(p, 0, 0, 9)
        elif theme.current == "iris":
            for k in range(-2, 3):
                path = QPainterPath(QPointF(-w, 5 * k + 5))
                path.cubicTo(-w * 0.4, 5 * k - 16, w * 0.4, 5 * k + 16, w, 5 * k - 5)
                p.setPen(QPen(theme.color("line"), 1))
                p.setBrush(Qt.NoBrush)
                p.drawPath(path)
            for i in range(5):
                x = w * (i - 2) * 0.37
                y = (5, -5, 7, 2, -4)[i]
                if i == 2:
                    seal(p, x, y - 6, 12)
                else:
                    p.setPen(QPen(a, 1.6))
                    p.drawLine(QPointF(x + 3, y), QPointF(x + 3, y - 15))
                    p.setBrush(a)
                    p.drawEllipse(QPointF(x, y), 3.5, 2.3)
            for x, y in [(-0.9, -17), (0.23, 18), (0.95, 12)]:
                seal(p, w * x, y, 5)
        elif theme.current == "rose":
            for sign in (1, -1):
                p.save()
                p.scale(sign, 1)
                p.setPen(QPen(b, 1.2))
                path = QPainterPath(QPointF(0, 4))
                path.quadTo(w * 0.5, 16, w, -9)
                p.drawPath(path)
                for i in range(1, 10):
                    t = i / 10
                    p.save()
                    p.translate(w * t, 4 + 24 * t - 37 * t * t)
                    p.rotate(-t * 18 + (-34 if i % 2 else 34))
                    p.setPen(Qt.NoPen)
                    p.setBrush(b)
                    p.drawEllipse(QRectF(0, -2.3, min(13, w * 0.095), 4.6))
                    p.restore()
                seal(p, w * 0.65, 1, 7)
                star(p, w * 0.34, -12, 5, a)
                p.restore()
            p.setBrush(a)
            p.setPen(Qt.NoPen)
            for sign in (-1, 1):
                p.drawPolygon(QPolygonF([QPointF(0, 2), QPointF(sign * 15, -10), QPointF(sign * 16, 6)]))
                p.drawPolygon(
                    QPolygonF(
                        [QPointF(0, 1), QPointF(sign * 5, 1), QPointF(sign * 12, 19), QPointF(sign * 5, 16)]
                    )
                )
            p.setBrush(QColor("#eab465"))
            p.drawEllipse(QPointF(0, 1), 4, 4)
        elif theme.current == "luna":
            for sign in (-1, 1):
                p.save()
                p.scale(sign, 1)
                p.setPen(QPen(b, 1))
                path = QPainterPath(QPointF(0, -22))
                path.quadTo(w * 0.54, 34, w, -26)
                p.drawPath(path)
                for t in (0.23, 0.5, 0.81):
                    y = -22 + 112 * t - 116 * t * t
                    p.setPen(QPen(a, 0.8))
                    p.drawLine(QPointF(w * t, y), QPointF(w * t, y + 10))
                    star(p, w * t, y + 11, 5, a)
                star(p, w * 0.53, -14, 4, b)
                p.restore()
            seal(p, 0, 0, 16)
        else:
            points = [QPointF(w * i / 4, y) for i, y in zip(range(-4, 5), (8, -9, 4, -14, 0, 9, -10, -4, 10))]
            p.setPen(QPen(theme.color("line"), 1.6))
            p.drawPolyline(QPolygonF(points))
            for i, pt in enumerate(points):
                if i == 4:
                    seal(p, 0, 0, 13)
                else:
                    star(p, pt.x(), pt.y(), 4 + i % 3, a if i % 2 else b)
            for i in range(22):
                star(p, w * math.sin(37 * i), 21 * math.cos(43 * i), 1.5, a)
        p.end()


class ModeButton(QPushButton):
    def paintEvent(self, event):
        super().paintEvent(event)
        if not theme.art:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        x = self.width() / 2
        if self.isChecked():
            seal(p, x, 11, 7)
            p.setPen(QPen(ink(), 1))
            for sign in (-1, 1):
                p.drawLine(QPointF(x + sign * 9, 50), QPointF(x + sign * (x - 9), 50))
            star(p, x, 50, 4, ink())
        elif self.underMouse():
            star(p, x, 50, 4, ink())
        p.end()


class Panel(QFrame):
    def paintEvent(self, event):
        super().paintEvent(event)
        if not theme.art:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(ink(), 1))
        p.drawLine(10, 1, min(54, self.width() - 20), 1)
        seal(p, self.width() - 10, 9, 6)
        p.end()


def picture_frame(p, area):
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    p.setBrush(Qt.NoBrush)
    p.setPen(QPen(ink(), 1))
    rect = QRectF(area).adjusted(9, 9, -9, -9)
    p.drawRoundedRect(rect, 14, 14)
    for pt, sx, sy in (
        (rect.topLeft(), 1, 1),
        (rect.topRight(), -1, 1),
        (rect.bottomLeft(), 1, -1),
        (rect.bottomRight(), -1, -1),
    ):
        p.save()
        p.translate(pt)
        p.scale(sx, sy)
        p.setPen(QPen(ink(), 1.5))
        p.drawLine(7, 38, 7, 64)
        p.drawLine(38, 7, 64, 7)
        p.setBrush(theme.color("field"))
        p.drawEllipse(QPointF(16, 16), 15, 15)
        seal(p, 16, 16, 11)
        star(p, 7, 34, 4, ink())
        star(p, 34, 7, 4, ink())
        p.restore()
    p.restore()


class Emblem(QWidget):
    def __init__(self, icon):
        super().__init__()
        self.icon = icon
        self.setFixedHeight(82 if theme.art else 54)

    def changeEvent(self, e):
        super().changeEvent(e)
        self.setFixedHeight(82 if theme.art else 54)

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.translate(self.width() / 2, self.height() / 2)
        if not theme.art:
            p.drawPixmap(-27, -27, self.icon)
            p.end()
            return
        a, b = ink(), ink(1)
        p.setPen(QPen(b, 1))
        p.drawEllipse(QPointF(), 37, 37)
        for sign in (1, -1):
            p.setPen(QPen(a, 1))
            p.drawLine(43 * sign, 0, 73 * sign, 0)
            star(p, 56 * sign, 0, 5, a)
            star(p, 42 * sign, -14, 3, b)
        p.setPen(QPen(a, 1.7))
        p.setBrush(theme.color("surface"))
        if theme.current == "luna":
            for sign in (1, -1):
                p.save()
                p.scale(sign, 1)
                path = QPainterPath(QPointF(0, 6))
                path.quadTo(12, -1, 26, 2)
                path.lineTo(26, 17)
                path.quadTo(14, 14, 0, 22)
                path.closeSubpath()
                p.drawPath(path)
                p.drawLine(0, 25, 24, 21)
                p.restore()
            seal(p, 0, -14, 12)
        elif theme.current == "iris":
            p.drawRoundedRect(QRectF(-24, 1, 48, 20), 2, 2)
            for i in range(-3, 4):
                p.drawLine(i * 6, 1, i * 6, 21)
                if i not in (-1, 3):
                    p.fillRect(i * 6 - 2, 1, 4, 12, a)
            seal(p, 0, -14, 12)
        elif theme.current == "rose":
            p.drawEllipse(QRectF(13, -4, 14, 13))
            path = QPainterPath(QPointF(-20, -6))
            path.cubicTo(-20, 24, 20, 24, 20, -6)
            path.closeSubpath()
            p.drawPath(path)
            p.drawLine(-23, 19, 23, 19)
            p.drawLine(-14, 22, 14, 22)
            for x in (-7, 0, 7):
                path = QPainterPath(QPointF(x, -11))
                path.cubicTo(x + 6, -16, x - 5, -19, x, -24)
                p.drawPath(path)
            seal(p, 0, 3, 6)
        else:
            p.setBrush(Qt.NoBrush)
            p.rotate(-28)
            p.drawEllipse(QPointF(), 32, 12)
            p.drawEllipse(QPointF(), 20, 20)
            p.rotate(28)
            seal(p, 0, 0, 13)
            star(p, 25, -17, 6, b)
        p.end()
