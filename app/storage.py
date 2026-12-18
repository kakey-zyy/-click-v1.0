from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

import numpy as np

from app.i18n import tr

from .config import (
    CONFIG_FILE,
    DATA_DIR,
    TEMPLATE_DIR,
    TEMPLATE_SUFFIXES,
    WORKSPACE_FILE,
)
from .models import AppConfig
from .vision import imwrite_unicode
from .workspace import Workspace

_INVALID_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def load_config() -> AppConfig:
    if not CONFIG_FILE.exists():
        return AppConfig()
    try:
        data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return AppConfig.from_dict(data)
    except Exception:
        pass
    _backup(CONFIG_FILE, "unreadable")
    return AppConfig()


def _backup(path, kind):
    """Never silently replace a legacy or unreadable file with defaults."""
    if not path.exists():
        return
    original = path.read_bytes()
    prefix = path.stem + "." + kind
    for i in range(1000):
        target = path.with_name(prefix + ("-" + str(i) if i else "") + path.suffix)
        if target.is_symlink():
            continue
        try:
            with target.open("xb") as backup:
                backup.write(original)
            return
        except FileExistsError:
            if target.is_file() and target.read_bytes() == original:
                return
    raise OSError(str(path))


def save_config(config: AppConfig) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    temp = CONFIG_FILE.with_name(CONFIG_FILE.name + ".tmp")
    temp.write_text(json.dumps(config.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(CONFIG_FILE)


def load_workspace() -> Workspace:
    if not WORKSPACE_FILE.exists():
        workspace = Workspace()
        workspace.ensure_defaults()
        return workspace
    try:
        data = json.loads(WORKSPACE_FILE.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            workspace = Workspace.from_dict(data)
            if not data.get("workflow_version"):
                workspace._needs_backup = "before-workflows"
            return workspace
    except Exception:
        pass
    workspace = Workspace()
    workspace.ensure_defaults()
    workspace._needs_backup = "unreadable"
    return workspace


def save_workspace(workspace: Workspace) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if getattr(workspace, "_needs_backup", None):
        _backup(WORKSPACE_FILE, workspace._needs_backup)
        workspace._needs_backup = None
    temp = WORKSPACE_FILE.with_name(WORKSPACE_FILE.name + ".tmp")
    temp.write_text(json.dumps(workspace.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(WORKSPACE_FILE)


def sanitize_name(name: str, fallback: str = tr("模板")) -> str:
    cleaned = _INVALID_CHARS.sub("_", (name or "").strip()).strip(" ._")
    cleaned = cleaned[:48]
    return cleaned or fallback


def _unique_path(stem: str, suffix: str, exclude: str | None = None) -> Path:
    suffix = suffix.lower() if suffix else ".png"
    stem = sanitize_name(stem)
    candidate = TEMPLATE_DIR / f"{stem}{suffix}"
    counter = 2
    while candidate.exists() and candidate.name != exclude:
        candidate = TEMPLATE_DIR / f"{stem}_{counter}{suffix}"
        counter += 1
    return candidate


def template_path(filename: str) -> Path:
    if not filename or Path(filename).name != filename or ":" in filename or filename in (".", ".."):
        raise ValueError(filename)
    return TEMPLATE_DIR / filename


def list_templates() -> list[Path]:
    TEMPLATE_DIR.mkdir(parents=True, exist_ok=True)
    files = [
        item for item in TEMPLATE_DIR.iterdir() if item.is_file() and item.suffix.lower() in TEMPLATE_SUFFIXES
    ]
    files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return files


def import_template(source: str | Path, display_name: str | None = None) -> str:
    source = Path(source)
    if not source.exists():
        raise FileNotFoundError(source)
    TEMPLATE_DIR.mkdir(parents=True, exist_ok=True)
    destination = _unique_path(display_name or source.stem, source.suffix)
    shutil.copy2(source, destination)
    return destination.name


def save_template_image(image: np.ndarray, display_name: str = tr("模板")) -> str:
    TEMPLATE_DIR.mkdir(parents=True, exist_ok=True)
    destination = _unique_path(display_name, ".png")
    imwrite_unicode(destination, image)
    return destination.name


def rename_template(filename: str, new_name: str) -> str:
    source = template_path(filename)
    if not source.exists():
        raise FileNotFoundError(source)
    destination = _unique_path(new_name, source.suffix, exclude=source.name)
    source.rename(destination)
    return destination.name


def delete_template(filename: str) -> None:
    path = template_path(filename)
    try:
        path.unlink()
    except FileNotFoundError:
        pass
