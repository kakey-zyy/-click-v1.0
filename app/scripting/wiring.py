"""Editable, explicit wiring for graphs which cannot use structured blocks.

All actions and all jumps are in plain sight. Comments are never executed.
"""

from __future__ import annotations
from collections import defaultdict
import json
import re
from app.automation.flow import NODE_DEFS, Flow, FlowEdge
from app.automation.graph import check_structure
from app.i18n import tr
from .parser import ScriptError


def compact(value):
    return (
        json.dumps(value, ensure_ascii=False, separators=(", ", ": "), allow_nan=False)
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
        .replace("\x85", "\\u0085")
    )


def write_graph(flow):
    check_structure(flow)
    indices = {n.id: i for i, n in enumerate(flow.nodes, 1)}
    links = defaultdict(list)
    for e in flow.edges:
        links[e.src].append(f"{e.src_port}:@{indices[e.dst]}")
    lines = ["graph 1"]
    for node in flow.nodes:
        defaults = node.definition.default_params()
        values = {k: v for k, v in node.params.items() if compact(v) != compact(defaults.get(k))}
        dest = " -> " + ", ".join(links[node.id]) if links[node.id] else ""
        coords = compact([node.x, node.y] + ([True] if node.breakpoint else []))
        lines.append(f"@{indices[node.id]} {node.type} {compact(values)}{dest}  #@ {coords}")
    return "\n".join(lines)


def read_graph(text):
    decoder = json.JSONDecoder()
    graph = Flow()
    names = {}
    edges = []
    header = False
    for line, raw in enumerate(text.splitlines(), 1):
        raw = raw.strip()
        if not raw or raw.startswith(("#", "//")):
            continue
        if not header and raw == "graph 1":
            header = True
            continue
        try:
            label, kind, rest = raw.split(maxsplit=2)
            if label in names or not re.fullmatch(r"@\w+", label) or kind not in NODE_DEFS:
                raise ValueError(kind)
            values, end = decoder.raw_decode(rest)
            if not isinstance(values, dict):
                raise ValueError(kind)
            node = graph.add_node(kind, 60 + len(names) * 280, 60)
            names[label] = node.id
            node.line = line
            node.params.update(values)
            suffix, _, comment = rest[end:].partition("#")
            if comment.startswith("@ "):
                coords = json.loads(comment[2:])
                if not isinstance(coords, list) or len(coords) not in (2, 3):
                    raise ValueError(comment)
                node.x, node.y = map(float, coords[:2])
                node.breakpoint = len(coords) == 3 and coords[2] is True
            suffix = suffix.strip()
            if suffix:
                if not suffix.startswith("->"):
                    raise ValueError(suffix)
                for link in suffix[2:].split(","):
                    port, target = link.strip().split(":")
                    edges.append((node.id, port.strip(), target.strip(), line))
        except (ValueError, TypeError, IndexError, OverflowError, RecursionError) as exc:
            raise ScriptError(tr("无效的节点：{0}", str(exc)[:120]), line) from exc
    for src, port, dst, line in edges:
        if dst not in names:
            raise ScriptError(tr("无效的连线：{0} → {1}", port, dst), line)
        graph.edges.append(FlowEdge(src, port, names[dst]))
    try:
        check_structure(graph)
    except (ValueError, TypeError, OverflowError) as exc:
        raise ScriptError(str(exc)) from exc
    return graph
