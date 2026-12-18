"""Window projection. Only the newest frame crosses into the Qt event loop."""
import ctypes
from dataclasses import dataclass, field
from ctypes import wintypes
import threading
import time

from PySide6.QtCore import Qt, QRect, QRectF, QTimer, Signal, QPointF, QSize
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPainterPath, QRegion
from PySide6.QtWidgets import (
    QWidget, QPushButton, QLabel, QComboBox, QSpinBox, QCheckBox, QListWidget, QListWidgetItem, QToolTip, QGridLayout, QSplitter,
    QHBoxLayout, QVBoxLayout, QSizePolicy, QApplication,
)
from app import i18n, winapi
from .controls import icon_button
from .theme import fitted_rect


def label(zh, en):
    return zh if i18n.language == "zh" else en


class Feed(threading.Thread):
    def __init__(self, hwnd, fps, compat):
        super().__init__(daemon=True)
        self.hwnd = hwnd
        self.pid = winapi.window_pid(hwnd)
        self.fps = fps
        self.compat = compat
        self.cancel = threading.Event()
        self.latest = None
        self.error = ""
        self.deadline = 0

    def valid(self):
        return winapi.is_window(self.hwnd) and winapi.window_pid(self.hwnd) == self.pid

    def run(self):
        try:
            if self.compat:
                self.print_loop()
            else:
                self.capture_loop()
        except BaseException as exc:
            self.error = str(exc) or type(exc).__name__

    def print_loop(self):
        from app.capture import PrintWindowCapture
        backend = PrintWindowCapture()
        while self.valid() and not self.cancel.is_set():
            start = time.monotonic()
            if not winapi.is_minimized(self.hwnd):
                _, _, w, h = winapi.get_window_screen_rect(self.hwnd)
                if w and h:
                    data = backend._print_bitmap(self.hwnd, w, h, 2)
                    if data is None:
                        raise RuntimeError("PrintWindow failed")
                    self.latest = QImage(data.data, w, h, data.strides[0], QImage.Format_BGR888).copy()
            self.cancel.wait(max(.001, 1 / self.fps - (time.monotonic() - start)))

    def capture_loop(self):
        from windows_capture import WindowsCapture
        capture = WindowsCapture(window_hwnd=self.hwnd, cursor_capture=False)

        @capture.event
        def on_frame_arrived(frame, control):
            now = time.monotonic()
            if self.cancel.is_set():
                control.stop()
                return
            if now < self.deadline:
                return
            period = 1 / self.fps
            self.deadline = max(now + period * .5, self.deadline + period)
            # The mapped texture is only valid for the duration of this callback.
            pixels = frame.frame_buffer.copy()
            self.latest = QImage(pixels.data, frame.width, frame.height,
                                 pixels.strides[0], QImage.Format_RGB32)

        @capture.event
        def on_closed():
            self.cancel.set()

        handle = capture.start_free_threaded()
        try:
            while not self.cancel.wait(.1) and not handle.is_finished():
                if not self.valid():
                    break
        finally:
            if not handle.is_finished():
                handle.stop()
            capture.frame_handler = capture.closed_handler = None


