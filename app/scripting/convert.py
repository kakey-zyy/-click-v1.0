"""Convert between the visual flow graph and the text script language."""

from __future__ import annotations

from collections import deque
import copy
from app.automation.graph import arrange, graph_mapping, check_structure
from .wiring import compact, write_graph
from typing import Optional

from app.i18n import tr

from ..automation.flow import Flow, FlowNode
from .parser import ScriptError, Stmt, parse_script

_INDENT = "    "
_INVERT_OP = {">": "<=", ">=": "<", "==": "!=", "!=": "==", "<": ">=", "<=": ">"}


# --------------------------------------------------------------------- script
def script_to_flow(text: str, name: str = tr("脚本流程")) -> Flow:
    program = parse_script(text)
    return compile_program(program, name)


def compile_program(program, name="") -> Flow:
    if program.graph is not None:
        graph = copy.deepcopy(program.graph)
        graph.name = name or graph.name
        return graph
    flow = Flow(name=name)
    current_line = 0
    start = flow.ensure_start(80, 60)
    counters: dict[int, int] = {}

    def position(depth: int) -> tuple[float, float]:
        index = counters.get(depth, 0)
        counters[depth] = index + 1
        return 80 + depth * 360, 60 + index * 120

    def add(node_type: str, depth: int, params: Optional[dict] = None) -> FlowNode:
        x, y = position(depth)
        node = flow.add_node(node_type, x, y)
        if node is None:
            raise ScriptError(tr("未知节点类型：{0}", node_type))
        node.line = current_line
        if params:
            node.params.update(params)
        return node

    def connect(pending, node: FlowNode) -> None:
        for src, port in pending:
            from ..automation.flow import FlowEdge

            flow.edges.append(FlowEdge(src, port, node.id))

    def build_sequence(statements: list[Stmt], pending, depth: int):
        for statement in statements:
            pending = build_stmt(statement, pending, depth)
        return pending

    def build_stmt(statement: Stmt, pending, depth: int):
        nonlocal current_line
        current_line = statement.line
        kind = statement.kind
        args = statement.args

        if kind == "if":
            return build_if(statement, pending, depth)

        if kind == "while":
            loop = add("loop", depth, {"count": 0})
            connect(pending, loop)
            cond_type, cond_params, then_port, else_port = _condition_spec(statement.cond or {})
            cond = add(cond_type, depth + 1, cond_params)
            flow.set_edge(loop.id, "body", cond.id)
            body_pending = build_sequence(statement.body, [(cond.id, then_port)], depth + 2)
            current_line = statement.line
            end = add("end_loop", depth + 1)
            for src, port in body_pending:
                flow.set_edge(src, port, end.id)
            breaker = add("break_loop", depth + 1)
            flow.set_edge(cond.id, else_port, breaker.id)
            return [(loop.id, "done")]

        if kind in ("loop", "repeat"):
            count = _number_text(args[0]) if args else 0
            loop = add(
                "loop", depth, {"count": count, "interval": _number_text(args[1]) if len(args) > 1 else 0}
            )
            connect(pending, loop)
            body_pending = build_sequence(statement.body, [(loop.id, "body")], depth + 1)
            current_line = statement.line
            end = add("end_loop", depth + 1)
            for src, port in body_pending:
                flow.set_edge(src, port, end.id)
            return [(loop.id, "done")]

        if kind == "stop":
            node = add("stop", depth)
            connect(pending, node)
            return []

        if kind == "break":
            node = add("break_loop", depth)
            connect(pending, node)
            return []

        if kind in ("find", "wait_find", "find_color", "region_change", "ocr", "detect"):
            node = add(kind, depth, _match_spec(kind, args))
            connect(pending, node)
            return [(node.id, "success"), (node.id, "fail")]

        node_type, params = _simple_spec(kind, args, statement.line)
        node = add(node_type, depth, params)
        connect(pending, node)
        return [(node.id, "out")]

    def build_if(statement: Stmt, pending, depth: int):
        cond_type, cond_params, then_port, else_port = _condition_spec(statement.cond or {})
        node = add(cond_type, depth, cond_params)
        connect(pending, node)
        then_exits = (
            build_sequence(statement.body, [(node.id, then_port)], depth + 1)
            if statement.body
            else [(node.id, then_port)]
        )
        else_exits = (
            build_sequence(statement.orelse, [(node.id, else_port)], depth + 1)
            if statement.orelse
            else [(node.id, else_port)]
        )
        return then_exits + else_exits

    build_sequence(program.statements, [(start.id, "out")], 0)
    if len(flow.nodes) > 5000:
        raise ScriptError(tr("工作流文件过大"))
    arrange(flow)
    check_structure(flow)
    return flow


