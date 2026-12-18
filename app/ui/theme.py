from __future__ import annotations

from pathlib import Path
from string import Template

from PySide6.QtCore import QPoint, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QLinearGradient,
    QPainter,
    QPalette,
    QPen,
    QPixmap,
    QPixmapCache,
    QPolygon,
)
from PySide6.QtWidgets import QWidget

from .. import preferences
from ..config import DATA_DIR

ACCENT = "#d9a441"
GREEN = "#4cc38a"
RED = "#e26055"
BLUE = "#5aa9e6"
PURPLE = "#8f7ae8"
TEXT = "#d7dce6"
MUTED = "#8b94a7"

_ASSET_DIR = DATA_DIR / "theme"


def _ensure_chevron_icon() -> str:
    _ASSET_DIR.mkdir(parents=True, exist_ok=True)
    path = _ASSET_DIR / "chevron.png"
    if not path.exists():
        pixmap = QPixmap(10, 6)
        pixmap.fill(Qt.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QPen(QColor("#8b94a7"), 1.5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        painter.drawPolyline(QPolygon([QPoint(1, 1), QPoint(5, 5), QPoint(9, 1)]))
        painter.end()
        try:
            pixmap.save(str(path), "PNG")
        except Exception:
            pass
    return path.as_posix()


def _ensure_check_icon() -> str:
    _ASSET_DIR.mkdir(parents=True, exist_ok=True)
    path = _ASSET_DIR / f"check-{current}.png"
    if not path.exists():
        pixmap = QPixmap(16, 16)
        pixmap.fill(Qt.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.Antialiasing)
        pen = QPen(color("accent"), 1.9, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
        painter.setPen(pen)
        painter.drawPolyline(QPolygon([QPoint(4, 8), QPoint(7, 11), QPoint(12, 5)]))
        painter.end()
        try:
            pixmap.save(str(path), "PNG")
        except Exception:
            pass
    return path.as_posix()


# background, surface, field, ink, muted, hairline, accent, on accent, tint, danger
THEMES = {
    "day": ("白昼", "eff2f0 ffffff f9fbfa 1f3333 526965 cdd8d4 23675e ffffff dbece7 ab343e", ""),
    "night": ("黑夜", "151b24 1e2632 171f29 e7ebef aab6c3 364354 e3bc7d 211a0f 353739 ff8980", ""),
    "kraft": ("牛皮纸", "dfc49b f3e3c5 fbf0d9 493120 75563c c7aa80 864523 fff6e1 e9cfa7 9f3224", ""),
    "luna": ("月夜书房", "19192c 26263f 1d1d33 eceafa bbbad9 424369 c3bbff 201c37 393759 ff92aa", "7ad1"),
    "iris": ("紫藤琴音", "efebf8 fefcff f8f6ff 312843 655779 d7cee7 694a90 ffffff e9dff6 ac3656", "36af"),
    "rose": ("冬日茶会", "f5e7dd fffaf3 fff6eb 4c2a2b 815955 e4c8b7 983d43 fffaf5 f5dace b62832", "3a27"),
    "stars": ("星河", "111e35 1b2b48 13223c e7efff adbfdd 344d74 9dcaff 10233f 263f64 ff9793", "4b75"),
}
current = "day"
colors = {}
art = None


def color(name):
    return QColor(colors[name])


def fitted_rect(bounds, source):
    """Center the complete source using a single scale in logical coordinates."""
    target = QRectF(bounds)
    if target.isEmpty() or source.isEmpty():
        return QRectF()
    center = target.center()
    target.setSize(source.size() * min(target.width()/source.width(), target.height()/source.height()))
    target.moveCenter(center)
    return target


def paint_art(painter, rect):
    if not art or art.isNull():
        return
    src = QRectF(art.rect())
    target = fitted_rect(rect, src)
    if not target.isEmpty():
        painter.save()
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        # Pre-filter large reductions once at the actual monitor resolution.
        pixels = (target.size() * painter.device().devicePixelRatioF()).toSize()
        source = art
        if 0 < pixels.width() < art.width() / 2 and pixels.height() > 0:
            key = f"encore-art-{art.cacheKey()}-{pixels.width()}-{pixels.height()}"
            source = QPixmapCache.find(key)
            if source is None:
                source = art.scaled(pixels, Qt.KeepAspectRatio, Qt.SmoothTransformation)
                QPixmapCache.insert(key, source)
        painter.drawPixmap(target, source, QRectF(source.rect()))
        painter.restore()


class Masthead(QWidget):
    def __init__(self):
        super().__init__()
        self.setFixedSize(224, 64)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        if art:
            # Fill the banner using one scale. Only the out-of-bounds edges clip.
            bounds = QRectF(self.rect())
            ratio = max(bounds.width()/art.width(), bounds.height()/art.height())
            w, h = art.width()*ratio, art.height()*ratio
            anchor = {"rose": 0.315, "iris": 0.245}.get(current, 0.30)
            paint_art(p, QRectF((bounds.width()-w)/2, (bounds.height()-h)*anchor, w, h))
            base = color("surface")
            clear = QColor(base)
            clear.setAlpha(0)
            fade = QLinearGradient(0, 0, bounds.width(), 0)
            fade.setColorAt(0, base)
            fade.setColorAt(0.35, base)
            fade.setColorAt(0.70, clear)
            fade.setColorAt(0.77, clear)
            fade.setColorAt(1, base)
            p.fillRect(bounds, fade)
        p.setPen(color("ink"))
        p.setFont(QFont("Microsoft YaHei UI", 15, QFont.Bold))
        p.drawText(17, 39, "安可click")
        p.setPen(color("accent"))

        if not art:
            p.drawLine(139, 32, 164, 32)
            p.drawLine(178, 32, 201, 32)
            p.translate(171, 32)
            p.rotate(45)
            p.drawRect(-4, -4, 8, 8)
            p.fillRect(-2, -2, 4, 4, color("accent"))
        p.end()


def apply_theme(app, key=None):
    global current, art
    key = key or preferences.load().get("theme")
    current = key if isinstance(key, str) and key in THEMES else "day"
    _, values, asset = THEMES[current]
    colors.update(
        zip(
            "bg surface field ink muted line accent contrast tint danger".split(),
            ["#" + value for value in values.split()],
        )
    )
    art = None
    if asset:
        folder = Path(__file__).resolve().parents[2] / "主题图片素材"
        filename = next(folder.glob(asset + "*.png"), None)
        if filename:
            art = QPixmap(str(filename))
    palette = QPalette()
    for role, name in [
        (QPalette.Window, "bg"),
        (QPalette.WindowText, "ink"),
        (QPalette.Base, "field"),
        (QPalette.AlternateBase, "tint"),
        (QPalette.Text, "ink"),
        (QPalette.Button, "surface"),
        (QPalette.ButtonText, "ink"),
        (QPalette.Highlight, "accent"),
        (QPalette.HighlightedText, "contrast"),
        (QPalette.ToolTipBase, "surface"),
        (QPalette.ToolTipText, "ink"),
        (QPalette.PlaceholderText, "muted"),
    ]:
        palette.setColor(role, color(name))
    app.setPalette(palette)
    css = STYLE.substitute(colors, chevron=_ensure_chevron_icon(), check=_ensure_check_icon())
    if art:
        from .ornaments import ink

        css += Template("""
QFrame#AccentStrip {background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 $first,stop:0.5 $second,stop:1 $first);}
QFrame#Header,QFrame#Footer {background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 $surface,stop:0.54 $tint,stop:1 $surface);}
QFrame#Card,QFrame#EditorPanel,QFrame#SidePanel {border-radius:11px;background:qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 $tint,stop:0.36 $surface,stop:1 $surface);}
QPushButton[role="mode"]:checked {border-bottom-color:$first;background:qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 $surface,stop:1 $tint);}
QPushButton[role="primary"] {border-radius:9px;border-bottom:2px solid $first;}
QTabBar::tab:selected {background:$tint;border-top-left-radius:8px;border-top-right-radius:8px;}
""").substitute(colors, first=ink().name(), second=ink(1).name())
    app.setStyleSheet(css)
    for widget in app.topLevelWidgets():
        widget.update()


STYLE = Template("""
QWidget {font-family:"Microsoft YaHei UI","Segoe UI";font-size:13px;color:$ink;selection-background-color:$accent;selection-color:$contrast;}
QMainWindow,QWidget#Root,QDialog,QMessageBox {background:$bg;}
QFrame#ModeBar,QFrame#Footer,QFrame#SidePanel,QFrame#EditorPanel,QFrame#Card,QFrame#Header {
    background:$surface; border:1px solid $line; border-radius:8px;
}
QFrame#Rail {background:$surface;border-right:1px solid $line;}
QLabel#PageTitle {color:$ink;font-weight:600;font-size:18px;padding:0 14px;}
QPushButton[role="icon"] {border:1px solid transparent;background:transparent;border-radius:7px;padding:0;}
QPushButton[role="icon"]:hover,QPushButton[role="icon"]:focus {border-color:$line;background:$tint;}
QPushButton[role="icon"]:pressed {border-color:$accent;}
QPushButton[role="icon"]::menu-indicator {image:none;width:0;}
QToolTip {color:$ink;border-radius:4px;}
QFrame#ModeBar {border:0;border-bottom:1px solid $line;border-radius:0;}
QFrame#Footer {border:0;border-top:1px solid $line;border-radius:0;}
QFrame#AccentStrip {background:$accent;}
QFrame#Header {background:$surface;border:0;border-radius:0;border-bottom:1px solid $line;}
QLabel[role="hint"],QLabel#EmptyHint {color:$muted;font-size:12px;}
QLabel[role="muted"] {color:$muted;}
QLabel[role="cardTitle"],QLabel#EmptyTitle {font-size:15px;font-weight:600;}
QLabel[role="accent"],QLabel[role="green"] {color:$accent;font-weight:600;}
QLabel[role="blocked"],QLabel[role="red"] {color:$danger;font-weight:600;}
QLabel[role="pill"] {color:$accent;background:$tint;border-radius:4px;padding:3px 7px;font-size:12px;}
QPushButton,QToolButton {
    border-radius:7px; background:$surface;border:1px solid $line; padding:6px 10px;
}
QPushButton:hover,QToolButton:hover,QPushButton:focus {background:$tint;border-color:$accent;color:$accent;}
QPushButton:pressed {background:$line;}
QPushButton[role="ghost"] {background:transparent;color:$muted;border-color:transparent;padding:6px 7px;}
QPushButton[role="ghost"]:hover {color:$accent;background:$tint;}
QPushButton[role="primary"] {background:$accent;color:$contrast;border-color:$accent;font-weight:600;padding:7px 15px;}
QPushButton[role="primary"]:hover {border:2px solid $ink;padding:6px 14px;}
QPushButton[role="danger"] {background:#b7303c;color:white;border-color:#b7303c;}
QPushButton[role="mode"] {border:0;border-radius:0;border-bottom:3px solid transparent;color:$muted;background:transparent;padding:2px 13px 0;font-size:14px;}
QPushButton[role="mode"]:hover {background:$field;color:$accent;}
QPushButton[role="mode"]:checked {color:$accent;font-weight:600;border-bottom-color:$accent;background:$tint;}
QPushButton[role="keycap"] {font-family:"Segoe UI";font-size:12px;padding:1px 4px;border-bottom:3px solid $line;}
QPushButton[role="keycap"]:checked {background:#bf2838;border-color:#801828;color:white;font-weight:600;}
QPushButton:disabled,QPushButton[role="primary"]:disabled,QPushButton[role="ghost"]:disabled {
    background:$bg;color:$muted;border-color:$line;
}
QLineEdit,QComboBox,QSpinBox,QDoubleSpinBox,QTextEdit,QPlainTextEdit {
    border:1px solid $line;border-radius:5px;padding:5px 7px;background:$field;
}
QLineEdit:focus,QComboBox:focus,QSpinBox:focus,QDoubleSpinBox:focus,QPlainTextEdit:focus {border-color:$accent;}
QComboBox {padding-right:20px;}
QComboBox::drop-down {border:0;width:22px;}
QComboBox::down-arrow {image:url("$chevron");width:10px;height:6px;}
QMenu,QComboBox QAbstractItemView,QToolTip {background:$surface;border:1px solid $line;padding:4px;}
QMenu::item,QComboBox QAbstractItemView::item {padding:6px;}
QMenu::item:selected {background:$tint;color:$accent;}
QCheckBox {spacing:6px;}
QCheckBox::indicator,QListWidget::indicator {width:15px;height:15px;border:1px solid $muted;background:$field;border-radius:4px;}
QCheckBox::indicator:checked,QListWidget::indicator:checked {background:$tint;border-color:$accent;image:url("$check");}
QCheckBox::indicator:hover,QListWidget::indicator:hover {border-color:$accent;}
QSlider::groove:horizontal {background:$line;height:4px;border-radius:2px;}
QSlider::sub-page:horizontal {background:$accent;}
QSlider::handle:horizontal {width:14px;background:$accent;border-radius:7px;margin:-5px 0;}
QListWidget {background:transparent;border:none;}
QListWidget::item {padding:7px 6px;border-radius:4px;border-left:3px solid transparent;}
QListWidget::item:hover {background:$field;}
QListWidget::item:selected {background:$tint;color:$ink;border-left-color:$accent;}
QTabWidget::pane,QScrollArea,QScrollArea > QWidget > QWidget {background:transparent;border:0;}
QTabBar::tab {background:transparent;color:$muted;border-bottom:2px solid $line;padding:8px 12px;}
QTabBar::tab:selected {color:$accent;font-weight:600;border-bottom-color:$accent;}
QScrollBar:vertical {width:11px;background:transparent;}
QScrollBar:horizontal {height:11px;background:transparent;}
QScrollBar::handle {background:$line;min-height:25px;min-width:25px;border-radius:5px;}
QScrollBar::handle:hover {background:$muted;}
QScrollBar::add-line,QScrollBar::sub-line {width:0;height:0;}
QScrollBar::add-page,QScrollBar::sub-page {background:transparent;}
QSplitter::handle {background:transparent;width:7px;height:7px;}
QSplitter::handle:hover {background:$line;}
QPlainTextEdit#Log {background:$field;color:$muted;font-size:12px;padding:8px;}
QPlainTextEdit#Code {font-family:"Consolas","Microsoft YaHei UI";font-size:15px; padding:16px; background:$surface;}
QGraphicsView {border:1px solid $line;border-radius:6px;background:$field;}
""")
