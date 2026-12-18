"""Run on Windows with python -m tools.test_projection. Uses only test windows."""
import ctypes
import sys
import time

from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget, QToolTip

from app import winapi
from app.ui.projection import Projection


def pump(seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        QApplication.processEvents()
        time.sleep(.005)


def drag(widget, start, end):
    QTest.mousePress(widget, Qt.LeftButton, Qt.NoModifier, start)
    QTest.mouseMove(widget, end)
    QTest.mouseRelease(widget, Qt.LeftButton, Qt.NoModifier, end)
    pump(.15)


def check(compat):
    page = Projection()
    page.resize(1080, 620)
    page.method.setCurrentIndex(compat)
    page.show()
    windows = []
    try:
        for i, color in enumerate(("red", "blue")):
            w = QWidget()
            windows.append(w)
            w.setStyleSheet("background:" + color)
            w.resize(500, 300)
            w.show()
            hwnd = int(w.winId())
            name = f"Test{i}"
            page.source.addItem(name, (hwnd, winapi.window_pid(hwnd), name))
            page.source.setCurrentIndex(page.source.count()-1)
            page.add()
        pump(1)
        a, b = page.layers
        assert a.frame and b.frame
        page.duplicate(a)
        c = page.current
        page.duplicate(c)
        d = page.current
        assert c.name == "Test0副本1" and d.name == "Test0副本2"
        assert len(page.feeds) == 2
        page.switch()
        pump(.4)
        for x in page.layers:
            assert x.overlay.isVisible()
            hwnd = int(x.overlay.winId())
            style = ctypes.windll.user32.GetWindowLongW(hwnd, -16)
            extended = ctypes.windll.user32.GetWindowLongW(hwnd, -20)
            assert not style & 0x00CB0000
            assert extended & 0x08080028 == 0x08080028
        page.rows[c][2].click()
        page.rows[a][1].click()
        assert c.paused and not a.visible and not a.overlay.isVisible()
        saved = c.frame
        windows[0].setStyleSheet("background:green")
        pump(.5)
        assert c.frame is saved and d.frame is not saved
        page.rows[c][2].click()
        page.rows[a][1].click()
        page.choose(d)
        page.shape.setCurrentIndex(2)
        pump(.3)
        assert not d.overlay.mask().isEmpty()
        stage = page.stage
        before = QRect(d.rect)
        pt = stage.project(d.rect).center().toPoint()
        page.raise_()
        page.activateWindow()
        pump(.1)
        from PySide6.QtGui import QMouseEvent
        from PySide6.QtCore import QEvent
        move = QMouseEvent(QEvent.MouseMove, pt, stage.mapToGlobal(pt),
                           Qt.NoButton, Qt.NoButton, Qt.NoModifier)
        QApplication.sendEvent(stage, move)
        assert QToolTip.text() == d.name, (QToolTip.text(),stage.hover and stage.hover.name)
        drag(stage, pt, pt + QPoint(110, 35))
        assert d.rect != before and d.overlay.geometry() == d.rect
        pt = stage.project(d.rect).bottomRight().toPoint()
        drag(stage, pt, pt + QPoint(30, 15))
        assert d.rect.width() > before.width()
        area = page.preview.area
        drag(page.preview, area.topLeft()+QPoint(20, 20), area.center())
        assert d.crop.width() < .6 and a.crop.width() > .8
        page.order(-1)
        assert page.layers[-2] is d
        page.remove()
        assert d not in page.layers and len(page.feeds) == 2
        page.hide()
        pump(.2)
        assert c.overlay.isVisible()
        page.stop()
        assert not page.feeds
    finally:
        page.shutdown()
        page.close()
        for window in windows:
            window.close()
        pump(.4)


if __name__ == "__main__":
    app = QApplication(sys.argv)
    for backend in (0, 1):
        check(backend)
        print("OK", backend)