def _match_spec(kind, args):
    if kind == "detect":
        return {
            "model": args[0],
            **{k: _number_text(v) for k, v in zip(("threshold", "class_id", "size"), args[1:4])},
            "format": args[4] if len(args) > 4 else "v8",
        }
    if kind == "find":
        return {"template": args[0], "threshold": _number_text(args[1]) if len(args) > 1 else 0.85}
    if kind == "wait_find":
        return {
            "template": args[0],
            **{k: _number_text(v) for k, v in zip(("timeout", "interval", "threshold"), args[1:])},
        }
    if kind == "find_color":
        return {
            "color": args[0],
            **{k: _number_text(v) for k, v in zip(("tolerance", "timeout", "interval"), args[1:])},
        }
    if kind == "region_change":
        return {
            "mode": args[0],
            **{k: _number_text(v) for k, v in zip(("threshold", "timeout", "interval", "still"), args[1:5])},
            "name": args[5].lstrip("$") if len(args) > 5 else "change",
        }
    if kind == "ocr":
        return {
            "text": args[0],
            "name": args[1].lstrip("$") if len(args) > 1 else "ocr",
            "language": args[2] if len(args) > 2 else "",
        }
    raise ScriptError(kind)


def _condition_spec(cond: dict):
    kind = str(cond.get("kind", "found"))
    negate = bool(cond.get("negate"))
    yes, no = ("false", "true") if negate else ("true", "false")
    if kind in ("wait_find", "find_color", "region_change", "ocr", "detect"):
        a, b = ("fail", "success") if negate else ("success", "fail")
        return kind, _match_spec(kind, cond["args"]), a, b
    if kind == "find":
        then_port, else_port = "success", "fail"
        if negate:
            then_port, else_port = else_port, then_port
        return (
            "find",
            {
                "template": cond.get("template", ""),
                "threshold": float(cond.get("threshold", 0.85)),
                "grayscale": True,
            },
            then_port,
            else_port,
        )
    if kind == "true":
        return "condition", {"kind": "chance", "percent": 100}, yes, no
    if kind == "false":
        return "condition", {"kind": "chance", "percent": 0}, yes, no
    if kind == "chance":
        params = {"kind": "chance", "percent": float(cond.get("percent", 50))}
        return "condition", params, yes, no
    if kind == "var_compare":
        params = {
            "kind": "var_compare",
            "var": cond.get("var", "x"),
            "op": cond.get("op", ">"),
            "value": cond.get("value", "0"),
        }
        return "condition", params, yes, no
    if kind == "not_found":
        params = {"kind": "not_found"}
    else:
        params = {"kind": "found"}
    then_port, else_port = "true", "false"
    if negate:
        then_port, else_port = else_port, then_port
    return "condition", params, then_port, else_port


def _simple_spec(kind: str, args: list[str], line: int) -> tuple[str, dict]:
    if kind in ("call", "parallel"):
        return "subflow", {
            "title": args[0],
            "source": args[1],
            "parallel": kind == "parallel",
            "second": args[2] if kind == "parallel" else "",
        }
    if kind in ("move", "move_rel", "wheel", "drag"):
        values = {
            k: _number_text(v)
            for k, v in zip(("x", "y", "x2", "y2", "ms") if kind == "drag" else ("x", "y", "delta"), args)
        }
        if kind == "drag" and len(args) > 5:
            values["button"] = args[5]
        if kind == "move_rel":
            return "move", {**values, "relative": True}
        return kind, values
    if kind == "pixel":
        return "pixel", {"name": args[0].lstrip("$"), "x": _number_text(args[1]), "y": _number_text(args[2])}
    if kind == "note":
        return "note", {"text": args[0]}
    if kind == "type_slow":
        return "type", {"text": args[1], "interval": _number_text(args[0])}
    n = {"click": 3, "click_match": 3, "area_click": 5, "key": 1, "hold": 2}.get(kind)
    if n and len(args) > n:
        node_type, params = _simple_spec(kind, args[:n], line)
        params.update(
            {
                {"times": "count", "every": "interval", "jitter": "jitter"}[key]: _number_text(value)
                for key, value in zip(args[n::2], args[n + 1 :: 2])
            }
        )
        return node_type, params
    if kind == "random":
        return kind, {"name": args[0].lstrip("$"), "min": _number_text(args[1]), "max": _number_text(args[2])}
    if kind == "click":
        if len(args) < 2:
            raise ScriptError(tr("click 需要 x y"), line)
        return "click", {
            "target": "point",
            "x": _number_text(args[0]),
            "y": _number_text(args[1]),
            "button": args[2] if len(args) > 2 else "left",
        }
    if kind == "click_match":
        return "click", {
            "target": "match",
            "offset_x": _number_text(args[0]) if args else 0,
            "offset_y": _number_text(args[1]) if len(args) > 1 else 0,
            "button": args[2] if len(args) > 2 else "left",
        }
    if kind == "area_click":
        if len(args) < 4:
            raise ScriptError(tr("area_click 需要 x y w h"), line)
        return "click", {
            "target": "area",
            "region": (*(_number_text(v) for v in args[:4]),),
            "button": args[4] if len(args) > 4 else "left",
        }
    if kind == "key":
        return "key", {"combo": args[0], "mode": "tap"}
    if kind == "hold":
        return "key", {
            "combo": args[0],
            "mode": "hold",
            "hold_ms": _number_text(args[1]) if len(args) > 1 else 500,
        }
    if kind == "type":
        return "type", {"text": args[0]}
    if kind == "wait":
        return "wait", {
            "ms": _number_text(args[0]),
            "jitter": _number_text(args[1]) if len(args) > 1 else 0,
        }
    if kind == "log":
        return "log", {"message": args[0]}
    if kind == "set":
        return "set_var", {"name": args[0], "value": args[1]}
    raise ScriptError(tr("无法转换的语句：{0}", kind), line)


