"""End-to-end test with a real temporary window: capture, match, background click.

Run with the regular Windows Qt platform (not offscreen) so a real HWND exists.
"""

from __future__ import annotations

import sys
import tempfile
import time
from pathlib import Path

import numpy as np
from PySide6.QtCore import QRect, Qt, QTimer
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QApplication, QWidget

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import app.engine as engine_module  # noqa: E402
from app import vision, winapi  # noqa: E402
from app.capture import CaptureManager, CaptureError  # noqa: E402
from app.engine import Engine  # noqa: E402
from app.models import Rect, Rule  # noqa: E402


class TestWindow(QWidget):
    def __init__(self) -> None:
        super().__init__(None)
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.resize(420, 300)
        self.move(240, 180)
        self.clicks: list[tuple[float, float]] = []
        self.show()
        self.raise_()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#101820"))
        painter.fillRect(QRect(150, 90, 90, 60), QColor("#28c878"))
        painter.end()

    def mousePressEvent(self, event) -> None:
        pos = event.position()
        self.clicks.append((pos.x(), pos.y()))


def pump(app: QApplication, seconds: float) -> None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.01)


def main() -> int:
    app = QApplication([])
    app.setQuitOnLastWindowClosed(False)
    window = TestWindow()
    pump(app, 0.3)
    hwnd = int(window.winId())
    client_w, client_h = winapi.get_client_size(hwnd)
    dpr = window.devicePixelRatioF()
    print("hwnd:", hwnd, "client:", (client_w, client_h), "dpr:", dpr)

    try:
        frame = CaptureManager("screen").capture(hwnd)
    except CaptureError as exc:
        print("screen capture failed, abort e2e:", exc)
        window.close()
        return 2
    print("capture:", frame.shape)
    assert frame.shape[:2] == (client_h, client_w), frame.shape

    b, g, r = frame[:, :, 0], frame[:, :, 1], frame[:, :, 2]
    mask = (g > 120) & (g > b + 30) & (g > r + 30)
    if not mask.any():
        vision.imwrite_unicode(Path(tempfile.gettempdir()) / "foxhole_e2e_capture.png", frame)
        print("saved capture for inspection:", Path(tempfile.gettempdir()) / "foxhole_e2e_capture.png")
    ys, xs = np.where(mask)
    assert len(xs) > 0, "test window was not captured (green area missing)"
    x0, x1 = int(xs.min()), int(xs.max())
    y0, y1 = int(ys.min()), int(ys.max())
    print("green bbox:", (x0, y0, x1, y1))
    assert x1 - x0 > 60 and y1 - y0 > 40, "captured green area too small"

    try:
        pw_frame = CaptureManager("printwindow").capture(hwnd)
        print("printwindow:", pw_frame.shape, "mean:", float(pw_frame.mean()))
    except CaptureError as exc:
        print("printwindow not available for this window:", exc)

    temp_dir = Path(tempfile.mkdtemp(prefix="foxhole_e2e_"))
    template = frame[y0 + 2 : y1 - 1, x0 + 2 : x1 - 1].copy()
    vision.imwrite_unicode(temp_dir / "green.png", template)
    engine_module.TEMPLATE_DIR = temp_dir

    events: list[tuple] = []

    rule = Rule(
        name="e2e-template",
        type="template_click",
        template="green.png",
        threshold=0.9,
        grayscale=False,
        click_interval=80,
        recog_interval=80,
        max_clicks=0,
    )
    engine = Engine()
    engine.sig_detection.connect(lambda rid, matches: events.append(("det", len(matches))))
    engine.sig_click.connect(lambda rid, x, y: events.append(("click", x, y)))
    engine.sig_log.connect(lambda message: print("[engine]", message))
    engine.start(hwnd, [rule], "screen", "background")

    QTimer.singleShot(1200, lambda: (engine.stop(), app.quit()))
    app.exec()
    engine.stop()
    pump(app, 0.1)
    print("template clicks received:", len(window.clicks), window.clicks[:4])
    print("engine events:", events[:8])
    assert len(window.clicks) >= 3, "background PostMessage clicks did not reach the window"
    assert any(event[0] == "det" and event[1] > 0 for event in events), "template not detected"

    # Tool windows get hidden by Qt when the event loop exits; re-show before the next run
    window.show()
    window.raise_()
    pump(app, 0.25)
    hwnd = int(window.winId())
    print("refreshed hwnd:", hwnd, "visible:", window.isVisible())

    before = len(window.clicks)
    region = Rect(int(60 * dpr), int(60 * dpr), int(120 * dpr), int(90 * dpr))
    region_rule = Rule(
        name="e2e-area",
        type="area_click",
        region=region,
        click_interval=60,
    )
    engine.start(hwnd, [region_rule], "screen", "background")
    QTimer.singleShot(800, lambda: (engine.stop(), app.quit()))
    app.exec()
    engine.stop()
    pump(app, 0.1)
    area_clicks = window.clicks[before:]
    print("area clicks:", len(area_clicks), area_clicks[:4])
    assert len(area_clicks) >= 3, "area clicks did not reach the window"
    assert all(
        region.x - 2 <= x * dpr < region.x + region.w + 2
        and region.y - 2 <= y * dpr < region.y + region.h + 2
        for x, y in area_clicks
    ), "click escaped region"

    window.close()
    print("E2E_OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
