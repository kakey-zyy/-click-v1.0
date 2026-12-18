"""Screen capture backends.

* PrintWindowCapture: renders the window through WM_PRINT, works while the
  window is covered by other windows. Some hardware-accelerated games return
  an empty/black frame; in that case use the screen backend.
* ScreenCapture: grabs the on-screen area of the window. Reliable for games,
  but the window must be visible (not covered).
"""

from __future__ import annotations

import ctypes
import threading
from ctypes import wintypes as wt
from typing import Optional

import numpy as np

from app.i18n import tr

from . import winapi

PW_CLIENTONLY = 0x00000001
PW_RENDERFULLCONTENT = 0x00000002


class CaptureError(Exception):
    pass


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wt.DWORD),
        ("biWidth", wt.LONG),
        ("biHeight", wt.LONG),
        ("biPlanes", wt.WORD),
        ("biBitCount", wt.WORD),
        ("biCompression", wt.DWORD),
        ("biSizeImage", wt.DWORD),
        ("biXPelsPerMeter", wt.LONG),
        ("biYPelsPerMeter", wt.LONG),
        ("biClrUsed", wt.DWORD),
        ("biClrImportant", wt.DWORD),
    ]


class _BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", _BITMAPINFOHEADER), ("bmiColors", wt.DWORD * 3)]


gdi32 = winapi.gdi32
user32 = winapi.user32

gdi32.CreateCompatibleDC.argtypes = [wt.HDC]
gdi32.CreateCompatibleDC.restype = wt.HDC
gdi32.CreateCompatibleBitmap.argtypes = [wt.HDC, ctypes.c_int, ctypes.c_int]
gdi32.CreateCompatibleBitmap.restype = wt.HBITMAP
gdi32.SelectObject.argtypes = [wt.HDC, ctypes.c_void_p]
gdi32.SelectObject.restype = ctypes.c_void_p
gdi32.DeleteObject.argtypes = [ctypes.c_void_p]
gdi32.DeleteObject.restype = wt.BOOL
gdi32.DeleteDC.argtypes = [wt.HDC]
gdi32.DeleteDC.restype = wt.BOOL
gdi32.GetDIBits.argtypes = [
    wt.HDC,
    wt.HBITMAP,
    wt.UINT,
    wt.UINT,
    ctypes.c_void_p,
    ctypes.POINTER(_BITMAPINFO),
    wt.UINT,
]
gdi32.GetDIBits.restype = ctypes.c_int

BI_RGB = 0
DIB_RGB_COLORS = 0


def crop_region(frame: np.ndarray, region: tuple[int, int, int, int]) -> np.ndarray:
    x, y, w, h = (int(v) for v in region)
    fh, fw = frame.shape[:2]
    x0 = min(max(0, x), fw)
    y0 = min(max(0, y), fh)
    x1 = min(max(x0, x + w), fw)
    y1 = min(max(y0, y + h), fh)
    if x1 <= x0 or y1 <= y0:
        raise CaptureError(tr("截图区域超出窗口范围"))
    return np.ascontiguousarray(frame[y0:y1, x0:x1])


class BaseCapture:
    label = ""

    def capture(self, hwnd: int, region: Optional[tuple[int, int, int, int]] = None) -> np.ndarray:
        raise NotImplementedError


