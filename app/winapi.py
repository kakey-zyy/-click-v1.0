"""Thin ctypes wrappers around the Win32 APIs used by the app.

Coordinates handled here are *physical* client-area pixels.
The process must be made per-monitor DPI aware before Qt starts.
"""

from __future__ import annotations

import ctypes
import time
from ctypes import wintypes as wt
from dataclasses import dataclass

user32 = ctypes.WinDLL("user32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
dwmapi = ctypes.WinDLL("dwmapi", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
kernel32.GetCurrentProcessId.restype = wt.DWORD

WM_MOUSEMOVE = 0x0200
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
WM_RBUTTONDOWN = 0x0204
WM_RBUTTONUP = 0x0205
MK_LBUTTON = 0x0001
MK_RBUTTON = 0x0002

DWMWA_CLOAKED = 14

user32.EnumWindows.argtypes = [ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM), wt.LPARAM]
user32.EnumWindows.restype = wt.BOOL
user32.IsWindow.argtypes = [wt.HWND]
user32.IsWindow.restype = wt.BOOL
user32.IsWindowVisible.argtypes = [wt.HWND]
user32.IsWindowVisible.restype = wt.BOOL
user32.IsIconic.argtypes = [wt.HWND]
user32.IsIconic.restype = wt.BOOL
user32.GetWindowTextLengthW.argtypes = [wt.HWND]
user32.GetWindowTextLengthW.restype = ctypes.c_int
user32.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
user32.GetWindowTextW.restype = ctypes.c_int
user32.GetClassNameW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
user32.GetClassNameW.restype = ctypes.c_int
user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
user32.GetWindowThreadProcessId.restype = wt.DWORD
user32.GetClientRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
user32.GetClientRect.restype = wt.BOOL
user32.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
user32.GetWindowRect.restype = wt.BOOL
user32.ClientToScreen.argtypes = [wt.HWND, ctypes.POINTER(wt.POINT)]
user32.ClientToScreen.restype = wt.BOOL
user32.GetDC.argtypes = [wt.HWND]
user32.GetDC.restype = wt.HDC
user32.ReleaseDC.argtypes = [wt.HWND, wt.HDC]
user32.ReleaseDC.restype = ctypes.c_int
user32.PrintWindow.argtypes = [wt.HWND, wt.HDC, wt.UINT]
user32.PrintWindow.restype = wt.BOOL
user32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
user32.PostMessageW.restype = wt.BOOL
user32.GetCursorPos.argtypes = [ctypes.POINTER(wt.POINT)]
user32.GetCursorPos.restype = wt.BOOL
user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
user32.SetCursorPos.restype = wt.BOOL
user32.mouse_event.argtypes = [wt.DWORD, wt.LONG, wt.LONG, wt.DWORD, ctypes.c_size_t]
user32.mouse_event.restype = None
user32.GetForegroundWindow.restype = wt.HWND
user32.SetForegroundWindow.argtypes = [wt.HWND]
user32.SetForegroundWindow.restype = wt.BOOL
user32.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
user32.ShowWindow.restype = wt.BOOL
user32.IsZoomed.argtypes = [wt.HWND]
user32.IsZoomed.restype = wt.BOOL
user32.AttachThreadInput.argtypes = [wt.DWORD, wt.DWORD, wt.BOOL]
user32.AttachThreadInput.restype = wt.BOOL

dwmapi.DwmGetWindowAttribute.restype = ctypes.c_long

if ctypes.sizeof(ctypes.c_void_p) == 8:
    _get_window_long = user32.GetWindowLongPtrW
else:  # pragma: no cover - 32-bit Python
    _get_window_long = user32.GetWindowLongW
_get_window_long.argtypes = [wt.HWND, ctypes.c_int]
_get_window_long.restype = ctypes.c_ssize_t
_GWL_EXSTYLE = -20
_WS_EX_TOOLWINDOW = 0x00000080


@dataclass
class WindowInfo:
    hwnd: int
    title: str
    class_name: str

    def label(self) -> str:
        return self.title


def set_dpi_awareness() -> None:
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # per-monitor v2
    except Exception:
        try:
            user32.SetProcessDPIAware()
        except Exception:
            pass


def _is_cloaked(hwnd: int) -> bool:
    value = ctypes.c_int(0)
    try:
        result = dwmapi.DwmGetWindowAttribute(
            wt.HWND(hwnd), DWMWA_CLOAKED, ctypes.byref(value), ctypes.sizeof(value)
        )
    except Exception:
        return False
    return result == 0 and value.value != 0


def _window_text(hwnd: int) -> str:
    length = user32.GetWindowTextLengthW(wt.HWND(hwnd))
    if length <= 0:
        return ""
    buffer = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW(wt.HWND(hwnd), buffer, length + 1)
    return buffer.value.strip()


def _class_name(hwnd: int) -> str:
    buffer = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(wt.HWND(hwnd), buffer, 256)
    return buffer.value


def get_window_title(hwnd: int) -> str:
    try:
        return _window_text(int(hwnd))
    except Exception:
        return ""


def list_windows(exclude_pids: set[int] | None = None) -> list[WindowInfo]:
    if exclude_pids is None:
        exclude_pids = set()
    exclude_pids = set(exclude_pids)
    exclude_pids.add(ctypes.windll.kernel32.GetCurrentProcessId())

    results: list[WindowInfo] = []
    enum_proc = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)

    def _callback(hwnd, _lparam):
        try:
            if not user32.IsWindowVisible(wt.HWND(hwnd)):
                return True
            if user32.GetWindowTextLengthW(wt.HWND(hwnd)) <= 0:
                return True
            pid = wt.DWORD(0)
            user32.GetWindowThreadProcessId(wt.HWND(hwnd), ctypes.byref(pid))
            if pid.value in exclude_pids:
                return True
            title = _window_text(hwnd)
            if not title:
                return True
            if _is_cloaked(hwnd):
                return True
            # 过滤掉纯工具窗口（如输入法候选窗），但保留主窗口
            ex_style = _get_window_long(wt.HWND(hwnd), _GWL_EXSTYLE)
            if ex_style & _WS_EX_TOOLWINDOW:
                return True
            if not user32.IsIconic(wt.HWND(hwnd)):
                input_size(int(hwnd))
            results.append(WindowInfo(int(hwnd), title, _class_name(hwnd)))
        except Exception:
            pass
        return True

    try:
        user32.EnumWindows(enum_proc(_callback), 0)
    except Exception:
        pass
    results.sort(key=lambda w: w.title.lower())
    return results


