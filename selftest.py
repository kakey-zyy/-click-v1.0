"""Headless checks for the core modules. Usage: .venv\\Scripts\\python.exe selftest.py"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))

from app import vision, winapi  # noqa: E402
from app.models import AppConfig, Rect, Rule  # noqa: E402


def test_vision() -> None:
    frame = np.full((240, 320, 3), 25, dtype=np.uint8)
    template = np.full((30, 40, 3), 10, dtype=np.uint8)
    template[4:26, 6:34] = (20, 200, 180)
    template[10:20, 12:28] = (240, 30, 30)
    frame[101:131, 151:191] = template

    matches = vision.match_template(frame, template, threshold=0.9, grayscale=True)
    assert matches, "no match found"
    best = matches[0]
    assert abs(best.x - 151) <= 1 and abs(best.y - 101) <= 1, best
    print(f"[ok] vision match at ({best.x}, {best.y}) score={best.score:.3f}")

    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp) / "测试图片.png"
        vision.imwrite_unicode(path, frame)
        loaded = vision.imread_unicode(path)
        assert loaded.shape == frame.shape
        print("[ok] unicode image read/write")


def test_models() -> None:
    config = AppConfig()
    config.rules = [
        Rule(name="测试规则", region=Rect(10, 20, 300, 200), template="a.png", threshold=0.9),
        Rule(name="区域点击", type="area_click", region=Rect(1, 2, 3, 4)),
    ]
    config.restore_cursor = False
    config.restore_focus = False
    config.coord_scale = 67
    restored = AppConfig.from_dict(config.to_dict())
    assert len(restored.rules) == 2
    assert restored.rules[0].region.to_tuple() == (10, 20, 300, 200)
    assert abs(restored.rules[0].threshold - 0.9) < 1e-9
    assert restored.rules[1].type == "area_click"
    assert restored.restore_cursor is False and restored.restore_focus is False
    assert restored.coord_scale == 67
    print("[ok] config serialization")


def test_click_scaling() -> None:
    from app import winapi
    from app.engine import Engine

    captured = []
    original_post = winapi.post_click
    original_size = winapi.get_client_size
    try:
        def fake_post(hwnd, x, y, button="left"):
            captured.append((int(hwnd), int(x), int(y), button))
            return True

        winapi.post_click = fake_post
        winapi.get_client_size = lambda _hwnd: (2000, 2000)
        engine = Engine()
        engine._coord_scale = 0.5
        engine._click_target(123, Rule(click_jitter=0, click_button="left"), 400, 300)
    finally:
        winapi.post_click = original_post
        winapi.get_client_size = original_size

    assert captured == [(123, 200, 150, "left")], captured
    print("[ok] click coordinate scaling")


def test_winapi() -> None:
    windows = winapi.list_windows()
    print(f"[ok] window enumeration: {len(windows)} windows")
    assert winapi.get_client_size(0) == (0, 0)


if __name__ == "__main__":
    test_vision()
    test_models()
    test_click_scaling()
    test_winapi()
    print("all checks passed")
