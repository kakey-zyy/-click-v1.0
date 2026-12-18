"""Virtual-key parsing shared by hotkeys, macros and the input layer."""

from __future__ import annotations

import re
from typing import Optional

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008

NAMED_KEYS = {
    "space": 0x20,
    "spacebar": 0x20,
    "tab": 0x09,
    "esc": 0x1B,
    "escape": 0x1B,
    "enter": 0x0D,
    "return": 0x0D,
    "backspace": 0x08,
    "delete": 0x2E,
    "del": 0x2E,
    "insert": 0x2D,
    "ins": 0x2D,
    "home": 0x24,
    "end": 0x23,
    "pageup": 0x21,
    "pgup": 0x21,
    "pagedown": 0x22,
    "pgdn": 0x22,
    "up": 0x26,
    "down": 0x28,
    "left": 0x25,
    "right": 0x27,
    "printscreen": 0x2C,
    "pause": 0x13,
    "capslock": 0x14,
    "numlock": 0x90,
    "scrolllock": 0x91,
    "shift": 0x10,
    "ctrl": 0x11,
    "control": 0x11,
    "alt": 0x12,
    "`": 0xC0,
    "-": 0xBD,
    "=": 0xBB,
    "[": 0xDB,
    "]": 0xDD,
    "\\": 0xDC,
    ";": 0xBA,
    "'": 0xDE,
    ",": 0xBC,
    ".": 0xBE,
    "/": 0xBF,
}

NAMED_KEYS.update(
    {
        "win": 0x5B,
        "windows": 0x5B,
        "meta": 0x5B,
        "lwin": 0x5B,
        "rwin": 0x5C,
        "menu": 0x5D,
        "sleep": 0x5F,
        "comma": 0xBC,
        "plus": 0xBB,
        "lshift": 0xA0,
        "rshift": 0xA1,
        "lctrl": 0xA2,
        "rctrl": 0xA3,
        "lalt": 0xA4,
        "ralt": 0xA5,
        "clear": 12,
        "cancel": 3,
        "iso": 0xE2,
        **{f"num{i}": 0x60 + i for i in range(10)},
        **{f"numpad{i}": 0x60 + i for i in range(10)},
        **{name: 0x6A + i for i, name in enumerate("multiply add separator subtract decimal divide".split())},
        **{
            name: 0xA6 + i
            for i, name in enumerate(
                "browserback browserforward refresh stop search favorites browserhome mute volume- volumeup "
                "nexttrack prevtrack mediastop play mail media app1 app2".split()
            )
        },
        **{f"vk{vk:02x}": vk for vk in range(1, 255)},
    }
)

MODIFIERS = {
    "ctrl": MOD_CONTROL,
    "control": MOD_CONTROL,
    "alt": MOD_ALT,
    "shift": MOD_SHIFT,
    "win": MOD_WIN,
    "windows": MOD_WIN,
    "meta": MOD_WIN,
}

MOUSE_KEYS = {
    "mouse1": 0x01,
    "mouse2": 0x02,
    "mouse3": 0x04,
    "mouse4": 0x05,
    "mouse5": 0x06,
    "左键": 0x01,
    "右键": 0x02,
    "中键": 0x04,
}

# Keys that need KEYEVENTF_EXTENDEDKEY for SendInput.
EXTENDED_KEYS = {
    0x21,
    0x22,
    0x23,
    0x24,
    0x25,
    0x26,
    0x27,
    0x28,
    0x2D,
    0x2E,
    0x90,
    0x2C,
    0x5B,
    0x5C,
    0x5D,
    0x6F,
    0xA3,
    0xA5,
}


def is_mouse_token(token: str) -> bool:
    return (token or "").strip().lower() in MOUSE_KEYS


def parse_combo(combo: str) -> Optional[tuple[int, int]]:
    """Parse ``ctrl+alt+s`` / ``f8`` / ``mouse4`` into (modifiers, vk)."""
    combo = (combo or "").strip().lower()
    if not combo:
        return None
    if combo in NAMED_KEYS:
        return 0, NAMED_KEYS[combo]
    tokens = [token for token in re.split(r"\s*\+\s*", combo) if token]
    mods = 0
    key_token = None
    for token in tokens:
        token = token.strip().replace(" ", "")
        if not token:
            return None
        if token in MODIFIERS and key_token is None:
            mods |= MODIFIERS[token]
            continue
        if key_token is not None:
            return None
        key_token = token
    if key_token is None:
        return None

    if key_token in MOUSE_KEYS:
        return mods, MOUSE_KEYS[key_token]
    match = re.fullmatch(r"f([1-9]|1[0-9]|2[0-4])", key_token)
    if match:
        return mods, 0x70 + int(match.group(1)) - 1
    if len(key_token) == 1:
        char = key_token
        if "a" <= char <= "z":
            return mods, ord(char.upper())
        if "0" <= char <= "9":
            return mods, ord(char)
        if char in NAMED_KEYS:
            return mods, NAMED_KEYS[char]
        return None
    if key_token in NAMED_KEYS:
        return mods, NAMED_KEYS[key_token]
    return None


def data_key_to_combo(combo: str) -> str:
    """Normalize a user-typed combo for display/storage."""
    parsed = parse_combo(combo)
    return combo.strip().lower() if parsed else ""


# Logical codes outside the VK range are only used by the sync filter.
SPECIAL = {
    "numenter": 0x10D,
    "wheelup": 0x201,
    "wheeldown": 0x202,
    "wheelleft": 0x203,
    "wheelright": 0x204,
    "mousemove": 0x205,
}
SIDES = {
    "ctrl": ("lctrl", "rctrl"),
    "shift": ("lshift", "rshift"),
    "alt": ("lalt", "ralt"),
    "win": ("lwin", "rwin"),
}


def filter_code(token: str) -> int:
    if token in SPECIAL:
        return SPECIAL[token]
    value = parse_combo(token)
    return value[1] if value and not value[0] else 0


def blocked_codes(text: str) -> set[int]:
    result = set()
    for name in re.split(r"[,，\s]+", (text or "").strip().lower()):
        name = {"control": "ctrl", "windows": "win", "meta": "win"}.get(name, name)
        for token in SIDES.get(name, (name,)):
            code = filter_code(token)
            if code:
                result.add(code)
    return result