def is_window(hwnd: int) -> bool:
    if not hwnd:
        return False
    try:
        return bool(user32.IsWindow(wt.HWND(int(hwnd))))
    except Exception:
        return False


def is_minimized(hwnd: int) -> bool:
    try:
        return bool(user32.IsIconic(wt.HWND(int(hwnd))))
    except Exception:
        return False


def client_to_screen(hwnd: int, x: int, y: int) -> tuple[int, int]:
    point = wt.POINT(int(x), int(y))
    if not user32.ClientToScreen(wt.HWND(int(hwnd)), ctypes.byref(point)):
        return int(x), int(y)
    return int(point.x), int(point.y)


def get_client_size(hwnd: int) -> tuple[int, int]:
    rect = wt.RECT()
    if not user32.GetClientRect(wt.HWND(int(hwnd)), ctypes.byref(rect)):
        return 0, 0
    return max(0, rect.right - rect.left), max(0, rect.bottom - rect.top)


class _Placement(ctypes.Structure):
    _fields_ = [
        ("length", wt.UINT),
        ("flags", wt.UINT),
        ("show", wt.UINT),
        ("minimum", wt.POINT),
        ("maximum", wt.POINT),
        ("normal", wt.RECT),
    ]


user32.GetWindowPlacement.argtypes = [wt.HWND, ctypes.POINTER(_Placement)]
user32.GetMenu.argtypes = [wt.HWND]
user32.GetMenu.restype = wt.HMENU
user32.AdjustWindowRectEx.argtypes = [ctypes.POINTER(wt.RECT), wt.DWORD, wt.BOOL, wt.DWORD]
_last_size = {}


