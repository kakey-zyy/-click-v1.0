"""Global hotkeys through Win32 RegisterHotKey (no keyboard-hook thread)."""

from __future__ import annotations

import ctypes
from ctypes import wintypes as wt
from typing import Optional

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import QWidget

from app.i18n import tr

user32 = ctypes.WinDLL("user32", use_last_error=True)
user32.RegisterHotKey.argtypes = [wt.HWND, ctypes.c_int, wt.UINT, wt.UINT]
user32.RegisterHotKey.restype = wt.BOOL
user32.UnregisterHotKey.argtypes = [wt.HWND, ctypes.c_int]
user32.UnregisterHotKey.restype = wt.BOOL

WM_HOTKEY = 0x0312
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000


def parse_hotkey(combo: str) -> Optional[tuple[int, int]]:
    from .keycodes import parse_combo

    parsed = parse_combo(combo)
    if not parsed or parsed[1] in (1, 2, 4, 5, 6, 16, 17, 18, 91, 92, 160, 161, 162, 163, 164, 165):
        return None
    return parsed


class _HotkeyWindow(QWidget):
    pressed = Signal(int)

    def __init__(self) -> None:
        super().__init__(None)
        self.setWindowTitle("安可clickHotkeys")
        self.setWindowFlags(Qt.Tool | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_DontShowOnScreen, True)
        self.resize(1, 1)
        self._hwnd = int(self.winId())

    @property
    def hwnd(self) -> int:
        return self._hwnd

    def nativeEvent(self, event_type, message):
        try:
            kind = bytes(event_type) if not isinstance(event_type, str) else event_type.encode()
        except Exception:
            kind = b""
        if kind in (b"windows_generic_MSG", b"windows_dispatcher_MSG"):
            try:
                msg = wt.MSG.from_address(int(message))
                if msg.message == WM_HOTKEY:
                    self.pressed.emit(int(msg.wParam))
                    return True, 0
            except Exception:
                pass
        return False, 0


class HotkeyManager(QObject):
    triggered = Signal(str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._window = _HotkeyWindow()
        self._window.pressed.connect(self._on_pressed)
        self._actions: dict[int, str] = {}
        self._next_id = 1

    @property
    def available(self) -> bool:
        return True

    def rebind(self, mapping: dict[str, str]) -> str | None:
        """Register all valid combos, keeping the ones that succeed."""
        self.clear()
        errors: list[str] = []
        for action, combo in mapping.items():
            combo = (combo or "").strip()
            if not combo:
                continue
            parsed = parse_hotkey(combo)
            if parsed is None:
                errors.append(tr("“{0}”不是有效组合键", combo))
                continue
            mods, vk = parsed
            hotkey_id = self._next_id
            self._next_id += 1
            if not user32.RegisterHotKey(wt.HWND(self._window.hwnd), hotkey_id, mods | MOD_NOREPEAT, vk):
                errors.append(tr("“{0}”注册失败（可能被其他程序占用或与其他热键重复）", combo))
                continue
            self._actions[hotkey_id] = action
        return "；".join(errors) if errors else None

    def _on_pressed(self, hotkey_id: int) -> None:
        action = self._actions.get(hotkey_id)
        if action:
            self.triggered.emit(action)

    def clear(self) -> None:
        for hotkey_id in list(self._actions):
            try:
                user32.UnregisterHotKey(wt.HWND(self._window.hwnd), hotkey_id)
            except Exception:
                pass
        self._actions.clear()
