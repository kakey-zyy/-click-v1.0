"""Non-executing workflow checks and deterministic graph layout."""

from __future__ import annotations
from collections import defaultdict, deque
from dataclasses import dataclass
import math
from pathlib import Path
import re

from app.i18n import tr
from app.config import TEMPLATE_DIR, TEMPLATE_SUFFIXES
from app.keycodes import parse_combo
from app.expr import numeric_form
from .flow import Flow, NODE_DEFS


def arrange(flow: Flow) -> None:
    """Layer nodes left to right, breaking back edges only for layout."""
    children = defaultdict(list)
    for edge in flow.edges:
        children[edge.src].append(edge.dst)
    ranks = {}
    nodes = flow.node_map()
    color = {}
    order = []
    ignored = set()
    start = flow.start_node()
    for root in ([start.id] if start else []) + list(nodes):
        if root in color:
            continue
        stack = [(root, iter(children[root]))]
        color[root] = 1
        while stack:
            parent, edges = stack[-1]
            child = next(edges, None)
            if child is None:
                stack.pop()
                order.append(parent)
                color[parent] = 2
            elif color.get(child) == 1:
                ignored.add((parent, child))
            elif child not in color and child in nodes:
                stack.append((child, iter(children[child])))
                color[child] = 1
    for parent in reversed(order):
        depth = ranks.setdefault(parent, 0)
        for child in children[parent]:
            if (parent, child) not in ignored:
                ranks[child] = max(ranks.get(child, 0), depth + 1)
    rows = defaultdict(int)
    for index, node in enumerate(flow.nodes):
        rank = ranks.get(node.id, 0)
        node.x = 60 + rank * 280
        node.y = 60 + rows[rank] * 180
        rows[rank] += 1


def safe_image(name):
    return (
        isinstance(name, str)
        and bool(name)
        and len(name) <= 230
        and not re.search(r'[<>:/\\|?*\x00-\x1f"]', name)
        and not name.endswith((" ", "."))
        and not Path(name).is_reserved()
        and Path(name).suffix.lower() in TEMPLATE_SUFFIXES
    )


def graph_mapping(original: Flow, rebuilt: Flow) -> dict[str, str] | None:
    """Require a bijection over all actions and named ports. No silent flattening."""
    if len(original.nodes) != len(rebuilt.nodes) or len(original.edges) != len(rebuilt.edges):
        return None
    a, b = original.node_map(), rebuilt.node_map()
    x, y = original.start_node(), rebuilt.start_node()
    if not x or not y:
        return None
    ae = {e.key(): e.dst for e in original.edges}
    be = {e.key(): e.dst for e in rebuilt.edges}
    pending = deque([(x.id, y.id)])
    mapping = {}
    reverse = set()

    def params(n):
        return {k: list(v) if isinstance(v, tuple) else v for k, v in n.params.items()}

    while pending:
        ida, idb = pending.popleft()
        if ida in mapping:
            if mapping[ida] != idb:
                return None
            continue
        if idb in reverse or ida not in a or idb not in b:
            return None
        na, nb = a[ida], b[idb]
        if na.type != nb.type or params(na) != params(nb):
            return None
        mapping[ida] = idb
        reverse.add(idb)
        for port, _ in na.definition.outputs:
            ca, cb = ae.get((ida, port)), be.get((idb, port))
            if bool(ca) != bool(cb):
                return None
            if ca:
                pending.append((ca, cb))
    return mapping if len(mapping) == len(a) else None


def check_structure(flow: Flow):
    ids = flow.node_map()
    if len(ids) != len(flow.nodes) or sum(n.type == "start" for n in flow.nodes) != 1:
        raise ValueError(tr("工作流必须有且仅有一个开始节点，节点编号不能重复"))
    links = set()
    for n in flow.nodes:
        if (
            n.type not in NODE_DEFS
            or not n.id
            or not all(math.isfinite(x) and abs(x) < 1e7 for x in (n.x, n.y))
            or not set(n.params).issubset(n.definition.default_params())
        ):
            raise ValueError(tr("无效的节点：{0}", n.type))
        for p in n.definition.params:
            value = n.get(p.key, p.default)
            if p.kind == "rect":
                valid = (
                    isinstance(value, (list, tuple))
                    and len(value) == 4
                    and all(numeric_form(i) for i in value)
                )
            elif p.kind == "combo":
                valid = value in dict(p.options) if isinstance(value, str) else False
            elif p.kind == "bool":
                valid = isinstance(value, bool)
            elif p.kind in ("int", "float"):
                valid = numeric_form(value)
            else:
                valid = isinstance(value, str)
            if not valid:
                msg = tr("参数无效：{0} / {1}", tr(n.definition.title), tr(p.label))
                if n.line:
                    from ..scripting.parser import ScriptError

                    raise ScriptError(msg, n.line)
                raise ValueError(msg)
    for edge in flow.edges:
        if (
            edge.src not in ids
            or edge.dst not in ids
            or edge.src == edge.dst
            or edge.key() in links
            or edge.src_port not in dict(ids[edge.src].definition.outputs)
            or not ids[edge.dst].definition.inputs
        ):
            raise ValueError(tr("无效的连线：{0} → {1}", edge.src, edge.dst))
        links.add(edge.key())