def _number_text(text: str):
    try:
        return int(text)
    except ValueError:
        try:
            return float(text)
        except ValueError:
            # 变量或表达式原样保留，运行时会插值
            return text


def flow_to_script(flow: Flow) -> str:
    """Emit high-level syntax only if re-compilation proves a lossless mapping."""
    if len(flow.nodes) <= 350 and not any(n.breakpoint for n in flow.nodes):
        try:
            text = _structured(flow)
            if text is not None and graph_mapping(flow, script_to_flow(text, flow.name)) is not None:
                return text
        except (ValueError, TypeError, ScriptError, RecursionError, OverflowError, KeyError, IndexError):
            pass
    return write_graph(flow)


def _structured(flow: Flow) -> str | None:
    start = flow.start_node()
    if start is None:
        return ""
    back_edges = _back_edges(flow)
    visited: set[str] = set()
    lines: list[str] = []
    if back_edges:
        return None

    def pad(indent: int) -> str:
        return _INDENT * indent

    def render_chain(nid, indent, stop_ids, stop_types=()) -> list[str]:
        local: list[str] = []
        while nid and nid not in stop_ids and nid not in visited:
            node = flow.get_node(nid)
            if node is None or node.type in stop_types:
                break
            visited.add(nid)
            node_type = node.type

            if node_type == "start":
                nid = flow.next_id(nid, "out")
                continue

            if node_type == "end_loop":
                break

            if node_type == "break_loop":
                local.append(pad(indent) + "break")
                nid = None
                continue

            if node_type == "stop":
                local.append(pad(indent) + "stop")
                nid = None
                continue

            if node_type == "loop":
                count = node.get("count", 0) or 0
                body = flow.next_id(nid, "body")
                done = flow.next_id(nid, "done")
                suffix = " " + _atom(node.get("interval")) if node.get("interval", 0) else ""
                local.append(pad(indent) + f"loop {_atom(count)}{suffix} {{")
                if body:
                    local.extend(render_chain(body, indent + 1, set(), tuple(stop_types) + ("end_loop",)))
                local.append(pad(indent) + "}")
                nid = done
                continue

            if node_type in (
                "find",
                "wait_find",
                "condition",
                "find_color",
                "region_change",
                "ocr",
                "detect",
            ):
                if node_type != "condition":
                    text = _match_line(node)
                    true_next = flow.next_id(nid, "success")
                    false_next = flow.next_id(nid, "fail")
                else:
                    text = _condition_text(node)
                    true_next = flow.next_id(nid, "true")
                    false_next = flow.next_id(nid, "false")
                if true_next == false_next and node_type != "condition":
                    local.append(pad(indent) + text)
                    nid = true_next
                    continue
                merge = _merge_of(flow, true_next, false_next, back_edges)
                branch_stop = set(stop_ids)
                if merge:
                    branch_stop.add(merge)
                true_lines = render_chain(true_next, indent + 1, branch_stop, stop_types)
                false_lines = render_chain(false_next, indent + 1, branch_stop, stop_types)
                local.append(pad(indent) + f"if {text} {{")
                local.extend(true_lines)
                local.append(pad(indent) + "} else {")
                local.extend(false_lines)
                local.append(pad(indent) + "}")
                nid = merge
                continue

            local.extend(_node_lines(node, indent, pad))
            nid = flow.next_id(nid, "out")

        return local

    lines.extend(render_chain(start.id, 0, set()))
    return "\n".join(lines)


def _atom(value):
    text = str(value)
    if not text or any(ch.isspace() or ch in '#{}"\\' for ch in text) or text.startswith("//"):
        return compact(text)
    return text


