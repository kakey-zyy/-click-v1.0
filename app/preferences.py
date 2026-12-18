from __future__ import annotations

import json

from .config import DATA_DIR

FILE = DATA_DIR / "appearance.json"
LANGUAGES = {
    "zh": "简体中文",
    "en": "English",
    "ja": "日本語",
    "de": "Deutsch",
    "fr": "Français",
    "es": "Español",
    "ru": "Русский",
}


def load():
    try:
        prefs = json.loads(FILE.read_text("utf8"))
        if isinstance(prefs, dict):
            return prefs
    except (OSError, ValueError):
        pass
    return {}


def save(**values):
    prefs = load()
    prefs.update(values)
    tmp = FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(prefs, ensure_ascii=False, indent=2), "utf8")
    tmp.replace(FILE)
