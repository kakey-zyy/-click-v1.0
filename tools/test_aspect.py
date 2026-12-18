"""Run with python -m tools.test_aspect on Windows."""
from PySide6.QtCore import QRect, QRectF
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from app.ui import theme
from app.ui.projection import Projection, Layer


def run():
    app = QApplication([])
    for key in theme.THEMES:
        theme.apply_theme(app, key)
        if theme.art:
            src = QRectF(theme.art.rect())
            for rect in (QRectF(112, 3, 106, 58), QRectF(20, 20, 314, 270)):
                f = theme.fitted_rect(rect, src)
                assert rect.adjusted(-.001, -.001, .001, .001).contains(f)
                assert abs(f.width()/src.width()-f.height()/src.height()) < 1e-8
                assert f.center() == rect.center()
    page = Projection()
    layer = Layer("Aspect", "Aspect", (0, 0, 0), QRect(10, 10, 480, 270), paused=True)
    layer.frame = QImage(1920, 1080, QImage.Format_RGB32)
    page.layers.append(layer)
    page.rebuild(layer)
    page.fields[2].setValue(800)
    assert layer.rect.height() == 450
    page.fields[3].setValue(540)
    assert layer.rect.width() == 960
    page.select(QRectF(0, 0, .5, 1))
    assert layer.rect.height() == 1080
    page.fields[2].setValue(480)
    assert layer.rect.height() == 540
    page.select(QRectF(0, 0, 1, 1))
    assert layer.rect.height() == 270
    page.shutdown()
    print("OK aspect ratios")


if __name__ == "__main__":
    run()