class PrintWindowCapture(BaseCapture):
    label = "PrintWindow"

    def __init__(self) -> None:
        self._working_mode: Optional[tuple[str, int]] = None

    def capture(self, hwnd: int, region: Optional[tuple[int, int, int, int]] = None) -> np.ndarray:
        hwnd = int(hwnd)
        cw, ch = winapi.get_client_size(hwnd)
        if cw <= 0 or ch <= 0:
            raise CaptureError(tr("窗口尺寸无效，可能已最小化"))

        modes: list[tuple[str, int]] = []
        if self._working_mode:
            modes.append(self._working_mode)
        for candidate in (
            ("client", PW_CLIENTONLY | PW_RENDERFULLCONTENT),
            ("window", PW_RENDERFULLCONTENT),
            ("window", 0),
        ):
            if candidate not in modes:
                modes.append(candidate)

        frame: Optional[np.ndarray] = None
        for mode, flags in modes:
            try:
                if mode == "client":
                    image = self._print_bitmap(hwnd, cw, ch, flags)
                    if image is None or not image.any():
                        continue
                    frame = image
                else:
                    wx, wy, ww, wh = winapi.get_window_screen_rect(hwnd)
                    if ww <= 0 or wh <= 0:
                        continue
                    full = self._print_bitmap(hwnd, ww, wh, flags)
                    if full is None or not full.any():
                        continue
                    csx, csy = winapi.client_to_screen(hwnd, 0, 0)
                    ox, oy = csx - wx, csy - wy
                    x0, y0 = max(0, ox), max(0, oy)
                    x1, y1 = min(ww, ox + cw), min(wh, oy + ch)
                    if x1 <= x0 or y1 <= y0:
                        continue
                    frame = np.ascontiguousarray(full[y0:y1, x0:x1])
                if frame is not None and frame.size:
                    self._working_mode = (mode, flags)
                    break
                frame = None
            except Exception:
                frame = None
                continue

        if frame is None:
            raise CaptureError(tr("后台截图失败（画面为黑或窗口不支持），请改用屏幕截图"))

        if region is not None:
            frame = crop_region(frame, region)
        return frame

    @staticmethod
    def _print_bitmap(hwnd: int, width: int, height: int, flags: int) -> Optional[np.ndarray]:
        src_dc = user32.GetDC(wt.HWND(hwnd))
        if not src_dc:
            return None
        mem_dc = None
        bitmap = None
        old_obj = None
        try:
            mem_dc = gdi32.CreateCompatibleDC(src_dc)
            bitmap = gdi32.CreateCompatibleBitmap(src_dc, int(width), int(height))
            if not mem_dc or not bitmap:
                return None
            old_obj = gdi32.SelectObject(mem_dc, bitmap)
            ok = user32.PrintWindow(wt.HWND(hwnd), mem_dc, flags)
            if not ok:
                return None

            bmi = _BITMAPINFO()
            bmi.bmiHeader.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
            bmi.bmiHeader.biWidth = int(width)
            bmi.bmiHeader.biHeight = -int(height)  # top-down
            bmi.bmiHeader.biPlanes = 1
            bmi.bmiHeader.biBitCount = 32
            bmi.bmiHeader.biCompression = BI_RGB
            bmi.bmiHeader.biSizeImage = int(width) * int(height) * 4

            buffer = ctypes.create_string_buffer(int(width) * int(height) * 4)
            copied = gdi32.GetDIBits(
                mem_dc, bitmap, 0, int(height), buffer, ctypes.byref(bmi), DIB_RGB_COLORS
            )
            if copied == 0:
                return None
            array = np.frombuffer(buffer, dtype=np.uint8).reshape(int(height), int(width), 4)
            return array[:, :, :3].copy()
        finally:
            try:
                if old_obj:
                    gdi32.SelectObject(mem_dc, old_obj)
                if bitmap:
                    gdi32.DeleteObject(bitmap)
                if mem_dc:
                    gdi32.DeleteDC(mem_dc)
            finally:
                if src_dc:
                    user32.ReleaseDC(wt.HWND(hwnd), src_dc)


class ScreenCapture(BaseCapture):
    label = "Screen"

    def __init__(self) -> None:
        self._local = threading.local()

    def _sct(self):
        import mss

        instance = getattr(self._local, "sct", None)
        if instance is None:
            instance = mss.mss()
            self._local.sct = instance
        return instance

    def capture(self, hwnd: int, region: Optional[tuple[int, int, int, int]] = None) -> np.ndarray:
        hwnd = int(hwnd)
        if winapi.is_minimized(hwnd):
            raise CaptureError(tr("窗口已最小化，屏幕截图不可用"))
        cx, cy, cw, ch = winapi.get_client_screen_rect(hwnd)
        if cw <= 0 or ch <= 0:
            raise CaptureError(tr("窗口尺寸无效，可能已最小化"))
        x, y, w, h = 0, 0, cw, ch
        if region is not None:
            rx, ry, rw, rh = (int(v) for v in region)
            x0 = min(max(0, rx), cw)
            y0 = min(max(0, ry), ch)
            x1 = min(max(x0, rx + rw), cw)
            y1 = min(max(y0, ry + rh), ch)
            if x1 <= x0 or y1 <= y0:
                raise CaptureError(tr("截图区域超出窗口范围"))
            x, y, w, h = x0, y0, x1 - x0, y1 - y0
        try:
            shot = self._sct().grab({"left": cx + x, "top": cy + y, "width": w, "height": h})
        except Exception as exc:
            raise CaptureError(tr("屏幕截图失败: {0}", exc)) from exc
        array = np.asarray(shot, dtype=np.uint8)
        return array[:, :, :3].copy()


_BACKENDS = {
    "printwindow": PrintWindowCapture,
    "screen": ScreenCapture,
}


class CaptureManager:
    def __init__(self, backend: str = "printwindow") -> None:
        self.name = ""
        self._impl: BaseCapture = PrintWindowCapture()
        self.set_backend(backend)

    def set_backend(self, backend: str) -> None:
        backend = backend if backend in _BACKENDS else "printwindow"
        if backend != self.name:
            self.name = backend
            self._impl = _BACKENDS[backend]()

    def capture(self, hwnd: int, region: Optional[tuple[int, int, int, int]] = None) -> np.ndarray:
        return self._impl.capture(hwnd, region)
