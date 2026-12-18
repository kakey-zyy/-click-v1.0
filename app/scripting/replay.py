"""Convert recorded LCA key and pointer actions to a portable local sequence."""

from __future__ import annotations
from app.i18n import tr
from app.keycodes import parse_combo
from .wiring import compact
from .parser import ScriptError


def replay(actions, speed=1, count=1):
    if (
        not isinstance(actions, list)
        or not actions
        or len(actions) > 7000
        or not 0.05 <= float(speed) <= 50
        or not 0 <= int(count) <= 9999
    ):
        raise ValueError(tr("无法识别的工程格式"))
    mods = {}
    held = {}
    clicks = {}
    events = []
    pos = None

    def check(ok):
        if not ok:
            raise ScriptError(tr("不支持的录制动作：{0}", kind), i)

    previous = 0
    for i, row in enumerate(actions, 1):
        kind = row["type"]
        at = round(float(row.get("time", 0)) * 1000 / float(speed))
        check(0 <= previous <= at)
        previous = at
        if "x" in row and "y" in row:
            pos = (round(row["x"]), round(row["y"]))
        if kind == "mouse_move":
            check(pos is not None)
            if not clicks:
                events.append((at, at, f"move {pos[0]} {pos[1]}"))
        elif kind == "mouse_move_relative":
            check(not clicks)
            events.append((at, at, f"move_rel {round(row.get('dx', 0))} {round(row.get('dy', 0))}"))
        elif kind == "mouse_scroll":
            check(pos and not row.get("dx") and row.get("dy"))
            events.append((at, at, f"wheel {pos[0]} {pos[1]} {round(row['dy'])}"))
        elif kind == "mouse_click":
            button = str(row.get("button", "left")).removeprefix("Button.")
            check(pos is not None and button in ("left", "right", "middle"))
            if row.get("pressed", True):
                check(button not in clicks)
                clicks[button] = (pos, at)
            else:
                check(button in clicks)
                (x, y), start = clicks.pop(button)
                check(at - start <= 60000)
                if pos == (x, y) and at - start < 160:
                    events.append((start, at, f"click {x} {y} {button}"))
                else:
                    events.append((start, at, f"drag {x} {y} {pos[0]} {pos[1]} {at - start} {button}"))
        elif kind in ("key_press", "key_release"):
            name = str(row.get("key", "")).lower().removeprefix("key.").strip("'")
            name = {
                "ctrl_l": "ctrl",
                "ctrl_r": "ctrl",
                "shift_l": "shift",
                "shift_r": "shift",
                "alt_l": "alt",
                "alt_r": "alt",
                "cmd": "win",
                "cmd_l": "win",
                "cmd_r": "win",
                "page_up": "pageup",
                "page_down": "pagedown",
            }.get(name, name)
            check(parse_combo(name))
            if name in ("shift", "ctrl", "win", "alt"):
                if kind == "key_press":
                    mods[name] = [at, False]
                elif name in mods:
                    start, used = mods.pop(name)
                    if not used:
                        check(at - start <= 60000)
                        events.append((start, at, "hold " + name + " " + str(max(20, at - start))))
                else:
                    check(False)
                continue
            if kind == "key_press":
                check(name not in held)
                for state in mods.values():
                    state[1] = True
                combo = "+".join([*mods, name])
                check(parse_combo(combo))
                held[name] = (at, combo)
            else:
                check(name in held)
                start, combo = held.pop(name)
                check(at - start <= 60000)
                cmd = "key " + compact(combo) if at - start < 180 else f"hold {compact(combo)} {at - start}"
                events.append((start, at, cmd))
        else:
            check(False)
    check(events and not held and not mods and not clicks)
    end = 0
    script = []
    for start, stop, action in sorted(events, key=lambda e: e[0]):
        gap = start - end
        if gap > 0:
            check(gap <= 600000)
            script.append(f"wait {gap}")
        script.append(action)
        end = max(
            stop,
            start + 30
            if action.startswith("key ")
            else (start + 12 if action.startswith("click ") else stop),
        )
    if int(count) != 1:
        script = [f"loop {int(count)} {{"] + ["    " + s for s in script] + ["}"]
    return "\n".join(script)