def _match_line(node):
    p = node.params
    if node.type == "find":
        return f"find {compact(p['template'])} {p['threshold']}"
    if node.type == "wait_find":
        return f"wait_find {compact(p['template'])} {p['timeout']} {p['interval']} {p['threshold']}"
    if node.type == "find_color":
        return f"find_color {compact(p['color'])} {p['tolerance']} {p['timeout']} {p['interval']}"
    if node.type == "detect":
        return f"detect {compact(p['model'])} {p['threshold']} {p['class_id']} {p['size']} {p['format']}"
    if node.type == "ocr":
        return f"ocr {compact(p['text'])} ${p['name']} {compact(p['language'])}"
    return (
        f"region_change {p['mode']} {p['threshold']} {p['timeout']} {p['interval']} {p['still']} ${p['name']}"
    )


def _node_lines(node: FlowNode, indent: int, pad) -> list[str]:
    k, p = node.type, node.params

    def fields(*keys):
        return " ".join(_atom(p[key]) for key in keys)

    if k == "random":
        line = f"random ${p['name']} " + fields("min", "max")
    elif k == "click":
        if p["target"] == "match":
            line = "click_match " + fields("offset_x", "offset_y", "button")
        elif p["target"] == "area":
            line = "area_click " + " ".join(map(_atom, p["region"])) + " " + p["button"]
        else:
            line = "click " + fields("x", "y", "button")
    elif k == "key":
        line = "hold " + fields("combo", "hold_ms") if p["mode"] == "hold" else "key " + fields("combo")
    elif k == "type":
        line = ("type_slow " + fields("interval") if p["interval"] else "type") + " " + compact(p["text"])
    elif k == "wait":
        line = "wait " + fields("ms") + (" " + fields("jitter") if p["jitter"] else "")
    elif k == "set_var":
        line = f"set ${p['name']} = " + _atom(p["value"])
    elif k == "log":
        line = "log " + compact(p["message"])
    elif k == "subflow":
        line = ("parallel " if p["parallel"] else "call ") + compact(p["title"]) + " " + compact(p["source"])
        if p["parallel"]:
            line += " " + compact(p["second"])
    elif k == "note":
        line = "note " + compact(p["text"])
    elif k == "drag":
        line = "drag " + fields("x", "y", "x2", "y2", "ms", "button")
    elif k == "move":
        line = ("move_rel " if p["relative"] else "move ") + fields("x", "y")
    elif k == "wheel":
        line = "wheel " + fields("x", "y", "delta")
    elif k == "pixel":
        line = f"pixel ${p['name']} " + fields("x", "y")
    else:
        raise ValueError(k)
    if k in ("click", "key"):
        if p["count"] != 1:
            line += " times " + fields("count")
        if p["interval"] != (150 if k == "click" else 120):
            line += " every " + fields("interval")
        if p.get("jitter"):
            line += " jitter " + fields("jitter")
    return [pad(indent) + line]


def _condition_text(node: FlowNode) -> str:
    kind = str(node.get("kind", "found"))
    if kind == "found":
        return "found"
    if kind == "not_found":
        return "not_found"
    if kind == "chance":
        return f"chance {node.get('percent', 50)}"
    return f"${node.get('var', 'x')} {node.get('op', '>')} {_atom(node.get('value', '0'))}"


def _merge_of(
    flow: Flow, a: Optional[str], b: Optional[str], excluded: Optional[set[tuple[str, str]]] = None
) -> Optional[str]:
    if not a or not b:
        return None
    if a == b:
        return a
    excluded = excluded or set()
    reach_a = _bfs(flow, a, excluded)
    reach_b = set(_bfs(flow, b, excluded))
    for node_id in reach_a:
        if node_id in reach_b:
            return node_id
    return None


def _bfs(flow: Flow, start: str, excluded: Optional[set[tuple[str, str]]] = None) -> list[str]:
    excluded = excluded or set()
    order: list[str] = []
    seen: set[str] = set()
    queue = deque([start])
    while queue:
        node_id = queue.popleft()
        if node_id in seen:
            continue
        seen.add(node_id)
        order.append(node_id)
        for edge in flow.edges:
            if edge.src == node_id and (edge.src, edge.dst) not in excluded and edge.dst not in seen:
                queue.append(edge.dst)
    return order


def _back_edges(flow: Flow) -> set[tuple[str, str]]:
    color: dict[str, int] = {}
    back: set[tuple[str, str]] = set()

    def visit(node_id: str) -> None:
        color[node_id] = 1
        for edge in flow.edges:
            if edge.src != node_id:
                continue
            state = color.get(edge.dst, 0)
            if state == 1:
                back.add((edge.src, edge.dst))
            elif state == 0:
                visit(edge.dst)
        color[node_id] = 2

    for node in flow.nodes:
        if color.get(node.id, 0) == 0:
            visit(node.id)
    return back
