"""Cooperative pausing and one-node stepping shared by independent targets."""

from __future__ import annotations
import threading
import time


class RunControl:
    def __init__(self, notify, paused=False):
        self.lock = threading.Condition()
        self.notify = notify
        self.paused = paused
        self.sequence = 0
        self.finished_step = {}
        self.stepping = set()
        self.frozen = {}
        self.offsets = {}

    def _state(self, paused):
        if self.paused != paused:
            self.paused = paused
            self.notify(paused)
        self.lock.notify_all()

    def pause(self):
        with self.lock:
            self._state(True)

    def resume(self):
        with self.lock:
            self.stepping.clear()
            self._state(False)

    def step(self):
        with self.lock:
            self.sequence += 1
            self._state(True)

    def wake(self):
        with self.lock:
            self.lock.notify_all()

    def now(self, index):
        with self.lock:
            return self.frozen.get(index, time.monotonic()) - self.offsets.get(index, 0.0)

    def _wait(self, rt, at_node):
        index = rt.target.index
        while self.paused and not rt.stopped():
            if self.finished_step.get(index, 0) < self.sequence:
                if at_node:
                    self.finished_step[index] = self.sequence
                    self.stepping.add(index)
                break
            if not at_node and index in self.stepping:
                break
            self.frozen.setdefault(index, time.monotonic())
            self.lock.wait(0.1)
        if index in self.frozen:
            self.offsets[index] = self.offsets.get(index, 0.0) + time.monotonic() - self.frozen.pop(index)
        return not rt.stopped()

    def before(self, rt, breakpoint=False):
        with self.lock:
            index = rt.target.index
            self.stepping.discard(index)
            if not self.paused:
                self.finished_step[index] = self.sequence
            if breakpoint:
                self._state(True)
            return self._wait(rt, True)

    def sleep(self, rt, seconds):
        index = rt.target.index
        end = self.now(index) + seconds
        with self.lock:
            while self._wait(rt, False):
                delay = end - self.now(index)
                if delay <= 0:
                    return True
                self.lock.wait(min(0.1, delay))
        return False
