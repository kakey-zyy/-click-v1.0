"""Foreground source, message-only followers. Never rotate focus or restore windows."""

from __future__ import annotations

import ctypes
import threading
import time
from collections import deque
from ctypes import wintypes as wt
from typing import Any, Optional

from PySide6.QtCore import QObject, Signal

from app.i18n import tr

from .. import winapi
from ..keycodes import SPECIAL
from . import keys

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

WH_KEYBOARD_LL = 13
WH_MOUSE_LL = 14
WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
WM_SYSKEYDOWN = 0x0104
WM_SYSKEYUP = 0x0105
WM_MOUSEMOVE = 0x0200
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
WM_RBUTTONDOWN = 0x0204
WM_RBUTTONUP = 0x0205
WM_MBUTTONDOWN = 0x0207
WM_MBUTTONUP = 0x0208
WM_MOUSEWHEEL = 0x020A
LLKHF_INJECTED = 0x10
LLMHF_INJECTED = 0x01
WM_QUIT = 0x0012


class _KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("vkCode", wt.DWORD),
        ("scanCode", wt.DWORD),
        ("flags", wt.DWORD),
        ("time", wt.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class _MSLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("pt", wt.POINT),
        ("mouseData", wt.DWORD),
        ("flags", wt.DWORD),
        ("time", wt.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


_HOOKPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, wt.WPARAM, wt.LPARAM)

user32.SetWindowsHookExW.argtypes = [ctypes.c_int, _HOOKPROC, wt.HINSTANCE, wt.DWORD]
user32.SetWindowsHookExW.restype = ctypes.c_void_p
user32.CallNextHookEx.argtypes = [ctypes.c_void_p, ctypes.c_int, wt.WPARAM, wt.LPARAM]
user32.CallNextHookEx.restype = ctypes.c_ssize_t
user32.UnhookWindowsHookEx.argtypes = [ctypes.c_void_p]
user32.UnhookWindowsHookEx.restype = wt.BOOL
user32.GetMessageW.argtypes = [ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT]
user32.TranslateMessage.argtypes = [ctypes.POINTER(wt.MSG)]
user32.DispatchMessageW.argtypes = [ctypes.POINTER(wt.MSG)]
user32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
user32.PostMessageW.restype = wt.BOOL
user32.PostThreadMessageW.argtypes = [wt.DWORD, wt.UINT, wt.WPARAM, wt.LPARAM]
user32.PostThreadMessageW.restype = wt.BOOL
kernel32.GetModuleHandleW.restype = wt.HMODULE
kernel32.GetCurrentProcessId.restype = wt.DWORD
kernel32.GetCurrentThreadId.restype = wt.DWORD


def _lparam(x: int, y: int) -> int:
    x = min(32767, max(-32768, int(x)))
    y = min(32767, max(-32768, int(y)))
    return ((y & 0xFFFF) << 16) | (x & 0xFFFF)


BUTTONS = {
    WM_LBUTTONDOWN: (1, True),
    WM_LBUTTONUP: (1, False),
    WM_RBUTTONDOWN: (2, True),
    WM_RBUTTONUP: (2, False),
    WM_MBUTTONDOWN: (4, True),
    WM_MBUTTONUP: (4, False),
}
BUTTON_MASK = {1: 1, 2: 2, 4: 16, 5: 32, 6: 64}
BUTTON_OPTION = {1: "mouse_left", 2: "mouse_right", 4: "mouse_middle", 5: "mouse_side", 6: "mouse_side"}
NUM_NAV = {vk: 0x60 + i for i, vk in enumerate((45, 35, 40, 34, 37, 12, 39, 36, 38, 33, 46))}
NUM_NAV[46] = 0x6E


class _HookThread(threading.Thread):
    def __init__(self, engine: "SyncEngine") -> None:
        super().__init__(name="sync-hooks", daemon=True)
        self.engine = engine
        self.thread_id = 0
        self.ready = threading.Event()
        self._kb_cb = _HOOKPROC(self.engine._on_key)
        self._mouse_cb = _HOOKPROC(self.engine._on_mouse)

    def run(self) -> None:
        self.thread_id = int(kernel32.GetCurrentThreadId())
        hmod = kernel32.GetModuleHandleW(None)
        kb_hook = user32.SetWindowsHookExW(WH_KEYBOARD_LL, self._kb_cb, hmod, 0)
        mouse_hook = user32.SetWindowsHookExW(WH_MOUSE_LL, self._mouse_cb, hmod, 0)
        self.engine._hooks_ok = bool(kb_hook and mouse_hook)
        msg = wt.MSG()
        user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)
        self.ready.set()
        if not self.engine._hooks_ok or self.engine._stop_event.is_set():
            for hook in (kb_hook, mouse_hook):
                if hook:
                    user32.UnhookWindowsHookEx(hook)
            return
        msg = wt.MSG()
        try:
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
        finally:
            try:
                user32.UnhookWindowsHookEx(kb_hook)
                user32.UnhookWindowsHookEx(mouse_hook)
            except Exception:
                pass

    def quit(self) -> None:
        if self.thread_id:
            try:
                user32.PostThreadMessageW(self.thread_id, WM_QUIT, 0, 0)
            except Exception:
                pass