def input_size(hwnd: int) -> tuple[int, int]:
    """Do not fake capture geometry. Estimate only message-input coordinates."""
    size = get_client_size(hwnd)
    key = (hwnd, window_pid(hwnd))
    if not is_minimized(hwnd):
        if min(size) > 0:
            if len(_last_size) > 1024:
                _last_size.clear()
            _last_size[key] = size
        return size
    if key in _last_size:
        return _last_size[key]
    place = _Placement()
    place.length = ctypes.sizeof(place)
    if not user32.GetWindowPlacement(hwnd, ctypes.byref(place)):
        return size
    r = place.normal
    frame = wt.RECT()
    style = _get_window_long(hwnd, -16) & 0xFFFFFFFF
    exstyle = _get_window_long(hwnd, _GWL_EXSTYLE) & 0xFFFFFFFF
    args = ctypes.byref(frame), wt.DWORD(style), bool(user32.GetMenu(hwnd)), wt.DWORD(exstyle)
    if hasattr(user32, "AdjustWindowRectExForDpi"):
        dpi = user32.GetDpiForWindow(wt.HWND(hwnd)) or 96
        user32.AdjustWindowRectExForDpi(*args, dpi)
    else:
        user32.AdjustWindowRectEx(*args)
    w = (r.right - r.left) - (frame.right - frame.left)
    h = (r.bottom - r.top) - (frame.bottom - frame.top)
    return (w, h) if min(w, h) > 0 else size


def get_client_screen_rect(hwnd: int) -> tuple[int, int, int, int]:
    width, height = get_client_size(hwnd)
    x, y = client_to_screen(hwnd, 0, 0)
    return x, y, width, height


def get_window_screen_rect(hwnd: int) -> tuple[int, int, int, int]:
    rect = wt.RECT()
    if not user32.GetWindowRect(wt.HWND(int(hwnd)), ctypes.byref(rect)):
        return 0, 0, 0, 0
    return rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top


def get_foreground_window() -> int:
    try:
        return int(user32.GetForegroundWindow() or 0)
    except Exception:
        return 0


def window_pid(hwnd: int) -> int:
    pid = wt.DWORD(0)
    try:
        user32.GetWindowThreadProcessId(wt.HWND(int(hwnd)), ctypes.byref(pid))
    except Exception:
        return 0
    return int(pid.value)


def _current_pid() -> int:
    try:
        return int(kernel32.GetCurrentProcessId())
    except Exception:
        return 0


def _make_lparam(x: int, y: int) -> int:
    x = min(32767, max(-32768, int(x)))
    y = min(32767, max(-32768, int(y)))
    return ((y & 0xFFFF) << 16) | (x & 0xFFFF)


class _GuiThreadInfo(ctypes.Structure):
    _fields_ = (
        [("cbSize", wt.DWORD), ("flags", wt.DWORD)]
        + [(name, wt.HWND) for name in ("active", "focus", "capture", "menu", "move", "caret")]
        + [("rect", wt.RECT)]
    )


user32.GetGUIThreadInfo.argtypes = [wt.DWORD, ctypes.POINTER(_GuiThreadInfo)]
user32.IsChild.argtypes = [wt.HWND, wt.HWND]
user32.ChildWindowFromPointEx.argtypes = [wt.HWND, wt.POINT, wt.UINT]
user32.ChildWindowFromPointEx.restype = wt.HWND
user32.MapWindowPoints.argtypes = [wt.HWND, wt.HWND, ctypes.POINTER(wt.POINT), wt.UINT]


def keyboard_target(hwnd: int) -> int:
    """Use the target thread's focused child only if it belongs to this window."""
    info = _GuiThreadInfo()
    info.cbSize = ctypes.sizeof(info)
    thread_id = user32.GetWindowThreadProcessId(wt.HWND(hwnd), None)
    if thread_id and user32.GetGUIThreadInfo(thread_id, ctypes.byref(info)):
        if info.focus and user32.IsChild(hwnd, info.focus):
            return int(info.focus)
    return hwnd


