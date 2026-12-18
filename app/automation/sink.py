"""Input sinks: deliver actions to one window or broadcast to several."""

from __future__ import annotations

import random
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from .. import winapi
from ..keycodes import parse_combo
from . import keys


def _jitter(x: int, y: int, amount: int) -> tuple[int, int]:
    if amount > 0:
        x += random.randint(-amount, amount)
        y += random.randint(-amount, amount)
    return int(x), int(y)


def _post_combo(hwnd: int, combo: str, hold_ms: int = 24, stop=None, physical=False) -> bool:
    parsed = parse_combo(combo)
    if parsed is None:
        return False
    mods, vk = parsed
    mod_vks = [code for flag, code in ((1, 0x12), (2, 0x11), (4, 0x10), (8, 0x5B)) if mods & flag]
    if stop and stop.is_set():
        return False
    hwnd = winapi.keyboard_target(hwnd)
    pressed = []
    ok = True
    try:
        for code in (*mod_vks, vk):
            if not (keys.key_down(code) if physical else keys.post_key(hwnd, code, True)):
                ok = False
                break
            pressed.append(code)
        delay = min(3600, max(0.005, hold_ms / 1000.0))
        if stop:
            stop.wait(delay)
        else:
            time.sleep(delay)
    finally:
        for code in reversed(pressed):
            ok = (keys.key_up(code) if physical else keys.post_key(hwnd, code, False)) and ok
    return ok


class InputSink:
    def click(self, x: int, y: int, button: str = "left", jitter: int = 0) -> bool:
        raise NotImplementedError

    def key_tap(self, combo: str, hold_ms: int = 30) -> bool:
        raise NotImplementedError

    def key_hold(self, combo: str, hold_ms: int = 500) -> bool:
        return self.key_tap(combo, hold_ms)

    def text(self, value: str) -> bool:
        raise NotImplementedError


class SingleSink(InputSink):
    """Send to one target window."""

    def __init__(
        self,
        hwnd: int,
        click_mode: str = "background",
        restore_cursor: bool = True,
        restore_focus: bool = True,
    ) -> None:
        self.hwnd = int(hwnd)
        self.stop_event = None
        self.pid = winapi.window_pid(hwnd)
        self.click_mode = click_mode if click_mode in ("background", "foreground") else "background"
        self.restore_cursor = bool(restore_cursor)
        self.restore_focus = bool(restore_focus)

    def click(self, x: int, y: int, button: str = "left", jitter: int = 0) -> bool:
        if not self.valid():
            return False
        x, y = _jitter(x, y, jitter)
        if self.click_mode == "foreground":
            return winapi.send_click_foreground(
                self.hwnd, x, y, button, self.restore_cursor, self.restore_focus
            )
        return winapi.post_click(self.hwnd, x, y, button)

    def valid(self):
        return bool(self.pid and winapi.window_pid(self.hwnd) == self.pid)

    def pointer(self, kind, start, end=None, button="left", amount=0):
        return self._deliver(
            lambda fg: winapi.pointer_action(
                self.hwnd, kind, start, end, button, amount, self.stop_event, fg, self.restore_cursor
            )
        )

    def _deliver(self, callback):
        if not self.valid():
            return False
        if self.click_mode == "background":
            return callback(False)
        previous = winapi.get_foreground_window()
        if winapi.is_minimized(self.hwnd) or not winapi.force_foreground(self.hwnd):
            return False
        try:
            return winapi.get_foreground_window() == self.hwnd and callback(True)
        finally:
            if (
                self.restore_focus
                and previous
                and previous != self.hwnd
                and winapi.get_foreground_window() == self.hwnd
            ):
                winapi.set_foreground(previous)

    def key_tap(self, combo: str, hold_ms: int = 30) -> bool:
        return self._deliver(lambda fg: _post_combo(self.hwnd, combo, hold_ms, self.stop_event, fg))

    def text(self, value: str) -> bool:
        return self._deliver(
            lambda fg: (
                keys.send_text(value, self.stop_event, self.hwnd)
                if fg
                else keys.post_text(winapi.keyboard_target(self.hwnd), value, self.stop_event, self.valid)
            )
        )


class SyncSink(InputSink):
    """Manual test broadcast always uses background messages."""

    def __init__(self, hwnds, mode="message", restore_cursor=True, restore_focus=True):
        self.hwnds = list(dict.fromkeys(hwnds))
        self.targets = [SingleSink(hwnd) for hwnd in self.hwnds]

    def click(self, x, y, button="left", jitter=0):
        return any([sink.click(x, y, button, jitter) for sink in self.targets])

    def key_tap(self, combo, hold_ms=30):
        return any([sink.key_tap(combo, hold_ms) for sink in self.targets])

    def text(self, value):
        return any([sink.text(value) for sink in self.targets])


@dataclass
class RuntimeTarget:
    sink: InputSink
    hwnd: int
    backend: str = "printwindow"
    label: str = ""
    extra_hwnds: list[int] = field(default_factory=list)

    index: int = 1
    count: int = 1

    def run_each(self, callback, log):
        """One independent VM per target, with a shared cancellation event."""
        if not self.extra_hwnds:
            return callback(self, log)
        targets = list(dict.fromkeys(self.extra_hwnds))
        sinks = {s.hwnd: s for s in self.sink.targets}

        def run(index, hwnd):
            prefix = f"[{index}/{len(targets)} · {hwnd:X}] "

            def write(message):
                log(prefix + str(message))

            try:
                target = RuntimeTarget(
                    sinks[hwnd], hwnd, self.backend, self.label, index=index, count=len(targets)
                )
                reason = callback(target, write)
            except Exception as exc:
                reason = str(exc)
            write(reason)
            return reason

        with ThreadPoolExecutor(max_workers=len(targets), thread_name_prefix="window") as pool:
            jobs = [pool.submit(run, i, h) for i, h in enumerate(targets, 1)]
            reasons = list(dict.fromkeys(job.result() for job in jobs))
        return " · ".join(reasons)


class PreviewSink(InputSink):
    """Non-interactive action trace; intentionally has no OS input calls."""

    def __init__(self, log):
        self.log = log
        self.emitted = 0

    def _trace(self, msg):
        self.emitted += 1
        if self.emitted > 500:
            from ..i18n import tr

            raise ValueError(tr("预演已达 500 步上限"))
        self.log("› " + msg)
        return True

    def click(self, x, y, button="left", jitter=0):
        return self._trace(f"click {x} {y} {button}")

    def key_tap(self, combo, hold_ms=30):
        return self._trace("key " + combo)

    def key_hold(self, combo, hold_ms=500):
        return self._trace(f"hold {combo} {hold_ms}")

    def text(self, value):
        from ..i18n import tr

        return self._trace(tr("输入文本 · {0} 字符", len(value)))

    def pointer(self, kind, start, end, button, amount):
        return self._trace(
            f"{kind} {start}"
            + (f" → {end} {amount} ms {button}" if end else (f" {amount}" if kind == "wheel" else ""))
        )
