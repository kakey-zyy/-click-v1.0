"""Smoke-test the packaged exe: launch, find window, capture it, close it."""

from __future__ import annotations

import ctypes
import subprocess
import sys
import tempfile
import time
from ctypes import wintypes as wt
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import winapi  # noqa: E402
from app.capture import CaptureError, CaptureManager  # noqa: E402
from app.vision import imwrite_unicode  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
EXE = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else ROOT / "dist" / "安可click" / "安可click.exe"
WM_CLOSE = 0x0010


def find_main_window(exclude_hwnds: set[int], exclude_pids: set[int], timeout: float = 25.0) -> int:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        for window in winapi.list_windows():
            if window.title != "安可click":
                continue
            if window.hwnd in exclude_hwnds:
                continue
            if winapi.window_pid(window.hwnd) in exclude_pids:
                continue
            return window.hwnd
        time.sleep(0.4)
    return 0


def main() -> int:
    if not EXE.exists():
        print("exe not found:", EXE)
        return 2
    winapi.set_dpi_awareness()

    existing = {w.hwnd for w in winapi.list_windows() if w.title == "安可click"}
    existing_pids = {winapi.window_pid(hwnd) for hwnd in existing if hwnd}
    if existing:
        print("other app instances already running, avoiding them:", existing, existing_pids)

    print("launching", EXE)
    process = subprocess.Popen([str(EXE)], cwd=str(EXE.parent))
    hwnd = 0
    try:
        hwnd = find_main_window(existing, existing_pids)
        if not hwnd:
            print("main window not found; returncode:", process.poll())
            return 3
        print("window:", hwnd, "client:", winapi.get_client_size(hwnd))
        time.sleep(0.8)

        frame = None
        for backend in ("printwindow", "screen"):
            try:
                frame = CaptureManager(backend).capture(hwnd)
                print(f"captured via {backend}:", frame.shape)
                break
            except CaptureError as exc:
                print(backend, "failed:", exc)
        if frame is not None:
            target = Path(tempfile.gettempdir()) / "foxhole_exe_ui.png"
            imwrite_unicode(target, frame)
            print("screenshot:", target)

        data_dir = EXE.parent / "data"
        theme_file = next((data_dir / "theme").glob("check-*.png"), data_dir / "theme" / "check.png")
        print("data dir exists:", data_dir.exists(), "theme asset:", theme_file.exists())
        assert data_dir.exists(), "runtime data dir was not created next to the exe"
    finally:
        if hwnd:
            user32 = ctypes.windll.user32
            user32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
            user32.PostMessageW(wt.HWND(hwnd), WM_CLOSE, 0, 0)
        try:
            code = process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            print("process did not exit, terminating test process")
            process.kill()
            code = process.wait()

    print("exit code:", code)
    if code != 0:
        print("packaged app exited abnormally")
        return 4
    print("EXE_SMOKE_OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