def mouse_target(hwnd, x, y, pinned=None):
    point = wt.POINT(x, y)
    if pinned and (pinned == hwnd or user32.IsChild(hwnd, pinned)):
        user32.MapWindowPoints(hwnd, pinned, ctypes.byref(point), 1)
        return pinned, point.x, point.y
    for _ in range(12):
        child = user32.ChildWindowFromPointEx(hwnd, point, 7)
        if not child or child == hwnd:
            break
        user32.MapWindowPoints(hwnd, child, ctypes.byref(point), 1)
        hwnd = int(child)
    return hwnd, point.x, point.y


def post_click(hwnd: int, x: int, y: int, button: str = "left") -> bool:
    """Post a click message to the window without touching the real cursor."""
    hwnd = int(hwnd)
    hwnd, x, y = mouse_target(hwnd, x, y)
    lparam = _make_lparam(x, y)
    if button == "middle":
        down, up, mk = 0x207, 0x208, 16
    elif button == "right":
        down, up, mk = WM_RBUTTONDOWN, WM_RBUTTONUP, MK_RBUTTON
    else:
        down, up, mk = WM_LBUTTONDOWN, WM_LBUTTONUP, MK_LBUTTON
    try:
        user32.PostMessageW(wt.HWND(hwnd), WM_MOUSEMOVE, 0, lparam)
        ok_down = bool(user32.PostMessageW(wt.HWND(hwnd), down, mk, lparam))
        time.sleep(0.012)
        ok_up = bool(user32.PostMessageW(wt.HWND(hwnd), up, 0, lparam))
        return ok_down and ok_up
    except Exception:
        return False


def send_click_foreground(
    hwnd: int,
    x: int,
    y: int,
    button: str = "left",
    restore_cursor: bool = True,
    restore_focus: bool = True,
) -> bool:
    """Physical click at the window location.

    ``restore_cursor`` moves the pointer back to where it was.
    ``restore_focus`` gives keyboard focus back to the previously active window
    (only if it was not already the click target).
    """
    hwnd = int(hwnd)
    sx, sy = client_to_screen(hwnd, x, y)
    origin = wt.POINT()
    previous = int(user32.GetForegroundWindow() or 0)
    # 不把焦点还给本工具自己，避免前台点击时工具反复弹到游戏上方
    previous_is_self = bool(previous) and window_pid(previous) == _current_pid()
    try:
        if is_minimized(hwnd) or (previous != hwnd and not force_foreground(hwnd)):
            return False
        if get_foreground_window() != hwnd:
            return False
        user32.GetCursorPos(ctypes.byref(origin))
        user32.SetCursorPos(int(sx), int(sy))
        time.sleep(0.01)
        if button == "middle":
            down, up = 0x0020, 0x0040
        elif button == "right":
            down, up = 0x0008, 0x0010
        else:
            down, up = 0x0002, 0x0004
        user32.mouse_event(down, 0, 0, 0, 0)
        time.sleep(0.014)
        user32.mouse_event(up, 0, 0, 0, 0)
        time.sleep(0.006)
        if restore_focus and previous and previous != hwnd and not previous_is_self and is_window(previous):
            user32.SetForegroundWindow(wt.HWND(previous))
        if restore_cursor:
            user32.SetCursorPos(int(origin.x), int(origin.y))
        return True
    except Exception:
        return False


def restore_window(hwnd: int) -> bool:
    """Un-minimize a window (no-op when already visible)."""
    try:
        if user32.IsIconic(wt.HWND(int(hwnd))):
            user32.ShowWindow(wt.HWND(int(hwnd)), 9)  # SW_RESTORE
            time.sleep(0.06)
        return True
    except Exception:
        return False


def force_foreground(hwnd: int) -> bool:
    """Best-effort SetForegroundWindow that also works from background apps."""
    hwnd = int(hwnd)
    if not is_window(hwnd):
        return False
    restore_window(hwnd)
    try:
        if int(user32.GetForegroundWindow() or 0) == hwnd:
            return True
        current_tid = kernel32.GetCurrentThreadId()
        attached: list[int] = []
        foreground = int(user32.GetForegroundWindow() or 0)
        for other in (foreground, hwnd):
            if not other:
                continue
            tid = int(user32.GetWindowThreadProcessId(wt.HWND(other), None) or 0)
            if tid and tid != current_tid and tid not in attached:
                if user32.AttachThreadInput(current_tid, tid, True):
                    attached.append(tid)
        try:
            ok = bool(user32.SetForegroundWindow(wt.HWND(hwnd)))
        finally:
            for tid in attached:
                try:
                    user32.AttachThreadInput(current_tid, tid, False)
                except Exception:
                    pass
        return ok or int(user32.GetForegroundWindow() or 0) == hwnd
    except Exception:
        return False