@dataclass(frozen=True)
class Issue:
    node: str
    message: str
    error: bool = False


def inspect_flow(flow: Flow, depth=0, in_parallel=False) -> list[Issue]:
    try:
        check_structure(flow)
    except Exception as exc:
        return [Issue("", str(exc), True)]
    edges = defaultdict(dict)
    for e in flow.edges:
        edges[e.src][e.src_port] = e.dst
    pending = [flow.start_node().id]
    seen = set()
    while pending:
        current = pending.pop()
        if current in seen:
            continue
        seen.add(current)
        pending.extend(edges[current].values())
    result = []
    for node in flow.nodes:

        def report(msg, error=False, node=node):
            result.append(Issue(node.id, tr("{0} · {1}", tr(node.definition.title), msg), error))

        if node.id not in seen:
            if node.type != "note":
                report(tr("从开始节点无法到达"))
            continue
        if node.type == "start" and not edges[node.id]:
            report(tr("请连接第一步"), True)
        if node.type == "loop" and not edges[node.id].get("body"):
            report(tr("循环体为空"), True)
        if node.type == "detect":
            from .detection import model_path

            if not model_path(node.get("model")):
                report(tr("请先选择本地 ONNX 模型"), True)
        if node.type == "subflow":
            from ..scripting.convert import script_to_flow

            if depth >= 8:
                report(tr("嵌套层级过多"), True)
            elif in_parallel and node.get("parallel"):
                report(tr("并行分支内不能再次并行"), True)
            else:
                for key in ("source", "second") if node.get("parallel") else ("source",):
                    try:
                        child = script_to_flow(node.get(key, ""))
                        for issue in inspect_flow(
                            child, depth + 1, in_parallel or bool(node.get("parallel"))
                        ):
                            report(issue.message, issue.error)
                    except Exception as exc:
                        report(str(exc), True)
        if node.type == "key" and parse_combo(node.get("combo", "")) is None:
            report(tr("无效按键 ") + node.get("combo", ""), True)
        if node.type in ("find", "wait_find"):
            name = node.get("template", "")
            if not name:
                report(tr("请选择模板"), True)
            elif len(name.split("|")) > 64:
                report(tr("参数超出范围：{0}", tr("模板")), True)
            else:
                for part in name.split("|"):
                    if not safe_image(part):
                        report(tr("无效的模板名：{0}", part), True)
                    elif not (TEMPLATE_DIR / part).is_file():
                        report(tr("找不到模板图片：{0}", part))
        if node.type == "find_color" and not re.fullmatch("#?[0-9a-fA-F]{6}", node.get("color", "")):
            report(tr("颜色格式应为 #RRGGBB"), True)
        if (
            node.type == "condition"
            and node.get("kind") == "clock"
            and not re.fullmatch(r"(?:[01]?\d|2[0-3]):[0-5]\d", node.get("value", ""))
        ):
            report(tr("时间格式应为 HH:mm"), True)
        if (
            node.type == "click"
            and node.get("target") == "area"
            and any(isinstance(a, (int, float)) and a <= 0 for a in node.get("region")[2:])
        ):
            report(tr("区域宽高必须大于零"), True)
        for p in node.definition.params:
            val = node.get(p.key, p.default)
            if p.key == "name" and not val.lstrip("$").isidentifier():
                report(tr("参数无效：{0} / {1}", tr(node.definition.title), tr(p.label)), True)
            if (
                p.kind in ("int", "float")
                and isinstance(val, (int, float))
                and not p.minimum <= val <= p.maximum
            ):
                report(tr("参数超出范围：{0}", tr(p.label)), True)
    return result
