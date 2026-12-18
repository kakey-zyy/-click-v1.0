import os
import sys
import tempfile
from pathlib import Path

if getattr(sys, "frozen", False):
    # PyInstaller 单文件模式：配置放在 exe 旁边，保证重启后仍可读取
    ROOT = Path(sys.executable).resolve().parent
else:
    ROOT = Path(__file__).resolve().parent.parent


def _pick_data_dir() -> Path:
    preferred = Path(os.environ.get("FOXHOLE_CLICKER_DATA") or ROOT / "data")
    try:
        preferred.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryFile(dir=preferred):
            pass
        return preferred
    except Exception:
        fallback = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "FoxholeClicker"
        fallback.mkdir(parents=True, exist_ok=True)
        return fallback


DATA_DIR = _pick_data_dir()
TEMPLATE_DIR = DATA_DIR / "templates"
CONFIG_FILE = DATA_DIR / "config.json"
WORKSPACE_FILE = DATA_DIR / "workspace.json"

for _dir in (DATA_DIR, TEMPLATE_DIR):
    _dir.mkdir(parents=True, exist_ok=True)

# rule type -> (label, short label, color)
RULE_TYPES = {
    "template_click": ("图像匹配 → 点击", "图像点击", "#d9a441"),
    "template_watch": ("图像监控（只识别）", "图像监控", "#5aa9e6"),
    "area_click": ("区域随机点击", "区域点击", "#8f7ae8"),
    "point_click": ("固定坐标点击", "定点点击", "#4cc38a"),
}

CAPTURE_BACKENDS = {
    "printwindow": "后台截图 · PrintWindow",
    "screen": "屏幕截图 · 窗口需可见",
}

CLICK_MODES = {
    "background": "后台点击（不碰鼠标键盘）",
    "foreground": "前台点击（会移动鼠标）",
}

TEMPLATE_SUFFIXES = {".png", ".jpg", ".jpeg", ".bmp"}