class Canvas(QWidget):
    selected = Signal(QRectF)

    def __init__(self, floating=False):
        super().__init__()
        self.floating = floating
        self.frame = None
        self.crop = QRectF(0, 0, 1, 1)
        self.area = QRect()
        self.anchor = None
        if floating:
            self.setWindowFlags(Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint |
                                Qt.WindowTransparentForInput | Qt.WindowDoesNotAcceptFocus)
            self.setAttribute(Qt.WA_ShowWithoutActivating)
            self.setAttribute(Qt.WA_OpaquePaintEvent)
        else:
            self.setCursor(Qt.CrossCursor)
            self.setMinimumSize(300, 180)

    def paintEvent(self, event):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#141924"))
        if self.frame is None:
            p.setPen(QColor("#cad3e2"))
            p.drawText(self.rect(), Qt.AlignCenter, label("选择来源窗口后，在这里拖动框选", "Choose a window, then drag to crop"))
            return
        if self.floating:
            p.drawImage(self.rect(), self.frame)
            return
        self.area = QRect(self.frame.rect())
        self.area.setSize(self.frame.size().scaled(self.size(), Qt.KeepAspectRatio))
        self.area.moveCenter(self.rect().center())
        p.drawImage(self.area, self.frame)
        a, r = self.area, self.crop
        box = QRectF(a.x()+r.x()*a.width(), a.y()+r.y()*a.height(),
                     r.width()*a.width(), r.height()*a.height())
        p.save()
        p.setClipRegion(self.visibleRegion().subtracted(self.visibleRegion().intersected(box.toRect())))
        p.fillRect(a, QColor(0, 0, 0, 145))
        p.restore()
        p.setPen(QPen(QColor("#53dfd0"), 2))
        p.drawRect(box.adjusted(1, 1, -1, -1))

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and self.frame and self.area.contains(event.pos()):
            self.anchor = event.pos()

    def mouseMoveEvent(self, event):
        if self.anchor is None:
            return
        a = self.area
        b = QRect(self.anchor, event.pos()).normalized().intersected(a)
        if min(b.width(), b.height()) >= 3:
            self.selected.emit(QRectF((b.x()-a.x())/a.width(), (b.y()-a.y())/a.height(),
                                      b.width()/a.width(), b.height()/a.height()))

    def mouseReleaseEvent(self, event):
        self.mouseMoveEvent(event)
        self.anchor = None



def client_crop(hwnd, compat):
    x, y, w, h = winapi.get_window_screen_rect(hwnd)
    rect = wintypes.RECT()
    if not compat and not winapi.dwmapi.DwmGetWindowAttribute(
            wintypes.HWND(hwnd), 9, ctypes.byref(rect), ctypes.sizeof(rect)):
        x, y = rect.left, rect.top
        w, h = rect.right - x, rect.bottom - y
    cx, cy, cw, ch = winapi.get_client_screen_rect(hwnd)
    if min(w, h, cw, ch) > 0:
        r = QRectF((cx-x)/w, (cy-y)/h, cw/w, ch/h).intersected(QRectF(0, 0, 1, 1))
        if not r.isEmpty():
            return r
    return QRectF(0, 0, 1, 1)


def outline(rect, shape):
    path = QPainterPath()
    if shape == 1:
        radius = min(rect.width(), rect.height()) * .15
        path.addRoundedRect(rect, radius, radius)
    elif shape == 2:
        path.addEllipse(rect)
    else:
        path.addRect(rect)
    return path


@dataclass(eq=False)
class Layer:
    name: str
    base: str
    key: tuple
    rect: QRect
    crop: QRectF = field(default_factory=lambda: QRectF(0, 0, 1, 1))
    shape: int = 0
    fps: int = 30
    quality: int = 0
    visible: bool = True
    paused: bool = False
    auto: bool = True
    frame: QImage | None = None
    overlay: Canvas = field(default_factory=lambda: Canvas(True))
    deadline: float = 0
    dirty: bool = True
    state: str = ""

    def source_rect(self):
        r = self.crop
        w, h = self.frame.width(), self.frame.height()
        return QRectF(r.x()*w, r.y()*h, r.width()*w, r.height()*h)

    def proportional_size(self, bounds, by_height=False):
        src = self.source_rect() if self.frame else QRectF(self.rect)
        scale = bounds.height()/src.height() if by_height else bounds.width()/src.width()
        scale = min(8192/max(src.width(), src.height()),
                    max(scale, 16/min(src.width(), src.height())))
        return (src.size()*scale).toSize().expandedTo(QSize(16, 16))

    def fit(self):
        if self.frame:
            self.rect.setSize(self.proportional_size(self.rect))

    def present(self):
        win = self.overlay
        changed = win.size() != self.rect.size() or getattr(win, "shape", -1) != self.shape
        if win.geometry() != self.rect:
            win.setGeometry(self.rect)
        if changed:
            win.shape = self.shape
            if self.shape:
                path = outline(QRectF(win.rect()), self.shape)
                win.setMask(QRegion(path.toFillPolygon().toPolygon()))
            else:
                win.clearMask()
        size = win.size() * (win.devicePixelRatioF() * (1 - .25*self.quality))
        if win.frame is None or win.frame.size() != size:
            win.frame = QImage(size, QImage.Format_RGB32)
        p = QPainter(win.frame)
        p.setRenderHint(QPainter.SmoothPixmapTransform, self.quality == 0)
        src = self.source_rect()
        # Convert the fitted logical rectangle into the actual render buffer.
        dest = fitted_rect(win.rect(), src)
        sx, sy = size.width()/win.width(), size.height()/win.height()
        if dest.x() > 0 or dest.y() > 0:
            p.fillRect(win.frame.rect(), Qt.black)
        p.drawImage(QRectF(dest.x()*sx, dest.y()*sy, dest.width()*sx, dest.height()*sy), self.frame, src)
        p.end()
        win.update()
        win.show()
        self.dirty = False


