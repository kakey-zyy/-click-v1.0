from __future__ import annotations

import copy
import random
import threading
import time
from collections import deque
from typing import Optional

import numpy as np
from PySide6.QtCore import QObject, Signal

from app.i18n import tr

from . import vision, winapi
from .capture import CaptureError, CaptureManager
from .config import TEMPLATE_DIR
from .models import Rule


class _RuleState:
    __slots__ = ("next_recog", "next_click", "matches", "match_time", "remaining", "index")

    def __init__(self) -> None:
        self.next_recog = 0.0
        self.next_click = 0.0
        self.matches: list[vision.Match] = []
        self.match_time = 0.0
        self.remaining = 0
        self.index = 0


class Engine(QObject):
    sig_state = Signal(bool)
    sig_log = Signal(str)
    sig_detection = Signal(str, object)
    sig_click = Signal(str, int, int)
    sig_stats = Signal(int, float)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()
        self._state_lock = threading.Lock()
        self._rules: list[Rule] = []
        self._hwnd = 0
        self._capture_backend = "printwindow"
        self._click_mode = "background"
        self._restore_cursor = True
        self._restore_focus = True
        self._coord_scale = 1.0
        self._clicks = 0
        self._template_cache: dict[str, tuple[float, np.ndarray]] = {}
        self._log_times: dict[str, float] = {}
        self._recog_stamps: deque[float] = deque(maxlen=200)

    # ------------------------------------------------------------------ api
    def is_running(self) -> bool:
        thread = self._thread
        return thread is not None and thread.is_alive()

    def start(
        self,
        hwnd: int,
        rules: list[Rule],
        capture_backend: str,
        click_mode: str,
        restore_cursor: bool = True,
        restore_focus: bool = True,
        coord_scale: int = 100,
        hwnds: Optional[list[int]] = None,
    ) -> bool:
        if self.is_running():
            return False
        self._hwnd = int(hwnd)
        self._title = winapi.get_window_title(hwnd) or hwnd
        self._targets = {h: winapi.window_pid(h) for h in (hwnds or [hwnd])}
        if hwnds:
            click_mode = "background"
        self._rules = copy.deepcopy(list(rules))
        self._capture_backend = capture_backend
        self._click_mode = click_mode
        self._restore_cursor = bool(restore_cursor)
        self._restore_focus = bool(restore_focus)
        self._coord_scale = max(0.1, min(4.0, float(coord_scale) / 100.0))
        self._clicks = 0
        self._log_times.clear()
        self._recog_stamps.clear()
        self._stop_event = threading.Event()
        thread = threading.Thread(target=self._run, name="click-engine", daemon=True)
        with self._state_lock:
            self._thread = thread
        thread.start()
        return True

    def stop(self) -> None:
        thread = self._thread
        if thread is None:
            return
        self._stop_event.set()
        if threading.current_thread() is not thread:
            thread.join(timeout=3.0)

    def set_rules(self, rules: list[Rule]) -> None:
        self._rules = copy.deepcopy(list(rules))

    def set_input_options(self, restore_cursor: bool, restore_focus: bool) -> None:
        self._restore_cursor = bool(restore_cursor)
        self._restore_focus = bool(restore_focus)

    def set_coord_scale(self, percent: int) -> None:
        self._coord_scale = max(0.1, min(4.0, float(percent) / 100.0))

    # --------------------------------------------------------------- helpers
    def _snapshot(self) -> list[Rule]:
        return list(self._rules)

    def _log_limited(self, key: str, message: str, interval: float = 3.0) -> None:
        now = time.monotonic()
        if now - self._log_times.get(key, 0.0) >= interval:
            self._log_times[key] = now
            self.sig_log.emit(message)

    def _get_template(self, name: str) -> Optional[np.ndarray]:
        if not name:
            return None
        path = TEMPLATE_DIR / name
        try:
            mtime = path.stat().st_mtime
        except OSError:
            return None
        cached = self._template_cache.get(name)
        if cached is not None and cached[0] == mtime:
            return cached[1]
        try:
            image = vision.imread_unicode(path)
        except Exception:
            return None
        self._template_cache[name] = (mtime, image)
        return image

    def _next_click_time(self, rule: Rule) -> float:
        base = max(0.02, rule.click_interval / 1000.0)
        extra = random.uniform(0.0, max(0, rule.click_interval_jitter) / 1000.0)
        return time.monotonic() + base + extra

    def _click_target(self, hwnd: int, rule: Rule, x: int, y: int) -> bool:
        if self._stop_event.is_set():
            return False
        if abs(self._coord_scale - 1.0) > 1e-6:
            x = int(round(x * self._coord_scale))
            y = int(round(y * self._coord_scale))
        jitter = max(0, rule.click_jitter)
        if jitter:
            x += random.randint(-jitter, jitter)
            y += random.randint(-jitter, jitter)
        cw, ch = winapi.input_size(hwnd)
        if cw <= 0 or ch <= 0:
            return False
        x = min(max(0, int(x)), cw - 1)
        y = min(max(0, int(y)), ch - 1)
        try:
            if self._click_mode == "foreground":
                ok = winapi.send_click_foreground(
                    hwnd,
                    x,
                    y,
                    rule.click_button,
                    self._restore_cursor,
                    self._restore_focus,
                )
            else:
                ok = winapi.post_click(hwnd, x, y, rule.click_button)
        except Exception:
            ok = False
        if ok:
            self._clicks += 1
            if hwnd == self._hwnd:
                self.sig_click.emit(rule.id, x, y)
        else:
            self._log_limited("click-fail", tr("点击发送失败，目标窗口可能已失效"), 5.0)
        return ok

    def _recognize(self, cap: CaptureManager, hwnd: int, rule: Rule, state: _RuleState) -> None:
        self._recog_stamps.append(time.monotonic())
        template = self._get_template(rule.template)
        if template is None:
            state.matches = []
            self._log_limited(
                f"tpl:{rule.id}",
                tr("规则「{0}」缺少可用模板图片，已跳过", rule.name),
                6.0,
            )
            return

        cw, ch = winapi.input_size(hwnd)
        if cw <= 0 or ch <= 0:
            return
        rx, ry, rw, rh = rule.region.to_tuple()
        if rw <= 0 or rh <= 0:
            rx, ry, rw, rh = 0, 0, cw, ch
        x0 = min(max(0, rx), cw)
        y0 = min(max(0, ry), ch)
        x1 = min(max(x0, rx + rw), cw)
        y1 = min(max(y0, ry + rh), ch)
        if x1 <= x0 or y1 <= y0:
            state.matches = []
            return

        try:
            frame = cap.capture(hwnd, (x0, y0, x1 - x0, y1 - y0))
        except CaptureError as exc:
            state.matches = []
            self._log_limited("capture", tr("截图失败：{0}", exc), 3.0)
            return
        except Exception as exc:
            state.matches = []
            self._log_limited("capture", tr("截图异常：{0}", exc), 3.0)
            return

        matches = vision.match_template(frame, template, rule.threshold, rule.grayscale)
        for match in matches:
            match.x += x0
            match.y += y0
        state.matches = matches
        state.match_time = time.monotonic()
        state.remaining = rule.max_clicks if rule.max_clicks > 0 else -1
        state.index = 0
        if hwnd == self._hwnd:
            self.sig_detection.emit(rule.id, [m.as_dict() for m in matches])

    # ------------------------------------------------------------------ loop
    def _run(self) -> None:
        hwnd = self._hwnd
        capture = CaptureManager(self._capture_backend)
        per_window = {h: {} for h in self._targets}
        last_stats = time.monotonic()
        self.sig_state.emit(True)
        self.sig_log.emit(tr("开始挂机：{0}", self._title))

        try:
            while not self._stop_event.is_set():
                now = time.monotonic()
                for hwnd, pid in list(self._targets.items()):
                    if not pid or winapi.window_pid(hwnd) != pid:
                        self._targets.pop(hwnd)
                        self.sig_log.emit(tr("[{0}] 目标窗口已关闭", f"{hwnd:X}"))
                        continue
                    states = per_window[hwnd]
                    minimized = winapi.is_minimized(hwnd)
                    now = time.monotonic()
                    rules = self._snapshot()
                    active_ids: set[str] = set()
                    for rule in rules:
                        if self._stop_event.is_set():
                            break
                        if minimized and (
                            self._click_mode == "foreground" or rule.type.startswith("template")
                        ):
                            states.pop(rule.id, None)
                            continue
                        if not rule.enabled:
                            continue
                        active_ids.add(rule.id)
                        state = states.get(rule.id)
                        if state is None:
                            state = _RuleState()
                            states[rule.id] = state

                        if rule.type in ("template_click", "template_watch"):
                            if now >= state.next_recog:
                                self._recognize(capture, hwnd, rule, state)
                                state.next_recog = now + max(0.05, rule.recog_interval / 1000.0)
                            if rule.type == "template_click" and state.matches:
                                fresh = max(0.6, rule.recog_interval / 1000.0 * 1.5)
                                if now - state.match_time <= fresh and state.remaining != 0:
                                    if now >= state.next_click:
                                        match = (
                                            state.matches[state.index % len(state.matches)]
                                            if rule.click_all
                                            else state.matches[0]
                                        )
                                        if rule.click_all:
                                            state.index += 1
                                        self._click_target(
                                            hwnd,
                                            rule,
                                            int(match.cx) + rule.offset_x,
                                            int(match.cy) + rule.offset_y,
                                        )
                                        if state.remaining > 0:
                                            state.remaining -= 1
                                        state.next_click = self._next_click_time(rule)

                        elif rule.type == "area_click":
                            if now >= state.next_click:
                                region = rule.region
                                if region.w > 0 and region.h > 0:
                                    x = region.x + random.randint(0, region.w - 1)
                                    y = region.y + random.randint(0, region.h - 1)
                                else:
                                    cw, ch = winapi.input_size(hwnd)
                                    x = random.randint(0, max(0, cw - 1))
                                    y = random.randint(0, max(0, ch - 1))
                                self._click_target(hwnd, rule, x, y)
                                state.next_click = self._next_click_time(rule)

                        elif rule.type == "point_click":
                            if now >= state.next_click:
                                self._click_target(hwnd, rule, rule.point_x, rule.point_y)
                                state.next_click = self._next_click_time(rule)

                    for rule_id in list(states):
                        if rule_id not in active_ids:
                            states.pop(rule_id, None)

                if not self._targets:
                    break
                if now - last_stats >= 0.5:
                    cutoff = now - 2.0
                    while self._recog_stamps and self._recog_stamps[0] < cutoff:
                        self._recog_stamps.popleft()
                    rate = len(self._recog_stamps) / 2.0
                    self.sig_stats.emit(self._clicks, rate)
                    last_stats = now

                time.sleep(0.008)
        except Exception as exc:
            self.sig_log.emit(str(exc))
        finally:
            self.sig_state.emit(False)
            self.sig_log.emit(tr("挂机已停止，共点击 {0} 次", self._clicks))
            with self._state_lock:
                if self._thread is threading.current_thread():
                    self._thread = None
