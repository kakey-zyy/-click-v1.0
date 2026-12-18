"""Windows integration checks. Messages go only to test-owned native windows."""

from __future__ import annotations

import ctypes
import os
import threading
import time
import unittest
from ctypes import wintypes as wt
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication

from app import winapi
from app.automation.runner import FlowRunner
from app.automation.sink import RuntimeTarget, SyncSink
from app.automation.sync_engine import SyncEngine
from app.engine import Engine
from app.keycodes import blocked_codes
from app.models import Rule
from app.scripting.convert import flow_to_script, script_to_flow
from app.scripting.interpreter import ScriptRunner
from app.scripting.parser import parse_script
from app.ui.macro_page import MacroPlayer
from app.workspace import Macro, MacroAction

u = ctypes.WinDLL("user32", use_last_error=True)
u.CreateWindowExW.argtypes = [
    wt.DWORD,
    wt.LPCWSTR,
    wt.LPCWSTR,
    wt.DWORD,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    wt.HWND,
    wt.HMENU,
    wt.HINSTANCE,
    wt.LPVOID,
]
u.CreateWindowExW.restype = wt.HWND
u.DestroyWindow.argtypes = [wt.HWND]
u.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
u.PeekMessageW.argtypes = [ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT, wt.UINT]


def create_window(w, h):
    hwnd = u.CreateWindowExW(
        0x08000080, "STATIC", "Clicker test", 0x80000000, -5000, -5000, w, h, None, None, None, None
    )
    if not hwnd:
        raise ctypes.WinError(ctypes.get_last_error())
    assert winapi.window_pid(hwnd) == os.getpid()
    return hwnd


def read(hwnd):
    message = wt.MSG()
    result = []
    while u.PeekMessageW(ctypes.byref(message), hwnd, 0x100, 0x20E, 1):
        result.append((message.message, message.wParam, message.lParam))
    return result


def wait_until(predicate, timeout=3):
    end = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() >= end:
            raise AssertionError("Timed out")
        time.sleep(0.005)


class NativeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def setUp(self):
        self.focus = winapi.get_foreground_window()
        self.master = create_window(800, 600)
        self.a = create_window(400, 300)
        self.b = create_window(800, 600)
        self.targets = [self.a, self.b]
        for h in [self.master, *self.targets]:
            self.addCleanup(u.DestroyWindow, h)
        u.ShowWindow(self.b, 7)  # SW_SHOWMINNOACTIVE
        self.assertTrue(winapi.is_minimized(self.b))
        self.assertEqual(self.focus, winapi.get_foreground_window())
        for name in (
            "force_foreground",
            "restore_window",
            "set_foreground",
            "set_cursor_pos",
            "send_click_foreground",
        ):
            mock = patch.object(winapi, name, side_effect=AssertionError(name))
            called = mock.start()
            self.addCleanup(mock.stop)
            self.addCleanup(called.assert_not_called)

    def tearDown(self):
        self.assertTrue(winapi.is_minimized(self.b))
        self.assertEqual(winapi.get_foreground_window(), self.focus)
        self.assertEqual(read(self.master), [])

    def target(self):
        return RuntimeTarget(SyncSink(self.targets), self.a, extra_hwnds=self.targets)

    def test_preview_is_dry(self):
        flow = script_to_flow(
            'wait 60000\nclick 20 30\nkey b\ntype "secret"\nmove 2 5\ndrag 3 6 18 23 5000 right\nwheel 10 20 -3'
        )
        runner = FlowRunner()
        with patch.object(winapi, "post_click", side_effect=AssertionError) as click:
            self.assertTrue(runner.start(flow, self.target(), preview=True))
            wait_until(lambda: not runner.is_running(), 1)
            click.assert_not_called()
        for h in self.targets:
            self.assertEqual(read(h), [])

    def test_text_cancellation(self):
        from app.automation import keys

        event = threading.Event()
        messages = []

        def post(hwnd, msg, code, lp):
            messages.append(code)
            event.set()
            return 1

        with patch.object(keys.user32, "PostMessageW", side_effect=post):
            self.assertFalse(keys.post_text(self.a, "🙂" + "x" * 8192, event))
        self.assertEqual(messages, [0xD83D, 0xDE42])
        self.assertFalse(keys.post_text(self.a, "x", event))
        self.assertTrue(keys.post_text(self.b, "测\r\n试"))
        self.assertEqual([chr(w) for msg, w, _ in read(self.b) if msg == 258], ["测", "\r", "试"])
        self.assertEqual(read(self.a), [])

    def test_area_scale(self):
        from app.automation.runtime import Runtime
        from app.automation.sink import SingleSink

        rt = Runtime(RuntimeTarget(SingleSink(self.a), self.a), coord_scale=0.5)
        self.assertTrue(rt.area_click(dict(x=600, y=400, w=2, h=2)))
        rt.coord_scale = 2
        self.assertTrue(rt.area_click(dict(x=199, y=149, w=30, h=20)))
        self.assertFalse(rt.area_click(dict(x=201, y=150, w=30, h=20)))
        rt.set_match((130, 60))
        self.assertTrue(rt.click_match(5, -3))
        pts = [(lp & 0xFFFF, (lp >> 16) & 0xFFFF) for m, _, lp in read(self.a) if m == 513]
        self.assertEqual(pts[0], (300, 200))
        self.assertTrue(398 <= pts[1][0] <= 399 and 298 <= pts[1][1] <= 299)
        self.assertEqual(pts[2], (140, 54))

    def test_pointer_workflow(self):
        flow = script_to_flow("move 20 20\ndrag 10 20 250 155 40 left\nwheel 55 41 -2")
        r = FlowRunner()
        self.assertTrue(r.start(flow, self.target()))
        wait_until(lambda: not r.is_running())
        for h in self.targets:
            messages = read(h)
            self.assertEqual([m for m, _, _ in messages if m != 0x200], [0x201, 0x202, 0x20A])
            self.assertEqual(messages[-2][2] & 0xFFFFFFFF, winapi._make_lparam(250, 155))
            self.assertEqual(messages[-1][1] & 0xFFFFFFFF, (-240 & 65535) << 16)

    def test_cancel_drag_releases(self):
        flow = script_to_flow("drag 5 7 300 250 5000 right")
        r = FlowRunner()
        self.assertTrue(r.start(flow, self.target()))
        messages = {h: [] for h in self.targets}

        def pressed():
            for h in self.targets:
                messages[h].extend(read(h))
            return all(any(m == 0x204 for m, _, _ in row) for row in messages.values())

        wait_until(pressed)
        r.stop()
        for h in self.targets:
            self.assertEqual([m for m, _, _ in read(h) if m == 0x205], [0x205])

    def test_slots(self):
        default = script_to_flow("key a")
        custom = script_to_flow("key b")
        r = FlowRunner()
        self.assertTrue(r.start(default, self.target(), slots={self.b: (custom, 140)}))
        time.sleep(0.075)
        self.assertFalse(read(self.b))
        wait_until(lambda: not r.is_running())
        self.assertEqual([k for m, k, _ in read(self.a) if m == 0x100], [65])
        self.assertEqual([k for m, k, _ in read(self.b) if m == 0x100], [66])

    def test_breakpoint_and_step(self):
        flow = script_to_flow("key a\nkey b\nkey c")
        flow.nodes[2].breakpoint = True
        r = FlowRunner()
        self.assertTrue(r.start(flow, self.target()))
        wait_until(lambda: r.control.paused)
        time.sleep(0.09)
        for h in self.targets:
            self.assertEqual([k for m, k, _ in read(h) if m == 0x100], [65])
        r.control.step()
        time.sleep(0.12)
        for h in self.targets:
            self.assertEqual([k for m, k, _ in read(h) if m == 0x100], [66])
        self.assertTrue(r.is_running())
        r.control.resume()
        wait_until(lambda: not r.is_running())
        for h in self.targets:
            self.assertEqual([k for m, k, _ in read(h) if m == 0x100], [67])

    def test_pause_and_stop(self):
        r = FlowRunner()
        self.assertTrue(r.start(script_to_flow("wait 250\nkey c"), self.target()))
        time.sleep(0.05)
        r.control.pause()
        time.sleep(0.3)
        for h in self.targets:
            self.assertEqual(read(h), [])
        self.assertTrue(r.is_running())
        r.stop()
        self.assertFalse(r.is_running())

    def test_pause_sync(self):
        eng = SyncEngine()
        eng._own_pid = -1
        eng.set_config(dict(hwnds=self.targets, master_hwnd=self.master, only_master=True))
        with patch.object(winapi, "get_foreground_window", return_value=self.master):
            eng._running = True
            eng._worker = threading.Thread(target=eng._worker_loop, daemon=True)
            eng._worker.start()
            try:

                def key(vk, down=True):
                    eng._route("key", vk, down, (vk, False, 0, False, False))

                key(65)
                wait_until(lambda: len(eng._held) == 2)
                eng.toggle_pause()
                wait_until(lambda: not eng._held)
                key(66)
                key(66, False)
                eng.toggle_pause()
                key(67)
                key(67, False)
                wait_until(lambda: eng._sent >= 6)
                for hwnd in self.targets:
                    self.assertEqual(
                        [(m, k) for m, k, _ in read(hwnd)], [(256, 65), (257, 65), (256, 67), (257, 67)]
                    )
            finally:
                eng.stop()

    def test_background_sync(self):
        eng = SyncEngine()
        # Simulate a foreign source and two followers. No global hooks used here.
        eng._own_pid = -1
        eng.set_config(
            dict(
                hwnds=[self.master, self.a, self.a, self.b],
                master_hwnd=self.master,
                only_master=True,
                mode="physical",
                _block_vks=blocked_codes("ctrl,mouse4,f12"),
            )
        )
        self.assertEqual(eng.config()["hwnds"], tuple(self.targets))
        self.assertEqual(eng.config()["mode"], "message")
        origin = winapi.client_to_screen(self.master, 200, 300)
        with patch.object(winapi, "get_foreground_window", return_value=self.master) as fg:
            eng._running = True
            eng._worker = threading.Thread(target=eng._worker_loop, daemon=True)
            eng._worker.start()
            try:
                for vk in (162, 163, 123, 65):
                    for down in (True, False):
                        eng._route("key", vk, down, (vk, False, 0, False, False))
                for code, msg in ((1, 0x201), (5, 0x20B), (6, 0x20B)):
                    for down in (True, False):
                        eng._route("button", code, down, (*origin, msg + int(not down), 0))
                eng._route("wheel", 0x201, False, (*origin, 0x20A, 120))
                eng._route("key", 0xA5, True, (0xA5, True, 0x38, True, False))
                wait_until(lambda: eng._sent == 16)
                fg.return_value = self.a
                wait_until(lambda: not eng._held)
                for hwnd in self.targets:
                    events = read(hwnd)
                    self.assertEqual(
                        [m[0] for m in events], [256, 257, 513, 514, 523, 524, 522, 260, 261], events
                    )
                    self.assertEqual(events[0][1], 65)
                    self.assertTrue(events[-1][2] & (1 << 24))
                    self.assertEqual(events[4][1] >> 16, 2)
                    if hwnd == self.a:
                        self.assertEqual(events[2][2], (150 << 16) | 100)
                self.assertFalse(eng._source(eng.config()))
                fg.return_value = self.master
                eng._route("key", 66, True, (66, False, 0, False, False))
                wait_until(lambda: len(eng._held) == 2)
            finally:
                eng.stop()
            for hwnd in self.targets:
                self.assertEqual([e[:2] for e in read(hwnd)], [(256, 66), (257, 66)])
            self.assertEqual(eng._drops, 0)

    def test_filters(self):
        from app.automation import sync_engine as sync

        eng = SyncEngine()
        eng._own_pid = -1
        eng._running = True
        cfg = dict(
            hwnds=self.targets,
            master_hwnd=self.master,
            only_master=True,
            _block_vks=blocked_codes("ctrl,alt,win,f12,numenter,mouse5,wheelup"),
        )
        eng.set_config(cfg)
        eng.set_shortcuts([(0, 120), (2, 83)])
        with (
            patch.object(winapi, "get_foreground_window", return_value=self.master) as fg,
            patch.object(sync.user32, "CallNextHookEx", return_value=0),
            patch.object(sync.keys, "async_key_down", return_value=False),
        ):

            def simulate(vk, ext=0, down=True):
                info = sync._KBDLLHOOKSTRUCT(vk, 0, ext, 0, 0)
                return eng._on_key(0, 256 if down else 257, ctypes.addressof(info))

            for vk in (162, 163, 164, 165, 91, 92, 123, 120):
                self.assertEqual(simulate(vk), 0)
            simulate(13, 1)
            self.assertFalse(eng._queue)
            simulate(13)
            simulate(83)
            self.assertEqual([e[3] for e in eng._queue], [13, 83])
            eng.set_config(dict(cfg, block_local=True))
            self.assertEqual(simulate(162), 1)
            self.assertEqual(simulate(162, down=False), 1)
            self.assertEqual(simulate(120), 0)
            fg.return_value = self.a
            self.assertEqual(simulate(162), 0)
            self.assertEqual(eng._drops, 0)
        eng.stop()

    def test_independent_matches(self):
        import numpy as np

        from app.automation.runtime import Runtime

        rng = np.random.default_rng(1)
        template = rng.integers(0, 256, size=(12, 12, 3), dtype=np.uint8)

        class Capture:
            def capture(inner, h, region):
                frame = np.zeros((300, 400, 3), np.uint8)
                if h == self.a:
                    frame[10:22, 30:42] = template
                return frame

        # Use two non-minimized test windows for detection.
        c = create_window(400, 300)
        self.addCleanup(u.DestroyWindow, c)
        self.targets = [self.a, c]
        with (
            patch.object(Runtime, "_template", return_value=template),
            patch.object(Runtime, "_capture_manager", return_value=Capture()),
        ):
            runner = ScriptRunner()
            script = 'if find "test.png" 0.9 {\n click_match\n} else {\n key b\n}'
            self.assertTrue(runner.start_script(script, self.target()))
            self.assertTrue(runner.wait(3000))
            self.assertIn((513, 1, (16 << 16) + 36), read(self.a))
            self.assertEqual([ev[:2] for ev in read(c)], [(256, 66), (257, 66)])

    def test_script(self):
        runner = ScriptRunner()
        program = (
            'random $n 9 9\nset $x = $width / 2\nclick $x $n\nkey f10\ntype "$window_index/$window_count"'
        )
        self.assertTrue(runner.start_script(program, self.target()))
        self.assertTrue(runner.wait(3000))
        for i, h in enumerate(self.targets, 1):
            events = read(h)
            self.assertIn((256, 121), [e[:2] for e in events])
            self.assertEqual("".join(chr(e[1]) for e in events if e[0] == 258), f"{i}/2")
            pt = next(e[2] for e in events if e[0] == 513)
            self.assertEqual(pt, (9 << 16) + (200 if h == self.a else 400))

    def test_flow(self):
        script = 'random $n 1 1\nwait_find "missing.png" 35 30 0.9\nif found {\n key a\n} else {\n key b\n}'
        flow = script_to_flow(script)
        exported = flow_to_script(flow)
        parse_script(exported)
        runner = FlowRunner()
        self.assertTrue(runner.start(flow, self.target()))
        wait_until(lambda: not runner.is_running())
        for h in self.targets:
            self.assertEqual([e[:2] for e in read(h)], [(256, 66), (257, 66)])

    def test_macro_cancel(self):
        runner = MacroPlayer()
        macro = Macro(actions=[MacroAction(type="hold", params={"combo": "ctrl+f3", "ms": 60000})])
        self.assertTrue(runner.start_macro(macro, self.target(), 1, False))
        time.sleep(0.12)
        t = time.monotonic()
        runner.stop()
        self.assertLess(time.monotonic() - t, 0.8)
        self.assertFalse(runner.isRunning())
        for h in self.targets:
            self.assertEqual([e[:2] for e in read(h)], [(256, 17), (256, 114), (257, 114), (257, 17)])

    def test_clicker(self):
        engine = Engine()
        rule = Rule(type="point_click", point_x=45, point_y=60, click_jitter=0, click_interval=100)
        self.assertTrue(engine.start(self.a, [rule], "printwindow", "foreground", hwnds=self.targets))
        try:
            wait_until(lambda: engine._clicks >= 4)
        finally:
            engine.stop()
        for h in self.targets:
            clicks = [e for e in read(h) if e[0] == 513]
            self.assertGreaterEqual(len(clicks), 2)
            self.assertEqual(clicks[0][2], (60 << 16) | 45)


if __name__ == "__main__":
    unittest.main(verbosity=2)