class Stage(QWidget):
    """Map the virtual desktop to a single editable canvas."""
    grips = [(0, 0), (.5, 0), (1, 0), (1, .5), (1, 1), (.5, 1), (0, 1), (0, .5)]
    cursors = [Qt.SizeFDiagCursor, Qt.SizeVerCursor, Qt.SizeBDiagCursor, Qt.SizeHorCursor]*2

    def __init__(self, page):
        super().__init__()
        self.page = page
        self.setMouseTracking(True)
        self.setToolTipDuration(30000)
        self.setMinimumSize(350, 180)
        self.drag = None
        self.hover = None

    def mapping(self):
        desktop = QApplication.primaryScreen().virtualGeometry()
        scale = min((self.width()-28)/desktop.width(), (self.height()-28)/desktop.height())
        origin = QPointF(self.width()/2, self.height()/2) - QRectF(desktop).center()*scale
        return origin, scale

    def project(self, rect):
        origin, scale = self.mapping()
        return QRectF(origin + QPointF(rect.topLeft())*scale, QRectF(rect).size()*scale)

    def handles(self, box):
        for x, y in self.grips:
            yield QRectF(box.x()+box.width()*x-4, box.y()+box.height()*y-4, 8, 8)

    def paintEvent(self, event):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#111622"))
        p.setRenderHint(QPainter.Antialiasing)
        for i, screen in enumerate(QApplication.screens()):
            box = self.project(screen.geometry())
            p.fillRect(box, QColor("#242e40"))
            p.setPen(QColor("#344156"))
            for n in range(1, 8):
                x = box.x()+box.width()*n/8
                y = box.y()+box.height()*n/8
                p.drawLine(QPointF(x, box.top()), QPointF(x, box.bottom()))
                p.drawLine(QPointF(box.left(), y), QPointF(box.right(), y))
            p.setPen(QColor("#8398b6"))
            p.drawRect(box)
            p.drawText(box.adjusted(8, 6, -8, -6), Qt.AlignRight | Qt.AlignTop,
                       f"{i+1}   ·   {screen.geometry().width()} × {screen.geometry().height()}")
        if not self.page.layers:
            p.drawText(self.rect(), Qt.AlignCenter, label("添加捕获后，拖动画面或控制点", "Add a capture to arrange it here"))
        for layer in self.page.layers:
            if not layer.visible:
                continue
            box = self.project(layer.rect)
            path = outline(box, layer.shape)
            p.save()
            p.setClipPath(path)
            if layer.frame:
                src = layer.source_rect()
                p.fillPath(path, Qt.black)
                p.drawImage(fitted_rect(box, src), layer.frame, src)
            else:
                p.fillPath(path, QColor("#424f69"))
                p.drawText(box, Qt.AlignCenter, layer.name)
            p.restore()
        layer = self.page.current
        if layer and layer.visible:
            box = self.project(layer.rect)
            p.setPen(QPen(QColor("#52e6d3"), 1.5))
            p.drawRect(box)
            p.setBrush(QColor("#ffffff"))
            for h in self.handles(box):
                p.drawRect(h)

    def hit(self, pos):
        current = self.page.current
        if current and current.visible:
            for i, h in enumerate(self.handles(self.project(current.rect))):
                if h.adjusted(-2, -2, 2, 2).contains(pos):
                    return current, i
        for layer in reversed(self.page.layers):
            if layer.visible and outline(self.project(layer.rect), layer.shape).contains(pos):
                return layer, -1
        return None, -1

    def mousePressEvent(self, event):
        layer, grip = self.hit(event.position())
        if layer and event.button() == Qt.LeftButton:
            self.page.choose(layer)
            self.drag = layer, grip, event.position(), QRect(layer.rect)
            QToolTip.hideText()

    def mouseMoveEvent(self, event):
        if not self.drag:
            layer, grip = self.hit(event.position())
            self.setCursor(self.cursors[grip] if grip >= 0 else Qt.SizeAllCursor if layer else Qt.ArrowCursor)
            if layer != self.hover or (layer and not QToolTip.isVisible()):
                self.hover = layer
                if layer:
                    QToolTip.showText(event.globalPosition().toPoint(), layer.name, self)
                else:
                    QToolTip.hideText()
            return
        layer, grip, start, old = self.drag
        delta = ((event.position()-start)/self.mapping()[1]).toPoint()
        r = QRect(old)
        if grip == -1:
            r.translate(delta)
            if self.page.snap.isVisible() and self.page.snap.isChecked():
                r.moveTo(round(r.x()/10)*10, round(r.y()/10)*10)
        else:
            x, y = self.grips[grip]
            if x == 0:
                r.setLeft(min(old.right()-15, old.left()+delta.x()))
            elif x == 1:
                r.setRight(max(old.left()+15, old.right()+delta.x()))
            if y == 0:
                r.setTop(min(old.bottom()-15, old.top()+delta.y()))
            elif y == 1:
                r.setBottom(max(old.top()+15, old.bottom()+delta.y()))
            vertical = x == .5 or (y != .5 and
                        abs(delta.y())*old.width() > abs(delta.x())*old.height())
            r.setSize(layer.proportional_size(r, vertical))
            # Keep the opposite grip fixed, including on side-handle drags.
            r.moveTo(old.x()+round((1-x)*(old.width()-r.width())),
                     old.y()+round((1-y)*(old.height()-r.height())))
        self.page.place(layer, r)

    def mouseReleaseEvent(self, event):
        if self.drag:
            self.mouseMoveEvent(event)
        self.drag = None

    def leaveEvent(self, event):
        self.hover = None
        QToolTip.hideText()