def get_cursor_pos() -> tuple[int, int]:
    point = wt.POINT()
    try:
        user32.GetCursorPos(ctypes.byref(point))
    except Exception:
        return 0, 0
    return int(point.x), int(point.y)


def set_cursor_pos(x: int, y: int) -> bool:
    try:
        return bool(user32.SetCursorPos(int(x), int(y)))
    except Exception:
        return False


def set_foreground(hwnd: int) -> bool:
    try:
        return bool(user32.SetForegroundWindow(wt.HWND(int(hwnd))))
    except Exception:
        return False


def pointer_action(
    hwnd, kind, start, end=None, button="left", amount=0, stop=None, physical=False, restore_cursor=True
):
    """Move, wheel or drag. Pin the drag to the initial child and always release it."""
    hwnd = int(hwnd)
    pid = window_pid(hwnd)
    if not pid:
        return False
    x, y = start
    child, cx, cy = mouse_target(hwnd, x, y)
    flags = {
        "left": (0x201, 0x202, 1, 2, 4),
        "right": (0x204, 0x205, 2, 8, 16),
        "middle": (0x207, 0x208, 16, 32, 64),
    }
    down, up, mk, physical_down, physical_up = flags.get(button, flags["left"])
    origin = get_cursor_pos() if physical else None

    def valid():
        return (
            window_pid(hwnd) == pid
            and (not physical or get_foreground_window() == hwnd)
            and (not stop or not stop.is_set())
        )

    def current():
        return child == hwnd or bool(user32.IsChild(hwnd, child))

    def post(message, param, xp, yp):
        return bool(
            current()
            and window_pid(hwnd) == pid
            and user32.PostMessageW(wt.HWND(child), message, param, _make_lparam(xp, yp))
        )

    def move(xp, yp, held=False):
        nonlocal cx, cy
        if not valid() or not current():
            return False
        if physical:
            return set_cursor_pos(*client_to_screen(hwnd, xp, yp))
        _, cx, cy = mouse_target(hwnd, xp, yp, child)
        return post(WM_MOUSEMOVE, mk if held else 0, cx, cy)

    pressed = False
    try:
        if not valid():
            return False
        if kind == "wheel":
            delta = max(-120, min(120, int(amount))) * 120
            if physical:
                if not move(x, y):
                    return False
                user32.mouse_event(0x800, 0, 0, delta & 0xFFFFFFFF, 0)
                return True
            sx, sy = client_to_screen(hwnd, x, y)
            return post(0x020A, (delta & 0xFFFF) << 16, sx, sy)
        if not move(x, y):
            return False
        if kind == "move":
            return True
        if kind != "drag" or not end or not valid():
            return False
        if physical:
            user32.mouse_event(physical_down, 0, 0, 0, 0)
            pressed = True
        else:
            pressed = post(down, mk, cx, cy)
        if not pressed:
            return False
        duration = max(0, min(60000, amount)) / 1000
        frames = max(1, int(duration * 75))
        start_time = time.monotonic()
        for step in range(1, frames + 1):
            t = step / frames
            wait = max(0, start_time + duration * t - time.monotonic())
            if stop:
                if stop.wait(wait):
                    return False
            elif wait:
                time.sleep(wait)
            if not move(round(x + (end[0] - x) * t), round(y + (end[1] - y) * t), True):
                return False
        return True
    finally:
        if pressed:
            if physical:
                user32.mouse_event(physical_up, 0, 0, 0, 0)
            else:
                post(up, 0, cx, cy)
        if physical and restore_cursor and kind != "move" and origin and get_foreground_window() == hwnd:
            set_cursor_pos(*origin)
