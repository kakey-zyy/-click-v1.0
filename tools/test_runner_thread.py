"""Threaded flow-runner smoke test against any available window (no clicks)."""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtCore import QCoreApplication  # noqa: E402

from app import winapi  # noqa: E402
from app.automation.flow import Flow  # noqa: E402
from app.automation.runner import FlowRunner  # noqa: E402
from app.automation.sink import SingleSink, RuntimeTarget  # noqa: E402


def main() -> None:
    windows = [w for w in winapi.list_windows() if winapi.is_window(w.hwnd)]
    if not windows:
        print("no windows available, skipped")
        return
    hwnd = windows[0].hwnd
    flow = Flow(name="smoke")
    start = flow.ensure_start()
    log = flow.add_node("log", 300, 60)
    wait = flow.add_node("wait", 600, 60)
    stop = flow.add_node("stop", 900, 60)
    assert start and log and wait and stop
    log.params["message"] = "runner smoke"
    wait.params["ms"] = 30
    flow.set_edge(start.id, "out", log.id)
    flow.set_edge(log.id, "out", wait.id)
    flow.set_edge(wait.id, "out", stop.id)

    app = QCoreApplication([])
    runner = FlowRunner()
    logs: list[str] = []
    done = []
    runner.sig_log.connect(logs.append)
    runner.sig_finished.connect(done.append)
    target = RuntimeTarget(SingleSink(hwnd, "background"), hwnd, "printwindow")
    assert runner.start(flow, target, 1.0)
    deadline = time.time() + 5
    while time.time() < deadline and not done:
        app.processEvents()
        time.sleep(0.01)
    runner.stop()
    assert done, "runner did not finish"
    assert any("runner smoke" in line for line in logs), logs
    print("threaded runner passed:", done[0])


if __name__ == "__main__":
    main()
