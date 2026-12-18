"""Theme-aware vector controls for the desktop workspace."""
from functools import lru_cache
from PySide6.QtCore import Qt, QSize, QRect, QRectF
from PySide6.QtGui import QPainter, QPixmap, QIcon, QPen
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QPushButton
from . import theme

PATHS = {
    "click": "M5 4L8 20L12 15L17 21L20 18L15 12L21 10Z M4 10L2 11M10 4L11 2",
    "workflow": "M2 9H8V15H2Z M16 2H22V8H16Z M16 16H22V22H16Z M8 12H12M16 5H12V19H16",
    "macro": "M4 5H20Q22 5 22 7V17Q22 19 20 19H4Q2 19 2 17V7Q2 5 4 5Z M6 9h.2M10 9h.2M14 9h.2M18 9h.2M7 12h.2M11 12h.2M15 12h.2M8 15H16",
    "sync": "M2 4H13V12H2Z M11 14H22V21H11Z M17 6H21V10M3 16V19H7",
    "projection": "M2 4H22V18H2Z M8 21H16M12 18V21 M12 10H19V15H12Z",
    "settings": "M3 6H7M11 6H21M3 12H14M18 12H21M3 18H6M10 18H21 M7 6a2 2 0 1 0 4 0a2 2 0 1 0 -4 0 M14 12a2 2 0 1 0 4 0a2 2 0 1 0 -4 0 M6 18a2 2 0 1 0 4 0a2 2 0 1 0 -4 0",
    "refresh": "M20 9A8 8 0 1 0 20 15M20 3V9H14",
    "copy": "M9 9H21V21H9Z M5 15H3V3H15V5",
    "delete": "M3 6H21M9 6V3H15V6M5 6L6 21H18L19 6M10 10V17M14 10V17",
    "up": "M12 20V4M5 11L12 4L19 11",
    "down": "M12 4V20M5 13L12 20L19 13",
    "edit": "M4 15L16 3L21 8L9 20L3 21Z M13 6L18 11",
    "eye": "M2 12Q12 -3 22 12Q12 27 2 12Z M9 12a3 3 0 1 0 6 0a3 3 0 1 0 -6 0",
    "hidden": "M3 3L21 21 M9 5Q16 2 22 12L19 16 M5 8L2 12Q8 21 15 19",
    "pause": "M6 4H9V20H6Z M15 4H18V20H15Z",
    "play": "M6 4L20 12L6 20Z",
    "center": "M3 12H8M16 12H21M12 3V8M12 16V21 M4 12a8 8 0 1 0 16 0a8 8 0 1 0 -16 0",
    "fit": "M3 9V4H9M15 4H21V9M21 15V20H15M9 20H3V15M7 9H17V15H7Z",
    "check": "M3 12L9 18L21 5",
    "step": "M4 5L15 12L4 19Z M19 5V19",
    "import": "M12 3V15M7 10L12 15L17 10M3 15V21H21V15",
    "export": "M12 16V3M7 8L12 3L17 8M3 15V21H21V15",
    "record": "M2 12a10 10 0 1 0 20 0a10 10 0 1 0 -20 0 M8 12a4 4 0 1 0 8 0a4 4 0 1 0 -8 0",
    "more": "M5 12h.5M12 12h.5M19 12h.5",
    "undo": "M9 5L3 11L9 17M3 11H15Q21 11 21 19",
    "redo": "M15 5L21 11L15 17M21 11H9Q3 11 3 19",
}


@lru_cache(maxsize=192)
def vector(key, color):
    width = 3.5 if key == "more" else 1.8
    svg = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><path d="{PATHS[key]}" fill="none" stroke="{color}" stroke-width="{width}" stroke-linecap="round" stroke-linejoin="round"/></svg>'
    pixmap = QPixmap(72, 72)
    pixmap.fill(Qt.transparent)
    p = QPainter(pixmap)
    QSvgRenderer(svg.encode()).render(p)
    p.end()
    return pixmap


def icon_button(btn, key, tip=None):
    tip = tip or btn.toolTip() or btn.text()
    btn.setProperty("glyph", key)
    btn.setProperty("role", "icon")
    btn.setAccessibleName(tip)
    btn.setToolTip(tip)
    btn.setToolTipDuration(6000)
    btn.setCursor(Qt.PointingHandCursor)
    btn.setText("")
    btn.setFixedSize(32, 32)
    btn.setIconSize(QSize(18, 18))
    color = "danger" if key in ("delete", "record") else "muted" if key == "hidden" else "ink"
    btn.setIcon(QIcon(vector(key, theme.colors.get(color, "#364756"))))
    return btn


def refresh_icons(window):
    for btn in window.findChildren(QPushButton):
        key = btn.property("glyph")
        if key:
            icon_button(btn, key)


class Navigation(QPushButton):
    def __init__(self, key, title):
        super().__init__(title)
        self.key = key
        self.setToolTip(title)
        self.setAccessibleName(title)
        self.setFixedSize(78, 68)
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        active = self.isChecked()
        color = theme.color("accent" if active or self.underMouse() else "muted")
        if active or self.underMouse() or self.hasFocus():
            p.setBrush(theme.color("tint" if active else "field"))
            p.setPen(QPen(color, 1) if self.hasFocus() else Qt.NoPen)
            p.drawRoundedRect(QRectF(3, 2, 72, 64), 10, 10)
        if active:
            p.fillRect(3, 22, 3, 24, color)
        p.drawPixmap(QRect(27, 11, 24, 24), vector(self.key, color.name()))
        font = self.font()
        font.setPixelSize(12)
        font.setBold(active)
        p.setFont(font)
        p.setPen(color)
        p.drawText(QRect(2, 38, 74, 22), Qt.AlignCenter,
                   p.fontMetrics().elidedText(self.text(), Qt.ElideRight, 72))
        if self.property("running"):
            p.setPen(Qt.NoPen)
            p.setBrush(theme.color("accent"))
            p.drawEllipse(58, 11, 7, 7)
