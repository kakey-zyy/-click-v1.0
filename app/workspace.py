"""Workspace document: flows, macros, scripts and window-sync settings."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.i18n import tr

from .automation.flow import Flow, new_id


@dataclass
class MacroAction:
    type: str = "key"
    params: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {"type": self.type, "params": self.params}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "MacroAction":
        action_type = str(data.get("type", "key"))
        params = data.get("params")
        return cls(action_type, dict(params) if isinstance(params, dict) else {})

    def describe(self) -> str:
        params = self.params
        if self.type == "key":
            return tr("按键 {0}", params.get("combo", ""))
        if self.type == "hold":
            return tr("长按 {0} {1}ms", params.get("combo", ""), params.get("ms", 500))
        if self.type == "wait":
            return tr("等待 {0}ms", params.get("ms", 500))
        if self.type == "type":
            return tr("输入“{0}”", str(params.get("text", ""))[:18])
        if self.type == "click":
            return tr("点击 ({0}, {1})", params.get("x", 0), params.get("y", 0))
        if self.type == "log":
            return tr("日志 {0}", str(params.get("message", ""))[:18])
        return self.type


@dataclass
class Macro:
    id: str = field(default_factory=new_id)
    name: str = "新宏"
    enabled: bool = True
    trigger: str = ""
    mode: str = "once"  # once | toggle
    interval_ms: int = 500
    cooldown_ms: int = 200
    actions: list[MacroAction] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "enabled": self.enabled,
            "trigger": self.trigger,
            "mode": self.mode,
            "interval_ms": self.interval_ms,
            "cooldown_ms": self.cooldown_ms,
            "actions": [action.to_dict() for action in self.actions],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Macro":
        macro = cls(
            id=str(data.get("id") or new_id()),
            name=str(data.get("name") or tr("新宏")),
            enabled=bool(data.get("enabled", True)),
            trigger=str(data.get("trigger") or ""),
            mode="toggle" if data.get("mode") == "toggle" else "once",
        )
        try:
            macro.interval_ms = min(600000, max(20, int(data.get("interval_ms", 500))))
        except (TypeError, ValueError):
            macro.interval_ms = 500
        try:
            macro.cooldown_ms = min(600000, max(0, int(data.get("cooldown_ms", 200))))
        except (TypeError, ValueError):
            macro.cooldown_ms = 200
        for item in data.get("actions", []) or []:
            if isinstance(item, dict):
                macro.actions.append(MacroAction.from_dict(item))
        return macro

    def summary(self) -> str:
        trigger = self.trigger.upper() if self.trigger else tr("未绑定")
        mode = tr("开关循环") if self.mode == "toggle" else tr("触发一次")
        return tr("{0} · {1} · {2} 步", trigger, mode, len(self.actions))


@dataclass
class ScriptDoc:
    id: str = field(default_factory=new_id)
    name: str = "新脚本"
    text: str = ""
    dirty: str = ""  # graph / script tracks the last edit between view changes

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "name": self.name, "text": self.text, "dirty": self.dirty}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ScriptDoc":
        return cls(
            id=str(data.get("id") or new_id()),
            name=str(data.get("name") or tr("新脚本")),
            text=str(data.get("text") or ""),
            dirty=str(data.get("dirty") or ""),
        )


@dataclass
class SyncConfig:
    """Keyboard / mouse synchronizer settings."""

    # 被控窗口
    hwnds: list[int] = field(default_factory=list)
    titles: list[str] = field(default_factory=list)
    master_hwnd: int = 0
    master_title: str = ""

    # 流程 / 脚本 / 宏 是否广播到被控窗口
    enabled: bool = False

    # 实时同步
    mode: str = "message"  # physical | message
    background_only: bool = True  # 后台静默：只用窗口消息，绝不激活被控窗口
    mouse_move: bool = True
    mouse_left: bool = True
    mouse_right: bool = True
    mouse_middle: bool = True
    mouse_side: bool = True
    block_local: bool = False
    mouse_wheel: bool = True
    relative_move: bool = True  # 相对移动（游戏视角）/ 绝对坐标映射
    keyboard: bool = True
    pause_key: str = "f10"
    block_keys: str = ""  # 屏蔽键，逗号分隔，如 "q,1,2,h"
    only_master: bool = True  # 仅主控窗口聚焦时同步
    pause_on_ui: bool = True  # 本工具窗口在前台时暂停播放
    move_interval_ms: int = 15  # 鼠标移动最小广播间隔
    key_tap_ms: int = 40  # 物理模式按键按住时长
    restore_cursor: bool = True
    restore_focus: bool = True
    debug_verbose: bool = False  # 调试日志包含鼠标移动
    show_thumbs: bool = False
    arrange_cols: int = 3

    def to_dict(self) -> dict[str, Any]:
        return {
            "hwnds": list(self.hwnds),
            "titles": list(self.titles),
            "master_hwnd": self.master_hwnd,
            "master_title": self.master_title,
            "enabled": self.enabled,
            "mode": self.mode,
            "background_only": self.background_only,
            "mouse_move": self.mouse_move,
            "mouse_left": self.mouse_left,
            "mouse_right": self.mouse_right,
            "mouse_middle": self.mouse_middle,
            "mouse_side": self.mouse_side,
            "block_local": self.block_local,
            "mouse_wheel": self.mouse_wheel,
            "relative_move": self.relative_move,
            "keyboard": self.keyboard,
            "pause_key": self.pause_key,
            "block_keys": self.block_keys,
            "only_master": self.only_master,
            "pause_on_ui": self.pause_on_ui,
            "move_interval_ms": self.move_interval_ms,
            "key_tap_ms": self.key_tap_ms,
            "restore_cursor": self.restore_cursor,
            "restore_focus": self.restore_focus,
            "debug_verbose": self.debug_verbose,
            "show_thumbs": self.show_thumbs,
            "arrange_cols": self.arrange_cols,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "SyncConfig":
        config = cls()
        for value in data.get("hwnds", []) or []:
            try:
                config.hwnds.append(int(value))
            except (TypeError, ValueError):
                continue
        for value in data.get("titles", []) or []:
            config.titles.append(str(value))
        try:
            config.master_hwnd = int(data.get("master_hwnd", 0) or 0)
        except (TypeError, ValueError):
            config.master_hwnd = 0
        config.master_title = str(data.get("master_title") or "")
        config.enabled = bool(data.get("enabled", False))
        config.mode = "message"
        config.background_only = True
        config.mouse_side = bool(data.get("mouse_side", True))
        config.block_local = bool(data.get("block_local", bool(data.get("block_keys"))))
        for key in (
            "mouse_move",
            "mouse_left",
            "mouse_right",
            "mouse_middle",
            "mouse_wheel",
            "relative_move",
            "keyboard",
            "only_master",
            "pause_on_ui",
            "restore_cursor",
            "restore_focus",
            "debug_verbose",
            "show_thumbs",
        ):
            setattr(config, key, bool(data.get(key, getattr(config, key))))
        config.pause_key = str(data.get("pause_key") or "f10")
        config.block_keys = str(data.get("block_keys") or "")
        try:
            config.move_interval_ms = min(200, max(5, int(data.get("move_interval_ms", 15))))
        except (TypeError, ValueError):
            config.move_interval_ms = 15
        try:
            config.key_tap_ms = min(1000, max(10, int(data.get("key_tap_ms", 40))))
        except (TypeError, ValueError):
            config.key_tap_ms = 40
        try:
            config.arrange_cols = min(8, max(1, int(data.get("arrange_cols", 3))))
        except (TypeError, ValueError):
            config.arrange_cols = 3
        return config


@dataclass
class Workspace:
    flows: list[Flow] = field(default_factory=list)
    macros: list[Macro] = field(default_factory=list)
    scripts: list[ScriptDoc] = field(default_factory=list)
    sync: SyncConfig = field(default_factory=SyncConfig)
    active_mode: str = "click"
    active_flow_id: str = ""
    active_script_id: str = ""
    workflow_view: str = "flow"
    workflow_version: int = 0

    def flow(self, flow_id: str) -> Flow | None:
        for flow in self.flows:
            if flow.id == flow_id:
                return flow
        return None

    def script(self, script_id: str) -> ScriptDoc | None:
        for script in self.scripts:
            if script.id == script_id:
                return script
        return None

    def macro(self, macro_id: str) -> Macro | None:
        for macro in self.macros:
            if macro.id == macro_id:
                return macro
        return None

    def ensure_defaults(self) -> None:
        from .workflows import migrate

        migrate(self)

    def to_dict(self) -> dict[str, Any]:
        return {
            "flows": [flow.to_dict() for flow in self.flows],
            "macros": [macro.to_dict() for macro in self.macros],
            "scripts": [script.to_dict() for script in self.scripts],
            "sync": self.sync.to_dict(),
            "active_mode": self.active_mode,
            "workflow_version": self.workflow_version,
            "workflow_view": self.workflow_view,
            "active_flow_id": self.active_flow_id,
            "active_script_id": self.active_script_id,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Workspace":
        workspace = cls()
        for item in data.get("flows", []) or []:
            if isinstance(item, dict):
                workspace.flows.append(Flow.from_dict(item))
        for item in data.get("macros", []) or []:
            if isinstance(item, dict):
                workspace.macros.append(Macro.from_dict(item))
        for item in data.get("scripts", []) or []:
            if isinstance(item, dict):
                workspace.scripts.append(ScriptDoc.from_dict(item))
        sync = data.get("sync")
        if isinstance(sync, dict):
            workspace.sync = SyncConfig.from_dict(sync)
        workspace.active_mode = str(data.get("active_mode") or "click")
        workspace.active_flow_id = str(data.get("active_flow_id") or "")
        workspace.active_script_id = str(data.get("active_script_id") or "")
        workspace.workflow_version = 1 if data.get("workflow_version") == 1 else 0
        workspace.workflow_view = "script" if data.get("workflow_view") == "script" else "flow"
        workspace.ensure_defaults()
        return workspace