def button(text, action):
    b = QPushButton(text)
    b.clicked.connect(lambda checked=False: action())
    b.setCursor(Qt.PointingHandCursor)
    return b


class LayerName(QLabel):
    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.setText(self.fontMetrics().elidedText(self.toolTip(), Qt.ElideMiddle, self.width()))


class Projection(QWidget):
    def __init__(self):
        super().__init__()
        self.layers = []
        self.feeds = {}
        self.current = None
        self.live = False
        self.closed = False
        self.last_preview = 0
        self.last_health = 0
        self.rows = {}
        self.serials = {}
        self.restack = False
        root = QVBoxLayout(self)
        top = QHBoxLayout()
        root.addLayout(top)
        self.source = QComboBox()
        self.source.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        top.addWidget(self.source, 1)
        top.addWidget(icon_button(button(label("刷新窗口", "Refresh"), self.refresh), "refresh"))
        self.method = QComboBox()
        self.method.addItems(["Windows Graphics Capture", "PrintWindow"])
        top.addWidget(self.method)
        self.add_capture = button(label("＋ 添加捕获", "+ Add capture"), self.add)
        top.addWidget(self.add_capture)
        self.toggle = button(label("开始投射", "Start projection"), self.switch)
        self.toggle.setProperty("role", "primary")
        top.addWidget(self.toggle)
        split = QSplitter(Qt.Horizontal)
        split.setChildrenCollapsible(False)
        root.addWidget(split, 1)
        left, right = QWidget(), QWidget()
        self.layout_view, self.crop_view = left, right
        split.addWidget(left)
        split.addWidget(right)
        a, b = QVBoxLayout(left), QVBoxLayout(right)
        for layout in (a, b):
            layout.setContentsMargins(0, 0, 0, 0)
        a.addWidget(QLabel(label("桌面布局   ·   拖动定位，拖拽控制点等比缩放", "Desktop   ·   Drag to move or resize proportionally.")))
        self.stage = Stage(self)
        a.addWidget(self.stage, 3)
        bar = QHBoxLayout()
        a.addLayout(bar)
        self.count = QLabel()
        self.count.setProperty("role", "cardTitle")
        bar.addWidget(self.count, 1)
        bar.addWidget(icon_button(button(label("上移", "Raise"), lambda: self.order(1)), "up"))
        bar.addWidget(icon_button(button(label("下移", "Lower"), lambda: self.order(-1)), "down"))
        bar.addWidget(icon_button(button(label("删除", "Remove"), self.remove), "delete"))
        self.listing = QListWidget()
        self.listing.setStyleSheet("QListWidget::item {padding: 0px 2px;}")
        self.listing.setMinimumHeight(104)
        self.listing.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.listing.currentRowChanged.connect(self.row_selected)
        a.addWidget(self.listing, 1)
        self.title = QLabel()
        self.title.setProperty("role", "cardTitle")
        self.title.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        b.addWidget(self.title)
        self.preview = Canvas()
        self.preview.selected.connect(self.select)
        b.addWidget(self.preview, 3)
        self.panel = QWidget()
        b.addWidget(self.panel)
        details = QVBoxLayout(self.panel)
        details.setContentsMargins(0, 0, 0, 0)
        crop = QHBoxLayout()
        details.addLayout(crop)
        crop.addWidget(button(label("仅客户区", "Client area"), self.client))
        crop.addWidget(button(label("整个窗口", "Full window"), lambda: self.select(QRectF(0, 0, 1, 1))))
        crop.addWidget(icon_button(button(label("适配比例", "Fit ratio"), self.fit), "fit"))
        crop.addWidget(icon_button(button(label("居中", "Center"), self.center), "center"))
        grid = QGridLayout()
        details.addLayout(grid)
        self.preset = QComboBox()
        self.rates = [(15, 2), (30, 0), (60, 0)]
        self.preset.addItems([label("节能", "Economy")+" · 15 FPS / 50%",
                              label("均衡", "Balanced")+" · 30 FPS / 100%",
                              label("流畅", "Smooth")+" · 60 FPS / 100%",
                              label("自定义", "Custom")])
        self.preset.setCurrentIndex(1)
        self.preset.model().item(3).setEnabled(False)
        self.preset.activated.connect(self.apply_preset)
        top.insertWidget(top.indexOf(self.add_capture), self.preset)
        self.preset.setToolTip(label("选中图层的画质预设", "Quality preset for the selected layer"))
        self.snap = QCheckBox(label("移动吸附 · 10 px", "Snap · 10 px"))
        self.snap.setToolTip(label("拖动画面时，左上角对齐到 10 像素网格", "Snap the top left corner while dragging"))
        grid.addWidget(self.snap, 4, 0, 1, 2)
        self.native = button(label("原始尺寸", "Native size"), self.native_size)
        grid.addWidget(self.native, 4, 2, 1, 2)
        self.fields = []
        for i, name in enumerate(["X", "Y", label("宽", "W"), label("高", "H"), "FPS"]):
            field_box = QSpinBox()
            field_box.setRange(*[(-65535, 65535), (16, 8192), (1, 120)][i//2])
            field_box.setKeyboardTracking(False)
            field_box.valueChanged.connect(self.adjust)
            self.fields.append(field_box)
            caption = QLabel(name)
            grid.addWidget(caption, i//2, i%2*2)
            grid.addWidget(field_box, i//2, i%2*2+1)
        self.quality = QComboBox()
        self.quality.addItems(["100%", "75%", "50%", "25%"])
        self.shape = QComboBox()
        self.shape.addItems([label("矩形", "Rectangle"), label("圆角", "Rounded"), label("椭圆", "Ellipse")])
        for i, (text, control) in enumerate([(label("清晰度", "Quality"), self.quality), (label("形状", "Shape"), self.shape)]):
            caption = QLabel(text)
            grid.addWidget(caption, 2+i, 2-2*i)
            grid.addWidget(control, 2+i, 3-2*i)
            control.currentIndexChanged.connect(self.adjust)
        grid.addWidget(QLabel(label("置顶  ·  鼠标穿透", "Topmost · Click-through")), 3, 2, 1, 2)
        split.setSizes([610, 470])
        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.PreciseTimer)
        self.timer.timeout.connect(self.tick)
        self.refresh()
        self.choose(None)

    def apply_preset(self, index):
        x = self.current
        if x and 0 <= index < len(self.rates):
            x.fps, x.quality = self.rates[index]
            x.deadline = 0
            x.dirty = True
            self.sync_feeds()
        self.reflect()

    def native_size(self):
        x = self.current
        if x and x.frame:
            screen = QApplication.screenAt(x.rect.center()) or QApplication.primaryScreen()
            size = x.source_rect().size() / screen.devicePixelRatio()
            r = QRect(x.rect)
            r.setSize(x.proportional_size(QRectF(0, 0, size.width(), size.height())))
            self.place(x, r)

    def refresh(self):
        old = self.source.currentData()
        self.source.clear()
        self.source.addItem(label("选择窗口，然后添加捕获", "Select a source window"), None)
        for w in winapi.list_windows():
            self.source.addItem(f"{w.title}   ·   {w.hwnd:X}", (w.hwnd, winapi.window_pid(w.hwnd), w.title))
        self.source.setCurrentIndex(max(0, self.source.findData(old)))
        for key, feed in list(self.feeds.items()):
            if not feed.is_alive() or feed.latest is None:
                self.feeds.pop(key).cancel.set()
        self.sync_feeds()

    def add(self):
        data = self.source.currentData()
        if not data:
            self.source.showPopup()
            return
        hwnd, pid, title = data
        name = title
        n = 2
        while any(x.name == name for x in self.layers):
            name = f"{title} ({n})"
            n += 1
        offset = 32 + len(self.layers)%8*36
        layer = Layer(name, name, (hwnd, pid, self.method.currentIndex()), QRect(offset, offset, 480, 270))
        self.layers.append(layer)
        self.rebuild(layer)

    def duplicate(self, src):
        base = src.base
        n = self.serials.get(base, 0)
        while True:
            n += 1
            name = base + label("副本", " copy ") + str(n)
            if not any(x.name == name for x in self.layers):
                break
        self.serials[base] = n
        layer = Layer(name, base, src.key, src.rect.translated(40, 40), QRectF(src.crop),
                      src.shape, src.fps, src.quality, paused=src.paused, auto=src.auto, frame=src.frame)
        self.layers.append(layer)
        self.rebuild(layer)

    def remove(self):
        layer = self.current
        if layer:
            index = self.layers.index(layer)
            self.layers.remove(layer)
            layer.overlay.hide()
            layer.overlay.deleteLater()
            self.rebuild(self.layers[min(index, len(self.layers)-1)] if self.layers else None)
            if not self.layers:
                self.stop()

    def order(self, step):
        if self.current:
            i = self.layers.index(self.current)
            j = i + step
            if 0 <= j < len(self.layers):
                self.layers[i], self.layers[j] = self.layers[j], self.layers[i]
                self.rebuild(self.current)

    def rebuild(self, selected):
        self.restack = True
        self.stage.drag = self.stage.hover = None
        self.listing.blockSignals(True)
        self.listing.clear()
        self.rows.clear()
        for layer in reversed(self.layers):
            item = QListWidgetItem(self.listing)
            item.setSizeHint(QSize(0, 44))
            row = QWidget()
            line = QHBoxLayout(row)
            line.setContentsMargins(6, 2, 6, 2)
            line.setSpacing(4)
            title = LayerName()
            title.setAttribute(Qt.WA_TransparentForMouseEvents)
            title.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            line.addWidget(title, 1)
            visible = button("", lambda x=layer: self.visibility(x))
            pause = button("", lambda x=layer: self.pause(x))
            copy = button(label("复制", "Copy"), lambda x=layer: self.duplicate(x))
            for action in (visible, pause, copy):
                action.setCursor(Qt.PointingHandCursor)
                line.addWidget(action)
            icon_button(copy, "copy")
            self.listing.setItemWidget(item, row)
            self.rows[layer] = title, visible, pause
            self.update_row(layer)
        self.listing.blockSignals(False)
        self.choose(selected)
        self.sync_feeds()

    def update_row(self, layer):
        title, visible, pause = self.rows[layer]
        text = layer.name
        if layer.state:
            text = layer.state + " · " + text
        title.setTextFormat(Qt.PlainText)
        title.setText(title.fontMetrics().elidedText(text, Qt.ElideMiddle, title.width()))
        title.setToolTip(text)
        icon_button(visible, "eye" if layer.visible else "hidden",
                    label("隐藏画面", "Hide") if layer.visible else label("显示画面", "Show"))
        icon_button(pause, "play" if layer.paused else "pause",
                    label("继续捕获", "Resume") if layer.paused else label("暂停捕获", "Pause"))

    def visibility(self, layer):
        layer.visible = not layer.visible
        layer.dirty = self.restack = True
        if not layer.visible:
            layer.overlay.hide()
        self.update_row(layer)
        self.choose(layer)
        self.sync_feeds()

    def pause(self, layer):
        layer.paused = not layer.paused
        layer.state = ""
        layer.deadline = 0
        self.update_row(layer)
        self.choose(layer)
        self.sync_feeds()

    def row_selected(self, row):
        if 0 <= row < len(self.layers):
            self.choose(self.layers[-1-row])

    def choose(self, layer):
        self.current = layer
        self.panel.setEnabled(bool(layer))
        self.preset.setEnabled(bool(layer))
        self.toggle.setEnabled(bool(self.layers))
        self.count.setText(label("捕获列表", "Captures") + f"   {len(self.layers)}")
        self.listing.blockSignals(True)
        self.listing.setCurrentRow(len(self.layers)-1-self.layers.index(layer) if layer else -1)
        self.listing.blockSignals(False)
        self.preview.frame = layer.frame if layer else None
        self.preview.crop = layer.crop if layer else QRectF()
        self.preview.anchor = None
        self.preview.update()
        self.title.setTextFormat(Qt.PlainText)
        self.title.setText(label("来源裁剪   ·   拖动框选", "Source   ·   Drag to crop") + ("    /    "+layer.name if layer else ""))
        self.title.setToolTip(layer.name if layer else "")
        self.reflect()
        self.stage.update()

    def reflect(self):
        x = self.current
        if not x:
            return
        rate = (x.fps, x.quality)
        self.preset.setCurrentIndex(self.rates.index(rate) if rate in self.rates else len(self.rates))
        self.preset.setItemText(3, label("自定义", "Custom") + f" · {x.fps} FPS / {100-25*x.quality}%")
        for control, value in zip(self.fields + [self.shape, self.quality],
                                  [*x.rect.getRect(), x.fps, x.shape, x.quality]):
            control.blockSignals(True)
            if isinstance(control, QSpinBox):
                control.setValue(value)
            else:
                control.setCurrentIndex(value)
            control.blockSignals(False)

    def adjust(self):
        x = self.current
        if x:
            x.fps = self.fields[-1].value()
            x.shape, x.quality = self.shape.currentIndex(), self.quality.currentIndex()
            rect = QRect(*(v.value() for v in self.fields[:4]))
            if rect.size() != x.rect.size():
                rect.setSize(x.proportional_size(rect, rect.height() != x.rect.height()))
            self.place(x, rect)
            self.sync_feeds()

    def place(self, layer, rect):
        layer.rect = rect
        layer.dirty = True
        self.reflect()
        self.stage.update()
        if self.live and layer.overlay.isVisible():
            layer.present()

    def select(self, crop):
        x = self.current
        if x:
            x.auto = False
            x.crop = self.preview.crop = crop
            x.fit()
            self.preview.update()
            self.place(x, x.rect)

    def client(self):
        x = self.current
        if x:
            self.select(client_crop(x.key[0], x.key[2]))
            x.auto = True
            self.fit()

    def fit(self):
        if self.current:
            self.current.fit()
            self.place(self.current, self.current.rect)

    def center(self):
        if self.current:
            r = self.current.rect
            r.moveCenter(QApplication.primaryScreen().availableGeometry().center())
            self.place(self.current, r)

    def sync_feeds(self):
        # One capture per source and backend. Paused layers retain their last QImage.
        wanted = {}
        if not self.closed and (self.live or self.isVisible()):
            for x in self.layers:
                if x.visible and not x.paused:
                    rate = x.fps if self.live else min(10, x.fps)
                    wanted[x.key] = max(rate, wanted.get(x.key, 0))
        for key in list(self.feeds):
            if key not in wanted:
                self.feeds.pop(key).cancel.set()
        for key, rate in wanted.items():
            hwnd, pid, method = key
            if key not in self.feeds:
                if winapi.window_pid(hwnd) != pid:
                    continue
                feed = Feed(hwnd, rate, method)
                feed.started = time.monotonic()
                self.feeds[key] = feed
                feed.start()
            feed = self.feeds[key]
            if feed.fps != rate:
                feed.fps = rate
                feed.deadline = 0
        if self.layers and (self.live or self.isVisible()) and not self.closed:
            self.timer.start(round(1000/max([10, *wanted.values()])))
        else:
            self.timer.stop()

    def tick(self):
        now = time.monotonic()
        check = now-self.last_health >= .25
        if check:
            self.last_health = now
        for x in self.layers:
            if not x.visible:
                continue
            if not x.paused:
                feed = self.feeds.get(x.key)
                if check or not feed:
                    state = ""
                    if not feed or not feed.is_alive() or not feed.valid():
                        state = label("来源失效", "Unavailable")
                    elif winapi.is_minimized(x.key[0]):
                        state = label("已最小化", "Minimized")
                    elif feed.latest is None and now-feed.started > 2:
                        state = label("等待画面", "Waiting")
                    if x.state != state:
                        x.state = state
                        self.update_row(x)
                if x.state or not feed:
                    x.overlay.hide()
                    continue
                f = feed.latest
                if f is not None and f is not x.frame and (now >= x.deadline or x.fps >= feed.fps):
                    resized = x.frame is None or x.frame.size() != f.size()
                    x.frame = f
                    if resized:
                        if x.auto:
                            x.crop = client_crop(x.key[0], x.key[2])
                        x.fit()
                        if x is self.current:
                            self.reflect()
                    x.deadline = max(now+.5/x.fps, x.deadline+1/x.fps)
                    x.dirty = True
            if self.live and x.frame and (x.dirty or not x.overlay.isVisible()):
                if not x.overlay.isVisible():
                    self.restack = True
                x.present()
        if self.restack:
            for x in self.layers:
                if x.overlay.isVisible():
                    x.overlay.raise_()
            self.restack = False
        if self.isVisible() and now-self.last_preview >= .095:
            self.last_preview = now
            self.stage.update()
            if self.current:
                self.preview.frame = self.current.frame
                self.preview.crop = self.current.crop
                self.preview.update()

    def showEvent(self, event):
        self.sync_feeds()

    def hideEvent(self, event):
        if not self.live:
            for feed in self.feeds.values():
                feed.cancel.set()
            self.feeds.clear()
            self.timer.stop()

    def is_running(self):
        return self.live

    def switch(self):
        if self.live:
            self.stop()
        elif self.layers:
            self.live = True
            self.toggle.setText(label("停止投射", "Stop projection"))
            self.sync_feeds()
            self.tick()

    def stop(self):
        self.live = False
        self.toggle.setText(label("开始投射", "Start projection"))
        for x in self.layers:
            x.overlay.hide()
            x.overlay.frame = None
        self.sync_feeds()

    def shutdown(self):
        self.closed = True
        self.stop()
