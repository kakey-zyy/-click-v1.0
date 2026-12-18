from __future__ import annotations

import uuid
from dataclasses import dataclass, field, fields
from typing import Any

from app.i18n import tr


@dataclass
class Rect:
    x: int = 0
    y: int = 0
    w: int = 0
    h: int = 0

    def is_empty(self) -> bool:
        return self.w <= 0 or self.h <= 0

    def to_tuple(self) -> tuple[int, int, int, int]:
        return self.x, self.y, self.w, self.h

    @classmethod
    def from_any(cls, value: Any) -> "Rect":
        if isinstance(value, Rect):
            return Rect(value.x, value.y, value.w, value.h)
        if isinstance(value, dict):
            return Rect(
                int(value.get("x", 0)),
                int(value.get("y", 0)),
                int(value.get("w", 0)),
                int(value.get("h", 0)),
            )
        if isinstance(value, (list, tuple)) and len(value) == 4:
            return Rect(*(int(v) for v in value))
        return cls()


def _new_id() -> str:
    return uuid.uuid4().hex[:10]


@dataclass
class Rule:
    id: str = field(default_factory=_new_id)
    name: str = "新规则"
    enabled: bool = True
    type: str = "template_click"

    # 搜索 / 点击区域（客户端坐标）
    region: Rect = field(default_factory=Rect)

    # 图像匹配
    template: str = ""
    threshold: float = 0.85
    grayscale: bool = True

    # 点击行为
    click_button: str = "left"
    offset_x: int = 0
    offset_y: int = 0
    click_jitter: int = 0
    click_interval: int = 200
    click_interval_jitter: int = 0
    max_clicks: int = 0
    click_all: bool = False

    # 识别频率
    recog_interval: int = 300

    # 定点点击坐标（客户端坐标）
    point_x: int = 0
    point_y: int = 0

    def is_template_type(self) -> bool:
        return self.type in ("template_click", "template_watch")

    def description(self) -> str:
        from .config import RULE_TYPES

        labels = RULE_TYPES.get(self.type)
        return tr(labels[1]) if labels else self.type

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Rule":
        allowed = {f.name for f in fields(cls)}
        values: dict[str, Any] = {}
        for key, value in data.items():
            if key not in allowed:
                continue
            if key == "region":
                values[key] = Rect.from_any(value)
            elif key == "threshold":
                try:
                    values[key] = min(0.999, max(0.1, float(value)))
                except (TypeError, ValueError):
                    values[key] = 0.85
            elif key in ("enabled", "grayscale", "click_all"):
                values[key] = bool(value)
            elif key in (
                "offset_x",
                "offset_y",
                "click_jitter",
                "click_interval",
                "click_interval_jitter",
                "max_clicks",
                "recog_interval",
                "point_x",
                "point_y",
            ):
                try:
                    values[key] = int(value)
                except (TypeError, ValueError):
                    pass
            else:
                values[key] = value
        rule = cls(**values)
        if not rule.id:
            rule.id = _new_id()
        if rule.click_button not in ("left", "right", "middle"):
            rule.click_button = "left"
        if rule.type not in ("template_click", "template_watch", "area_click", "point_click"):
            rule.type = "template_click"
        return rule


@dataclass
class AppConfig:
    rules: list[Rule] = field(default_factory=list)
    window_title: str = ""
    capture_backend: str = "printwindow"
    click_mode: str = "background"
    hotkey_start: str = "f8"
    hotkey_stop: str = "f9"
    preview_interval: int = 300
    preview_enabled: bool = True
    restore_cursor: bool = True
    restore_focus: bool = True
    coord_scale: int = 100

    def to_dict(self) -> dict[str, Any]:
        return {
            "rules": [_rule_to_dict(r) for r in self.rules],
            "window_title": self.window_title,
            "capture_backend": self.capture_backend,
            "click_mode": self.click_mode,
            "hotkey_start": self.hotkey_start,
            "hotkey_stop": self.hotkey_stop,
            "preview_interval": self.preview_interval,
            "preview_enabled": self.preview_enabled,
            "restore_cursor": self.restore_cursor,
            "restore_focus": self.restore_focus,
            "coord_scale": self.coord_scale,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "AppConfig":
        rules = [Rule.from_dict(item) for item in data.get("rules", []) if isinstance(item, dict)]
        config = cls(rules=rules)
        if isinstance(data.get("window_title"), str):
            config.window_title = data["window_title"]
        if data.get("capture_backend") in ("printwindow", "screen"):
            config.capture_backend = data["capture_backend"]
        if data.get("click_mode") in ("background", "foreground"):
            config.click_mode = data["click_mode"]
        if isinstance(data.get("hotkey_start"), str):
            config.hotkey_start = data["hotkey_start"]
        if isinstance(data.get("hotkey_stop"), str):
            config.hotkey_stop = data["hotkey_stop"]
        try:
            config.preview_interval = min(2000, max(80, int(data.get("preview_interval", 300))))
        except (TypeError, ValueError):
            config.preview_interval = 300
        config.preview_enabled = bool(data.get("preview_enabled", True))
        config.restore_cursor = bool(data.get("restore_cursor", True))
        config.restore_focus = bool(data.get("restore_focus", True))
        try:
            config.coord_scale = min(400, max(10, int(data.get("coord_scale", 100))))
        except (TypeError, ValueError):
            config.coord_scale = 100
        return config


def _rule_to_dict(rule: Rule) -> dict[str, Any]:
    data = {
        "id": rule.id,
        "name": rule.name,
        "enabled": rule.enabled,
        "type": rule.type,
        "region": rule.region.to_tuple(),
        "template": rule.template,
        "threshold": rule.threshold,
        "grayscale": rule.grayscale,
        "click_button": rule.click_button,
        "offset_x": rule.offset_x,
        "offset_y": rule.offset_y,
        "click_jitter": rule.click_jitter,
        "click_interval": rule.click_interval,
        "click_interval_jitter": rule.click_interval_jitter,
        "max_clicks": rule.max_clicks,
        "click_all": rule.click_all,
        "recog_interval": rule.recog_interval,
        "point_x": rule.point_x,
        "point_y": rule.point_y,
    }
    return data
