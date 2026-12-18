"""Shared execution context for flows, scripts and macros."""

from __future__ import annotations

import random
import re
import threading
import time
from typing import Callable, Optional

import numpy as np
import cv2
from .graph import safe_image

from app.i18n import tr

from .. import vision, winapi
from ..capture import CaptureError, CaptureManager
from ..config import TEMPLATE_DIR
from .sink import RuntimeTarget, PreviewSink

_VAR_RE = re.compile(r"\{([A-Za-z_\u4e00-\u9fff][\w\u4e00-\u9fff]*)\}")


class Runtime:
    def __init__(
        self,
        target: RuntimeTarget,
        log: Optional[Callable[[str], None]] = None,
        stop_event: Optional[threading.Event] = None,
        coord_scale: float = 1.0,
    ) -> None:
        self.target = target
        self.hwnd = int(target.hwnd)
        self.sink = target.sink
        self.preview = isinstance(self.sink, PreviewSink)
        self.backend = target.backend or "printwindow"
        self.log_cb = log or (lambda _msg: None)
        self.stop_event = stop_event or threading.Event()
        self.coord_scale = coord_scale if coord_scale > 0 else 1.0
        self.sink.stop_event = self.stop_event
        self.branch_stop = None
        self.input_lock = threading.RLock()
        width, height = self.client_size()
        self.variables: dict[str, str] = {
            "window_index": str(target.index),
            "scale": str(self.coord_scale),
            "window_count": str(target.count),
            "width": str(width),
            "height": str(height),
            "hwnd": str(target.hwnd),
        }
        self.last_match: Optional[tuple[int, int]] = None
        self.last_matches: list[dict] = []
        self._capture: Optional[CaptureManager] = None
        self._templates: dict[str, tuple[float, np.ndarray]] = {}
        self.pointer_position = (width // 2, height // 2)
        self.control = None
        self._log_times: dict[str, float] = {}

    # ---------------------------------------------------------------- helpers
    def stopped(self) -> bool:
        return (
            self.stop_event.is_set()
            or bool(self.branch_stop and self.branch_stop.is_set())
            or (hasattr(self.sink, "valid") and not self.sink.valid())
        )

    def sleep(self, ms: int, jitter_ms: int = 0) -> bool:
        if self.preview and ms > 0:
            self.sink._trace(f"wait {int(ms)}" + (f" + 0…{jitter_ms}" if jitter_ms else "") + " ms")
            ms, jitter_ms = 0, 0
        delay = max(0.0, ms / 1000.0)
        if jitter_ms > 0:
            delay += random.uniform(0, jitter_ms / 1000.0)
        if self.control is not None:
            return self.control.sleep(self, delay)
        until = time.monotonic() + delay
        while not self.stopped():
            remaining = until - time.monotonic()
            if remaining <= 0:
                return True
            self.stop_event.wait(min(0.25, remaining))
        return False

    def log(self, message: str) -> None:
        try:
            self.log_cb(str(message))
        except Exception:
            pass

    def log_limited(self, key: str, message: str, interval: float = 3.0) -> None:
        now = time.monotonic()
        if now - self._log_times.get(key, 0.0) >= interval:
            self._log_times[key] = now
            self.log(message)

    def interpolate(self, text: str) -> str:
        def _sub(match: re.Match) -> str:
            return str(self.variables.get(match.group(1), match.group(0)))

        return _VAR_RE.sub(_sub, text or "")

    def client_size(self) -> tuple[int, int]:
        return (1280, 720) if self.preview and not self.hwnd else winapi.input_size(self.hwnd)

    def _capture_manager(self) -> CaptureManager:
        if self._capture is None:
            self._capture = CaptureManager(self.backend)
        return self._capture

    def _template(self, name: str) -> Optional[np.ndarray]:
        if not safe_image(name):
            return None
        path = TEMPLATE_DIR / name
        if path.is_symlink():
            return None
        try:
            mtime = path.stat().st_mtime
        except OSError:
            return None
        cached = self._templates.get(name)
        if cached is not None and cached[0] == mtime:
            return cached[1]
        try:
            image = vision.imread_unicode(path)
        except Exception:
            return None
        self._templates[name] = (mtime, image)
        return image

    # ---------------------------------------------------------------- actions
    def find(
        self,
        template: str,
        threshold: float = 0.85,
        grayscale: bool = True,
        region: Optional[dict] = None,
    ) -> bool:
        self.set_match(None)
        if self.preview:
            return False
        if winapi.is_minimized(self.hwnd):
            self.log_limited("minimized", tr("窗口已最小化，屏幕截图不可用"))
            return False
        choices = []
        for name in dict.fromkeys(template.split("|")):
            image = self._template(name)
            if image is not None:
                choices.append((name, image))
            else:
                self.log_limited("tpl" + name, tr("找不到模板图片：{0}", name or tr("未设置")), 6.0)
        if not choices:
            return False
        if self.stopped():
            return False
        cw, ch = self.client_size()
        if cw <= 0 or ch <= 0:
            self.last_match = None
            return False
        rx, ry, rw, rh = 0, 0, 0, 0
        if region:
            try:
                rx = int(region.get("x", 0))
                ry = int(region.get("y", 0))
                rw = int(region.get("w", 0))
                rh = int(region.get("h", 0))
            except Exception:
                rx = ry = rw = rh = 0
        if rw <= 0 or rh <= 0:
            rx, ry, rw, rh = 0, 0, cw, ch
        x0 = min(max(0, rx), cw)
        y0 = min(max(0, ry), ch)
        x1 = min(max(x0, rx + rw), cw)
        y1 = min(max(y0, ry + rh), ch)
        if x1 <= x0 or y1 <= y0:
            self.last_match = None
            return False
        try:
            frame = self._capture_manager().capture(self.hwnd, (x0, y0, x1 - x0, y1 - y0))
        except CaptureError as exc:
            self.last_match = None
            self.log_limited("capture", tr("截图失败：{0}", exc), 4.0)
            return False
        except Exception as exc:
            self.last_match = None
            self.log_limited("capture", tr("截图异常：{0}", exc), 4.0)
            return False
        matches = []
        best_name = ""
        for name, image in choices:
            if self.stopped():
                return False
            candidate = vision.match_template(frame, image, max(0.1, min(0.999, threshold)), grayscale)
            if candidate and (not matches or candidate[0].score > matches[0].score):
                matches = candidate
                best_name = name
        for match in matches:
            match.x += x0
            match.y += y0
        self.last_matches = [match.as_dict() for match in matches]
        if not matches:
            self.last_match = None
            return False
        best = matches[0]
        self.set_match((int(best.cx), int(best.cy)), self.last_matches)
        self.variables.update(template=best_name, score=str(best.score))
        return True

    def clock(self):
        return self.control.now(self.target.index) if self.control else time.monotonic()

    def wait_find(self, name, timeout_ms=5000, interval_ms=200, threshold=0.85, grayscale=True, region=None):
        if self.preview:
            self.set_match(None)
            return False
        until = self.clock() + max(0, timeout_ms) / 1000
        while not self.stopped():
            if self.find(self.interpolate(name), threshold, grayscale, region):
                return True
            left = until - self.clock()
            if left <= 0 or not self.sleep(min(max(30, interval_ms), max(1, int(left * 1000)))):
                break
        self.last_match = None
        self.last_matches = []
        return False

    def _scaled(self, x: int, y: int) -> tuple[int, int]:
        if abs(self.coord_scale - 1.0) > 1e-6:
            x = int(round(x * self.coord_scale))
            y = int(round(y * self.coord_scale))
        return int(x), int(y)

    def click(self, x: int, y: int, button: str = "left", jitter: int = 0, *, absolute=False) -> bool:
        if self.stopped():
            return False
        cw, ch = self.client_size()
        if cw <= 0 or ch <= 0:
            self.log_limited("click", tr("目标窗口尺寸无效"), 5.0)
            return False
        if not absolute:
            x, y = self._scaled(x, y)
        if jitter:
            x += random.randint(-jitter, jitter)
            y += random.randint(-jitter, jitter)
        x = min(max(0, x), cw - 1)
        y = min(max(0, y), ch - 1)
        self.pointer_position = (x, y)
        with self.input_lock:
            ok = not self.stopped() and self.sink.click(x, y, button, 0)
        if not ok:
            self.log_limited("click", tr("输入发送失败，目标窗口可能已失效"), 5.0)
        return ok

    def click_match(
        self, offset_x: int = 0, offset_y: int = 0, button: str = "left", jitter: int = 0
    ) -> bool:
        if self.last_match is None:
            self.log_limited("match", tr("还没有识别到目标，无法点击匹配位置"), 4.0)
            return False
        dx, dy = self._scaled(offset_x, offset_y)
        return self.click(self.last_match[0] + dx, self.last_match[1] + dy, button, jitter, absolute=True)

    def area_click(
        self,
        region: Optional[dict] = None,
        button: str = "left",
        jitter: int = 0,
    ) -> bool:
        cw, ch = self.client_size()
        x0, y0, x1, y1 = 0, 0, cw, ch
        if region:
            rx = int(region.get("x", 0))
            ry = int(region.get("y", 0))
            rw = int(region.get("w", 0))
            rh = int(region.get("h", 0))
            if rw > 0 and rh > 0:
                left, top = self._scaled(rx, ry)
                right, bottom = self._scaled(rx + rw, ry + rh)
                x0, y0 = max(0, left), max(0, top)
                x1, y1 = min(cw, max(left + 1, right)), min(ch, max(top + 1, bottom))
        if x1 <= x0 or y1 <= y0:
            return False
        x = random.randint(x0, max(x0, x1 - 1))
        y = random.randint(y0, max(y0, y1 - 1))
        return self.click(x, y, button, jitter, absolute=True)

    def key(self, combo: str, mode: str = "tap", hold_ms: int = 500) -> bool:
        if self.stopped():
            return False
        with self.input_lock:
            if self.stopped():
                return False
            if mode == "hold":
                return self.sink.key_hold(combo, hold_ms)
            return self.sink.key_tap(combo, 30)

    def text(self, value: str) -> bool:
        if self.stopped():
            return False
        with self.input_lock:
            return not self.stopped() and self.sink.text(self.interpolate(value))

    # ------------------------------------------------------------- evaluation
    def get_number(self, value, default: float = 0.0) -> float:
        try:
            return float(str(value).strip())
        except (TypeError, ValueError):
            return default

    def var_number(self, name: str, default: float = 0.0) -> float:
        return self.get_number(self.variables.get(name, ""), default)

    def set_match(self, point, matches=None):
        self.last_match = point
        self.variables.update(template="", score="0")
        self.last_matches = matches if matches is not None else []
        self.variables.update(
            {
                "found": "1" if point else "0",
                "match_x": str(point[0]) if point else "-1",
                "match_y": str(point[1]) if point else "-1",
                "match_count": str(len(self.last_matches) or int(point is not None)),
            }
        )

    def pointer(self, kind, x, y, x2=0, y2=0, button="left", amount=0, relative=False):
        if self.stopped():
            return False
        w, h = self.client_size()
        if min(w, h) <= 0:
            return False

        def point(px, py, delta=False):
            px, py = self._scaled(px, py)
            if delta:
                px, py = px + self.pointer_position[0], py + self.pointer_position[1]
            return (min(w - 1, max(0, px)), min(h - 1, max(0, py)))

        start = point(x, y, relative)
        end = point(x2, y2) if kind == "drag" else None
        with self.input_lock:
            ok = not self.stopped() and self.sink.pointer(kind, start, end, button, amount)
        if ok:
            self.pointer_position = end or start
        elif not self.stopped():
            self.log_limited("pointer", tr("输入发送失败，目标窗口可能已失效"))
        return ok

    def frame(self, region=None):
        if self.preview or self.stopped():
            return None
        if winapi.is_minimized(self.hwnd):
            self.log_limited("minimized", tr("窗口已最小化，屏幕截图不可用"))
            return None
        w, h = self.client_size()
        x, y, x1, y1 = 0, 0, w, h
        if region:
            x = max(0, region["x"])
            y = max(0, region["y"])
            x1 = min(w, region["x"] + region["w"])
            y1 = min(h, region["y"] + region["h"])
        if x1 <= x or y1 <= y:
            return None
        try:
            image = self._capture_manager().capture(self.hwnd, (x, y, x1 - x, y1 - y))
            return image[:, :, :3], x, y
        except Exception as exc:
            self.log_limited("capture", tr("截图失败：{0}", exc))
            return None

    def pixel(self, x, y):
        x, y = self._scaled(x, y)
        result = self.frame(dict(x=x, y=y, w=1, h=1))
        if result is None:
            return ""
        return "#%02X%02X%02X" % tuple(result[0][0, 0, ::-1])

    def color(self, color, tolerance, region, timeout, interval):
        self.set_match(None)
        if self.preview:
            return False
        rgb = np.array(list(bytes.fromhex(color.lstrip("#")))[::-1], dtype=np.int16)
        if len(rgb) != 3:
            raise ValueError(tr("颜色格式应为 #RRGGBB"))
        lo = np.clip(rgb - tolerance, 0, 255).astype(np.uint8)
        hi = np.clip(rgb + tolerance, 0, 255).astype(np.uint8)
        until = self.clock() + timeout / 1000
        while not self.stopped():
            data = self.frame(region)
            if data is not None:
                image, x, y = data
                mask = cv2.inRange(image, lo, hi)
                idx = int(mask.argmax())
                row, col = divmod(idx, mask.shape[1])
                if mask[row, col]:
                    self.set_match((x + col, y + row))
                    return True
            left = (until - self.clock()) * 1000
            if left <= 0 or not self.sleep(min(left, max(30, interval))):
                break
        return False

    def recognize(self, region, requested, name, language):
        from .ocr import recognize

        self.set_match(None)
        self.variables[name] = ""
        data = self.frame(region)
        if data is None:
            return False
        image, x, y = data
        text, match = recognize(image, language, requested)
        self.variables[name] = text
        if match:
            self.set_match((match[0] + x, match[1] + y))
        return bool(match)

    def region_change(self, region, mode, threshold, timeout, interval, still, name):
        self.set_match(None)
        self.variables[name] = "0"
        first = self.frame(region)
        if first is None:
            return False
        previous = first[0]
        start = unchanged = self.clock()
        until = start + max(interval if mode == "check" else timeout, 0) / 1000
        while not self.stopped():
            left = until - self.clock()
            if left <= 0 or not self.sleep(min(left * 1000, max(30, interval))):
                break
            data = self.frame(region)
            if data is None:
                return False
            image, x, y = data
            if previous.shape != image.shape:
                return False
            change = float(np.mean(cv2.absdiff(previous, image))) / 255.0
            self.variables[name] = f"{change:.6f}"
            now = self.clock()
            if change >= threshold:
                unchanged = now
            if (mode != "still" and change >= threshold) or (
                mode == "still" and change < threshold and (now - unchanged) * 1000 >= still
            ):
                self.set_match((x + image.shape[1] // 2, y + image.shape[0] // 2))
                return True
            if mode == "check":
                break
            if mode == "still":
                previous = image
        return False

    def detect(self, options, region):
        from .detection import Detector, model_path

        self.set_match(None)
        self.variables.update(class_id="-1", score="0")
        if self.preview:
            return False
        path = model_path(options["model"])
        if not path:
            raise ValueError(tr("请先选择本地 ONNX 模型"))
        data = self.frame(region)
        if data is None:
            return False
        frame, x, y = data
        if not getattr(self, "detector", None) or self.detector.id != (path.name, path.stat().st_mtime_ns):
            self.detector = Detector(path)
        result = self.detector.run(frame, options)
        if not result:
            return False
        cx, cy, cls, score = result
        self.set_match((x + cx, y + cy))
        self.variables.update(class_id=str(cls), score=f"{score:.6f}")
        return True