class SyncEngine(QObject):
    """Captures user input and broadcasts it to the configured windows."""

    message = Signal(str)
    stats = Signal(int, int, float)  # captured, broadcast, latency(ms)
    state_changed = Signal(bool)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._cfg: dict[str, Any] = {}
        self._cfg_lock = threading.Lock()
        self._shortcuts = {}
        self._shortcut_down = set()
        self.paused = False
        self._source_state = None
        self._running = False
        self._hooks_ok = False
        self._own_pid = int(kernel32.GetCurrentProcessId())

        self._hook_thread: Optional[_HookThread] = None
        self._worker: Optional[threading.Thread] = None
        self._stop_event = threading.Event()
        self._wake = threading.Event()
        self._queue: deque = deque()
        self._queue_lock = threading.Lock()
        self._held = {}
        self._swallowed = set()
        self._drops = 0
        self._captured = 0
        self._sent = 0
        self._latency = 0.0
        self._last_bcast = 0.0
        self._last_stats = 0.0
        self._last_move_log = 0.0

    # ------------------------------------------------------------- lifecycle
    def set_config(self, config: dict[str, Any]) -> None:
        with self._cfg_lock:
            cfg = dict(config, mode="message")
            cfg["hwnds"] = tuple(
                dict.fromkeys(h for h in cfg.get("hwnds", ()) if h and h != cfg.get("master_hwnd"))
            )
            cfg["pids"] = {h: winapi.window_pid(h) for h in (*cfg["hwnds"], cfg.get("master_hwnd")) if h}
            if cfg != self._cfg:
                self._cfg = cfg
                self._wake.set()

    def config(self) -> dict[str, Any]:
        with self._cfg_lock:
            return dict(self._cfg)

    def set_shortcuts(self, combos):
        shortcuts = {}
        for mods, vk in combos:
            shortcuts.setdefault(vk, set()).add(mods)
        self._shortcuts = shortcuts

    def _is_shortcut(self, code, down):
        if not down:
            if code in self._shortcut_down:
                self._shortcut_down.discard(code)
                return True
            return False
        matches = self._shortcuts.get(code)
        if not matches:
            return False
        if 0 in matches:
            self._shortcut_down.add(code)
            return True
        mods = sum(flag for flag, vk in ((1, 18), (2, 17), (4, 16)) if keys.async_key_down(vk))
        if keys.async_key_down(91) or keys.async_key_down(92):
            mods |= 8
        if mods in matches:
            self._shortcut_down.add(code)
            return True
        return False

    def is_running(self) -> bool:
        return self._running

    def start(self) -> tuple[bool, str]:
        if self._running:
            return True, tr("同步已在运行")
        if any(t and t.is_alive() for t in (self._worker, self._hook_thread)):
            return False, tr("同步正在停止")
        self._stop_event.clear()
        self._hooks_ok = False
        self._swallowed.clear()
        self._shortcut_down.clear()
        self.paused = False
        self._source_state = None
        self._held.clear()
        self._queue.clear()
        self._drops = 0
        self._captured = 0
        self._sent = 0
        self._latency = 0.0

        self._hook_thread = _HookThread(self)
        self._hook_thread.start()
        if not self._hook_thread.ready.wait(2.0) or not self._hooks_ok:
            self._stop_event.set()
            self._hook_thread.quit()
            self._hook_thread.join(timeout=0.5)
            return False, tr("安装键鼠钩子失败（可能有安全软件拦截）")

        self._running = True
        self._worker = threading.Thread(target=self._worker_loop, name="sync-broadcast", daemon=True)
        self._worker.start()
        self.state_changed.emit(True)
        return True, tr("同步已启动")

    def stop(self) -> None:
        if not self._running:
            return
        self._running = False
        self.paused = False
        self._stop_event.set()
        self._wake.set()
        hook = self._hook_thread
        if hook is not None:
            hook.quit()
            hook.join(timeout=1.5)
        worker = self._worker
        if worker is not None:
            worker.join(timeout=1.5)
        self.state_changed.emit(False)

    # ------------------------------------------------------------ hook input
    def toggle_pause(self):
        if not self._running:
            return
        self.paused = not self.paused
        # Invalidate pending events and release held inputs even on rapid resume.
        with self._queue_lock:
            self._cfg = dict(self._cfg)
            self._queue.clear()
        self._wake.set()

    def _source(self, cfg):
        if self.paused or not self._running or not cfg.get("hwnds"):
            return 0
        source = winapi.get_foreground_window()
        if not source or source in cfg["hwnds"] or winapi.window_pid(source) == self._own_pid:
            return 0
        if cfg.get("only_master", True):
            if source != cfg.get("master_hwnd") or winapi.window_pid(source) != cfg["pids"].get(source):
                return 0
        return source

    def _enqueue(self, cfg, source, kind, code, down, data):
        blocked = code in cfg.get("_block_vks", ())
        if blocked and (not cfg.get("block_local") or source != cfg.get("master_hwnd") or kind == "move"):
            return False
        now = time.perf_counter()
        event = (cfg, source, kind, code, down, data, now)
        with self._queue_lock:
            if kind == "move" and self._queue and self._queue[-1][2] == "move":
                self._queue.pop()
            if len(self._queue) >= 512:
                self._queue.clear()
                self._drops += 1
                self._queue.append((cfg, source, "reset", 0, False, None, now))
            self._queue.append(event)
        self._captured += 1
        self._wake.set()
        # Never swallow input outside an explicit master or lock the local pointer.
        return (
            blocked
            and kind != "move"
            and source == cfg.get("master_hwnd")
            and any(winapi.window_pid(h) == cfg["pids"][h] != 0 for h in cfg["hwnds"])
        )

    def _route(self, kind, code, down, data):
        cfg = self._cfg
        pair = kind in ("button", "key")
        swallowed = code in self._swallowed
        if pair and not down:
            self._swallowed.discard(code)
        if kind == "key" and self._is_shortcut(code, down):
            return False
        source = self._source(cfg)
        if self._source_state != (id(cfg), source):
            self._swallowed.clear()
            self._source_state = (id(cfg), source)
            swallowed = False
        if not source:
            return False
        option = (
            BUTTON_OPTION[code]
            if kind == "button"
            else {"key": "keyboard", "wheel": "mouse_wheel", "move": "mouse_move"}[kind]
        )
        if not cfg.get(option, True):
            return False
        if kind != "key":
            x, y = data[:2]
            ox, oy, w, h = winapi.get_client_screen_rect(source)
            if not w or not h or ((kind != "button" or down) and not (ox <= x < ox + w and oy <= y < oy + h)):
                return False
            data = (min(0.999999, max(0, (x - ox) / w)), min(0.999999, max(0, (y - oy) / h)), *data[2:])
        block = self._enqueue(cfg, source, kind, code, down, data)
        if pair:
            if not down:
                return swallowed
            if block:
                self._swallowed.add(code)
        return block

    def _on_key(self, n_code, w_param, l_param):
        try:
            if n_code >= 0 and self._running:
                info = _KBDLLHOOKSTRUCT.from_address(int(l_param))
                if not info.flags & LLKHF_INJECTED:
                    vk = int(info.vkCode)
                    ext = bool(info.flags & 1)
                    code = SPECIAL["numenter"] if vk == 13 and ext else vk
                    if not ext and info.scanCode:
                        code = NUM_NAV.get(code, code)
                    down = w_param in (WM_KEYDOWN, WM_SYSKEYDOWN)
                    data = (
                        vk,
                        ext,
                        int(info.scanCode),
                        w_param in (WM_SYSKEYDOWN, WM_SYSKEYUP),
                        bool(info.flags & 32),
                    )
                    if self._route("key", code, down, data):
                        return 1
        except Exception:
            self._drops += 1
        return user32.CallNextHookEx(0, n_code, w_param, l_param)

    def _on_mouse(self, n_code, w_param, l_param):
        try:
            if n_code >= 0 and self._running:
                info = _MSLLHOOKSTRUCT.from_address(int(l_param))
                if not info.flags & LLMHF_INJECTED:
                    pt = (info.pt.x, info.pt.y)
                    msg = int(w_param)
                    extra = ctypes.c_short(info.mouseData >> 16).value
                    if msg == WM_MOUSEMOVE:
                        self._route("move", SPECIAL["mousemove"], False, pt)
                    elif msg in (WM_MOUSEWHEEL, 0x20E):
                        name = (
                            ("wheelup" if extra > 0 else "wheeldown")
                            if msg == WM_MOUSEWHEEL
                            else ("wheelright" if extra > 0 else "wheelleft")
                        )
                        if self._route("wheel", SPECIAL[name], False, (*pt, msg, extra)):
                            return 1
                    elif msg in BUTTONS or msg in (0x20B, 0x20C):
                        code, down = BUTTONS.get(msg, (5 if extra == 1 else 6, msg == 0x20B))
                        if self._route("button", code, down, (*pt, msg, extra)):
                            return 1
        except Exception:
            self._drops += 1
        return user32.CallNextHookEx(0, n_code, w_param, l_param)

    def _flags(self, hwnd):
        flags = 0
        for window, code in self._held:
            if window == hwnd:
                flags |= BUTTON_MASK.get(
                    code, 4 if code in (16, 160, 161) else 8 if code in (17, 162, 163) else 0
                )
        return flags

    def _send(self, hwnd, kind, code, down, data, pid):
        pair = kind in ("key", "button")
        tag = hwnd, code
        previous = self._held.get(tag)
        if pair and not down and not previous:
            return
        if kind == "key":
            receiver = previous[0] if previous else winapi.keyboard_target(hwnd)
            vk, ext, scan, system, alt = data
            ok = winapi.window_pid(receiver) == pid and keys.post_key(
                receiver,
                vk,
                down,
                extended=ext,
                scan_code=scan,
                repeat=bool(previous and down),
                system=system,
                alt=alt,
            )
        else:
            width, height = winapi.input_size(hwnd)
            if not width or not height:
                if down or not previous:
                    return
                width, height = 1, 1
            x, y = int(data[0] * width), int(data[1] * height)
            pinned = next((v[0] for (h, c), v in self._held.items() if h == hwnd and c in BUTTON_MASK), None)
            receiver, cx, cy = winapi.mouse_target(hwnd, x, y, pinned)
            flags = self._flags(hwnd)
            msg = WM_MOUSEMOVE
            if kind == "wheel":
                msg, delta = data[2:]
                flags |= (delta & 0xFFFF) << 16
                cx, cy = winapi.client_to_screen(hwnd, x, y)
            elif kind == "button":
                msg = data[2]
                mask = BUTTON_MASK[code]
                flags = flags | mask if down else flags & ~mask
                if code >= 5:
                    flags |= (code - 4) << 16
            ok = winapi.window_pid(receiver) == pid and user32.PostMessageW(
                receiver, msg, flags, _lparam(cx, cy)
            )
        if ok:
            self._sent += 1
            if pair and down:
                self._held[tag] = (receiver, kind, data, pid)
        else:
            self._drops += 1
        if pair and not down:
            self._held.pop(tag, None)

    def _release(self):
        for hwnd, code in reversed(list(self._held)):
            receiver, kind, data, pid = self._held[hwnd, code]
            if winapi.window_pid(hwnd) == pid and winapi.window_pid(receiver) == pid:
                if kind == "button":
                    data = (*data[:2], data[2] + 1, data[3])
                self._send(hwnd, kind, code, False, data, pid)
        self._held.clear()

    def _worker_loop(self):
        active = None
        current = 0
        pending = None
        try:
            while not self._stop_event.is_set():
                self._wake.wait(0.01 if pending else 0.035)
                self._wake.clear()
                cfg = self._cfg
                source = self._source(cfg)
                if active is not cfg or current != source:
                    self._release()
                    pending = None
                    active, current = cfg, source
                with self._queue_lock:
                    batch = list(self._queue)
                    self._queue.clear()
                now = time.perf_counter()
                if pending:
                    batch.insert(0, pending)
                    pending = None
                for event in batch:
                    version, origin, kind, code, down, data, t0 = event
                    if (
                        version is not cfg
                        or cfg is not self._cfg
                        or origin != source
                        or self._stop_event.is_set()
                    ):
                        continue
                    if kind == "reset":
                        self._release()
                        continue
                    if kind == "move":
                        if now - self._last_bcast < max(5, cfg.get("move_interval_ms", 15)) / 1000:
                            pending = event
                            continue
                        self._last_bcast = now
                    pending = None
                    before = self._sent
                    for hwnd in cfg["hwnds"]:
                        if self._stop_event.is_set():
                            break
                        pid = cfg["pids"].get(hwnd)
                        if pid and pid != self._own_pid and winapi.window_pid(hwnd) == pid:
                            self._send(hwnd, kind, code, down, data, pid)
                    sample = time.perf_counter() - t0
                    self._latency = self._latency * 0.85 + sample * 0.15 if self._latency else sample
                    if kind != "move" or (cfg.get("debug_verbose") and now - self._last_move_log > 0.25):
                        if kind == "move":
                            self._last_move_log = now
                        symbol = ("↓" if down else "↑") if kind in ("key", "button") else ""
                        self.message.emit(f"{kind}  0x{code:02X} {symbol}   →   {self._sent - before}")
                if self._held and any(not winapi.is_window(h) for h, c in self._held):
                    self._release()
                if now - self._last_stats > 0.4:
                    self._last_stats = now
                    self.stats.emit(self._captured, self._sent, self._latency * 1000)
                    if cfg.get("hwnds") and not any(
                        cfg["pids"].get(h) and winapi.window_pid(h) == cfg["pids"][h] for h in cfg["hwnds"]
                    ):
                        raise RuntimeError(tr("目标窗口已关闭"))
                    if self._drops:
                        self.message.emit(f"PostMessage / input errors: {self._drops}")
                        self._drops = 0
        except Exception as exc:
            self.message.emit(str(exc))
            self._running = False
            self._stop_event.set()
            if self._hook_thread:
                self._hook_thread.quit()
            self.state_changed.emit(False)
        finally:
            self._release()
