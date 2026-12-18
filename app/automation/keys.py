"""Keyboard / mouse injection helpers.

Physical input uses SendInput with scan codes so games that read Raw Input or
DirectInput still see the keys. Message input is only usable for windows that
honour synthetic WM_* messages (FOXHOLE does not).
"""

from __future__ import annotations

import ctypes
import time
from ctypes import wintypes as wt
from typing import Optional

from ..keycodes import (
    EXTENDED_KEYS,
    MOD_ALT,
    MOD_CONTROL,
    MOD_SHIFT,
    MOD_WIN,
    parse_combo,
)

user32 = ctypes.WinDLL("user32", use_last_error=True)

INPUT_MOUSE = 0
INPUT_KEYBOARD = 1
KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004
KEYEVENTF_SCANCODE = 0x0008
MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_XDOWN = 0x0080
MOUSEEVENTF_XUP = 0x0100

WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
WM_CHAR = 0x0102


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wt.WORD),
        ("wScan", wt.WORD),
        ("dwFlags", wt.DWORD),
        ("time", wt.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wt.LONG),
        ("dy", wt.LONG),
        ("mouseData", wt.DWORD),
        ("dwFlags", wt.DWORD),
        ("time", wt.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", wt.DWORD), ("wParamL", wt.WORD), ("wParamH", wt.WORD)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wt.DWORD), ("u", _INPUTUNION)]


user32.GetForegroundWindow.restype = wt.HWND
user32.SendInput.argtypes = [wt.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
user32.SendInput.restype = wt.UINT
user32.MapVirtualKeyW.argtypes = [wt.UINT, wt.UINT]
user32.MapVirtualKeyW.restype = wt.UINT
user32.VkKeyScanW.argtypes = [wt.WCHAR]
user32.VkKeyScanW.restype = ctypes.c_short
user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
user32.GetAsyncKeyState.restype = ctypes.c_short
user32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
user32.PostMessageW.restype = wt.BOOL

_MOD_VK = {MOD_CONTROL: 0x11, MOD_SHIFT: 0x10, MOD_ALT: 0x12, MOD_WIN: 0x5B}


def _send(*inputs: INPUT) -> bool:
    if not inputs:
        return True
    array = (INPUT * len(inputs))(*inputs)
    sent = user32.SendInput(len(inputs), array, ctypes.sizeof(INPUT))
    return int(sent) == len(inputs)


def _key_input(vk: int, down: bool, scan: bool = True) -> INPUT:
    flags = 0 if down else KEYEVENTF_KEYUP
    item = INPUT()
    item.type = INPUT_KEYBOARD
    item.u.ki.wVk = 0
    item.u.ki.wScan = 0
    if scan and 0 < vk < 0x100:
        code = user32.MapVirtualKeyW(vk, 0) & 0xFF
        if code:
            item.u.ki.wScan = code
            item.u.ki.dwFlags = flags | KEYEVENTF_SCANCODE
            if vk in EXTENDED_KEYS:
                item.u.ki.dwFlags |= KEYEVENTF_EXTENDEDKEY
            return item
    item.u.ki.wVk = vk
    item.u.ki.dwFlags = flags
    return item


def key_down(vk: int) -> bool:
    return _send(_key_input(int(vk), True))


def key_up(vk: int) -> bool:
    return _send(_key_input(int(vk), False))


def tap_key(vk: int, hold_ms: int = 30) -> bool:
    ok = key_down(vk)
    if hold_ms > 0:
        time.sleep(max(0.001, hold_ms / 1000.0))
    return key_up(vk) and ok


def hold_key(vk: int, ms: int) -> bool:
    ok = key_down(vk)
    time.sleep(max(0.001, ms / 1000.0))
    return key_up(vk) and ok


def send_combo(combo: str, hold_ms: int = 30) -> bool:
    parsed = parse_combo(combo)
    if parsed is None:
        return False
    mods, vk = parsed
    vks = [vk_code for flag, vk_code in _MOD_VK.items() if mods & flag]
    for code in vks:
        key_down(code)
        time.sleep(0.012)
    ok = tap_key(vk, hold_ms)
    for code in reversed(vks):
        key_up(code)
        time.sleep(0.008)
    return ok


def handle_hold(combo: str, ms: int) -> bool:
    parsed = parse_combo(combo)
    if parsed is None:
        return False
    mods, vk = parsed
    mod_vks = [code for flag, code in _MOD_VK.items() if mods & flag]
    for code in mod_vks:
        key_down(code)
        time.sleep(0.012)
    key_down(vk)
    time.sleep(max(0.001, ms / 1000.0))
    key_up(vk)
    for code in reversed(mod_vks):
        key_up(code)
        time.sleep(0.008)
    return True


def send_text(text: str, stop=None, hwnd=None) -> bool:
    if not text:
        return True
    ok = True
    for char in text:
        if stop and stop.is_set():
            return False
        if hwnd and user32.GetForegroundWindow() != hwnd:
            return False
        if char in ("\n", "\t"):
            ok = tap_key(13 if char == "\n" else 9) and ok
            continue
        raw = char.encode("utf-16-le")
        events = []
        for i in range(0, len(raw), 2):
            for flags in (0, KEYEVENTF_KEYUP):
                item = INPUT()
                item.type = INPUT_KEYBOARD
                item.u.ki.wScan = int.from_bytes(raw[i : i + 2], "little")
                item.u.ki.dwFlags = KEYEVENTF_UNICODE | flags
                events.append(item)
        ok = _send(*events) and ok
        time.sleep(0.008)
    return ok


def post_key(
    hwnd: int, vk: int, down: bool, *, extended=None, repeat=False, system=False, alt=False, scan_code=0
) -> bool:
    scan = scan_code or (user32.MapVirtualKeyW(int(vk), 0) & 0xFF)
    lparam = 1 | (scan << 16)
    if vk in EXTENDED_KEYS if extended is None else extended:
        lparam |= 1 << 24
    if repeat:
        lparam |= 1 << 30
    if alt:
        lparam |= 1 << 29
    vk = {0xA0: 16, 0xA1: 16, 0xA2: 17, 0xA3: 17, 0xA4: 18, 0xA5: 18}.get(vk, vk)
    msg = (WM_KEYDOWN if down else WM_KEYUP) + (4 if system else 0)
    if not down:
        lparam |= 1 << 30 | 1 << 31
    try:
        return bool(user32.PostMessageW(wt.HWND(int(hwnd)), msg, int(vk), lparam))
    except Exception:
        return False


def post_text(hwnd: int, text: str, stop=None, valid=None) -> bool:
    """Throttle long WM_CHAR batches. Never cancel halfway through a surrogate pair."""
    dest = wt.HWND(int(hwnd))
    for idx, char in enumerate((text or "").replace("\r\n", "\n").replace("\n", "\r")):
        if idx and idx % 128 == 0:
            if stop is None:
                time.sleep(0.005)
            elif stop.wait(0.005):
                return False
        if (stop and stop.is_set()) or (idx % 32 == 0 and valid and not valid()):
            return False
        try:
            raw = char.encode("utf-16-le")
            for offset in range(0, len(raw), 2):
                if not user32.PostMessageW(
                    dest, WM_CHAR, int.from_bytes(raw[offset : offset + 2], "little"), 1
                ):
                    return False
        except (OSError, ValueError, ctypes.ArgumentError):
            return False
    return True


def mouse_click_flags(button: str) -> Optional[tuple[int, int, int]]:
    name = (button or "left").lower()
    if name == "right":
        return MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP, 0
    if name in ("middle", "mouse3"):
        return MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP, 0
    if name in ("mouse4", "x1"):
        return MOUSEEVENTF_XDOWN, MOUSEEVENTF_XUP, 1
    if name in ("mouse5", "x2"):
        return MOUSEEVENTF_XDOWN, MOUSEEVENTF_XUP, 2
    return MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP, 0


def async_key_down(vk: int) -> bool:
    try:
        return bool(user32.GetAsyncKeyState(int(vk)) & 0x8000)
    except Exception:
        return False
