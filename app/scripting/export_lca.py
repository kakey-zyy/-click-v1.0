"""Translate supported structured FHX into readable LCA Studio card text."""

from __future__ import annotations
import re
from ..expr import numeric_form
from ..i18n import tr
from .parser import parse_script, ScriptError
from .wiring import compact
from .convert import _simple_spec, _match_spec


def export_lca(text):
    program = parse_script(text)
    if program.graph is not None:
        raise ScriptError(tr("无法转换的语句：{0}", "graph 1"))
    lines = []
    defined = set()

    def unsupported(token, line):
        raise ScriptError(tr("无法转换的语句：{0}", str(token)), line)

    def num(value, line):
        if not numeric_form(value):
            unsupported(value, line)
        expr = str(value)
        if re.search(
            r"\$(?:width|height|window_count|window_index|hwnd|scale|branch|match_count|last_ok|score|class_id)\b",
            expr,
        ):
            unsupported(expr, line)
        expr = expr.replace("$match_x", "命中.x").replace("$match_y", "命中.y")
        expr = re.sub(r"\{(\w+)\}", r"\1", expr)
        expr = expr.replace("$", "")
        if "//" in expr or "**" in expr:
            unsupported(expr, line)
        return expr

    def publish(name, expr):
        lead = "" if name in defined else "本地 "
        defined.add(name)
        return lead + name + " = " + expr

    def string(text, line):
        if re.search(r"\$\w|\{\w+\}", text):
            unsupported(text, line)
        return compact(text)

    def matcher(k, p, line):
        if k in ("find", "wait_find"):
            names = [compact("assets/" + img) for img in str(p["template"]).split("|")]
            name = names[0] if len(names) == 1 else "{ " + ", ".join(names) + " }"
            expr = f"画面.找图({name}, {{ 阈值 = {p.get('threshold', 0.85)} }})"
            if k == "wait_find":
                expr = (
                    f"等待.直到(匿名(): {expr}, {int(p.get('timeout', 5000))}, {int(p.get('interval', 200))})"
                )
        elif k == "find_color":
            if p.get("timeout"):
                unsupported(k, line)
            tol = f"{int(p.get('tolerance', 10)):02X}"
            expr = "画面.找色(" + compact(p["color"].lstrip("#") + "-" + tol * 3) + ")"
        else:
            unsupported(k, line)
        return publish("命中", expr)

    def emit(code, depth):
        lines.append("    " * depth + code)

    def condition(cond, line, depth):
        k = cond["kind"]
        neg = bool(cond.get("negate"))
        if k in ("find", "wait_find", "find_color"):
            p = cond if k == "find" else _match_spec(k, cond["args"])
            emit(matcher(k, p, line), depth)
            result = "命中"
        elif k in ("found", "not_found"):
            if "命中" not in defined:
                unsupported(k, line)
            neg ^= k == "not_found"
            result = "命中"
        elif k in ("true", "false"):
            result = "真" if k == "true" else "假"
        elif k == "chance":
            result = f"随机.概率({float(cond['percent']) / 100})"
        elif k == "var_compare":
            if cond["op"] == "contains" or cond["var"] not in defined:
                unsupported(cond["var"], line)
            value = cond["value"]
            value = num(value, line) if numeric_form(value) else compact(value)
            result = f"{cond['var']} {cond['op']} {value}"
        else:
            unsupported(k, line)
        return ("非 " if neg else "") + result

    def walk(stmts, depth):
        for stmt in stmts:
            k, a, line = stmt.kind, stmt.args, stmt.line

            def add(code, d=depth):
                emit(code, d)

            if k in ("if", "while"):
                if k == "while" and stmt.cond["kind"] in ("find", "wait_find", "find_color"):
                    unsupported(k, line)
                result = condition(stmt.cond, line, depth)
                if not stmt.body and not stmt.orelse:
                    unsupported(k, line)
                if not stmt.body:
                    result = result.removeprefix("非 ") if result.startswith("非 ") else "非 " + result
                    add("如果 " + result + ":")
                    walk(stmt.orelse, depth + 1)
                else:
                    add(("如果 " if k == "if" else "当 ") + result + ":")
                    walk(stmt.body, depth + 1)
                    if stmt.orelse:
                        add("否则:")
                        walk(stmt.orelse, depth + 1)
            elif k in ("loop", "repeat"):
                if not a[0].isdecimal() or (len(a) > 1 and int(a[1])):
                    unsupported(k, line)
                add(f"循环 {a[0]} 次:" if int(a[0]) else "当 真:")
                walk(stmt.body, depth + 1)
            elif k in ("find", "wait_find", "find_color"):
                add(matcher(k, _match_spec(k, a), line))
            elif k == "wait":
                if len(a) > 1 and int(a[1]):
                    lo = int(a[0])
                    add(f"等待.随机({lo}, {lo + int(a[1])})")
                else:
                    add(f"等待.毫秒({num(a[0], line)})")
            elif k in ("click", "click_match", "area_click"):
                _, p = _simple_spec(k, a, line)
                if k == "area_click" or p.get("jitter") or p.get("count", 1) > 2:
                    unsupported(k, line)
                btn = p["button"]
                if k == "click_match":
                    if "命中" not in defined:
                        unsupported(k, line)
                    if not (p["offset_x"] or p["offset_y"]) and btn == "left" and p.get("count", 1) == 1:
                        add("命中:点击()")
                        continue
                    x = "命中.x + " + num(p["offset_x"], line)
                    y = "命中.y + " + num(p["offset_y"], line)
                else:
                    x, y = num(p["x"], line), num(p["y"], line)
                double = p.get("count") == 2
                name = "双击" if double else "点击"
                delay = f", 间隔毫秒 = {int(p.get('interval', 150))}" if double else ""
                add(f'鼠标.{name}({x}, {y}, {{ 按键 = "{btn}"{delay} }})')
            elif k in ("key", "hold"):
                _, p = _simple_spec(k, a, line)
                if p.get("count", 1) != 1:
                    unsupported(k, line)
                key = compact(p["combo"])
                if k == "key":
                    add(("键盘.组合键(" if "+" in p["combo"] else "键盘.按键(") + key + ")")
                else:
                    if "+" in p["combo"]:
                        unsupported(k, line)
                    add(f"键盘.按下({key})")
                    add(f"等待.毫秒({num(p['hold_ms'], line)})")
                    add(f"键盘.松开({key})")
            elif k in ("drag", "move", "move_rel", "wheel"):
                if k == "drag":
                    _, p = _simple_spec(k, a, line)
                    coords = ", ".join(num(v, line) for v in a[:4])
                    add(f'鼠标.拖动({coords}, {{ 按键 = "{p["button"]}", 耗时毫秒 = {int(p["ms"])} }})')
                else:
                    command = {"move": "移动", "move_rel": "相对移动", "wheel": "滚轮"}[k]
                    add("鼠标." + command + "(" + ", ".join(num(v, line) for v in a) + ")")
            elif k == "pixel":
                add(publish(a[0].lstrip("$"), "画面.取色(" + num(a[1], line) + ", " + num(a[2], line) + ")"))
            elif k in ("type", "type_slow"):
                add(
                    "键盘.输入("
                    + string(a[-1], line)
                    + ", "
                    + (num(a[0], line) if k == "type_slow" else "0")
                    + ")"
                )
            elif k == "random":
                add(publish(a[0].lstrip("$"), "随机.整数(" + num(a[1], line) + ", " + num(a[2], line) + ")"))
            elif k == "set":
                add(publish(a[0], num(a[1], line) if numeric_form(a[1]) else string(a[1], line)))
            elif k == "log":
                if a[0].startswith("$") and a[0][1:] in defined:
                    add("日志.信息(" + a[0][1:] + ")")
                else:
                    add("日志.信息(" + string(a[0], line) + ")")
            elif k == "note":
                for msg in a[0].splitlines():
                    add("# " + msg)
            elif k == "stop":
                add("卡片.停止()")
            elif k == "break":
                add("中断")
            else:
                unsupported(k, line)

    walk(program.statements, 0)
    result = "\n".join(lines) + "\n"
    from .lca import translate

    parse_script(translate(result))
    return result
