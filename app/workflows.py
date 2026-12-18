"""A workflow has one persistent identity with a graph and an editable source.

Legacy flows and documents migrate independently, even when they have the
same name. A broken draft never replaces the last successfully compiled graph.
"""

from __future__ import annotations
from collections import defaultdict
import copy
from difflib import SequenceMatcher
import re
from .i18n import tr
from .automation.flow import Flow, new_id
from .automation.graph import check_structure, graph_mapping
from .scripting.convert import flow_to_script, script_to_flow
from .scripting.parser import ScriptError
from .workspace import ScriptDoc


def unique_name(ws, name):
    base = name.strip() or tr("工作流")
    used = {f.name for f in ws.flows}
    candidate = base
    i = 2
    while candidate in used:
        candidate = f"{base} ({i})"
        i += 1
    return candidate


def select(ws, flow):
    ws.active_flow_id = flow.id
    ws.active_script_id = flow.id


def add(ws, flow, text=None, *, choose=True, dirty=None):
    if ws.flow(flow.id) or ws.script(flow.id):
        flow.id = new_id()
    flow.name = unique_name(ws, flow.name)
    doc = ScriptDoc(
        flow.id, flow.name, text or "", dirty if dirty is not None else ("graph" if text is None else "")
    )
    ws.flows.append(flow)
    ws.scripts.append(doc)
    if choose:
        select(ws, flow)
    return flow


def add_script(ws, text, name):
    flow = script_to_flow(text, name)
    check_structure(flow)
    return add(ws, flow, text)


def duplicate(ws, flow):
    doc = ws.script(flow.id)
    clone = copy.deepcopy(flow)
    clone.id = new_id()
    clone.name = flow.name + " · " + tr("副本")
    return add(ws, clone, doc.text, dirty=doc.dirty)


def migrate(ws):
    legacy = ws.workflow_version != 1
    old_mode = ws.active_mode
    if old_mode in ("flow", "script"):
        ws.workflow_view = old_mode
        ws.active_mode = "workflow"
    active = ws.active_script_id if old_mode == "script" else ws.active_flow_id
    if not ws.flows and not ws.scripts:
        intro = 'if $window_index == 1 {\n    log "$width × $height"\n} else {\n    log "$window_index / $window_count"\n}\n'
        first = add_script(ws, intro, tr("快速开始"))
        sample = 'wait_find "target.png" 5000 200 0.85\nif found {\n    click_match 0 0\n} else {\n    log "Timeout"\n}\n'
        add_script(ws, sample, tr("等待图像"))
        active = first.id
    else:
        old_scripts = ws.scripts
        ws.scripts = []
        paired = set()
        used = set()
        for flow in ws.flows:
            if flow.id in used:
                flow.id = new_id()
            used.add(flow.id)
            doc = (
                next((d for d in old_scripts if d.id == flow.id and id(d) not in paired), None)
                if not legacy
                else None
            )
            if doc is None:
                doc = ScriptDoc(flow.id, flow.name, "", "graph")
            else:
                doc.name = flow.name
                paired.add(id(doc))
            ws.scripts.append(doc)
        for doc in old_scripts:
            if id(doc) in paired:
                continue
            if doc.id in used:
                if old_mode == "script" and active == doc.id:
                    doc.id = new_id()
                    active = doc.id
                else:
                    doc.id = new_id()
            used.add(doc.id)
            try:
                flow = script_to_flow(doc.text, doc.name)
                check_structure(flow)
                doc.dirty = ""
            except (ScriptError, ValueError, TypeError, IndexError, OverflowError, RecursionError):
                flow = Flow.blank(doc.name)
                doc.dirty = "script"
            flow.id = doc.id
            flow.name = doc.name = unique_name(ws, doc.name)
            ws.flows.append(flow)
            ws.scripts.append(doc)
    ws.workflow_version = 1
    select(ws, ws.flow(active) or ws.flows[0])


def _retain_layout(previous, current):
    matcher = SequenceMatcher(
        None, [n.type for n in previous.nodes], [n.type for n in current.nodes], autojunk=True
    )
    if matcher.ratio() < 0.7:
        return
    kept = set()
    for i, j, size in matcher.get_matching_blocks():
        for k in range(size):
            old, node = previous.nodes[i + k], current.nodes[j + k]
            node.x, node.y = old.x, old.y
            node.breakpoint = old.breakpoint
            kept.add(node.id)
    occupied = defaultdict(list)

    def place(n, adjust):
        bucket = int(n.x // 220)
        if adjust:
            while any(
                abs(other.y - n.y) < 150 and abs(other.x - n.x) < 220
                for b in (bucket - 1, bucket, bucket + 1)
                for other in occupied[b]
            ):
                n.y += 180
        occupied[bucket].append(n)

    for n in current.nodes:
        if n.id in kept:
            place(n, False)
    for n in current.nodes:
        if n.id not in kept:
            place(n, True)


def compile_draft(ws, flow):
    doc = ws.script(flow.id)
    if doc.dirty != "script":
        return False
    draft = script_to_flow(doc.text, flow.name)
    check_structure(draft)
    if not re.search(r"(?m)^\s*graph 1\s*$", doc.text):
        _retain_layout(flow, draft)
    flow.nodes, flow.edges = draft.nodes, draft.edges
    doc.dirty = ""
    return True


def _adopt_lines(flow, other, mapping):
    nodes = other.node_map()
    for node in flow.nodes:
        node.line = nodes[mapping[node.id]].line


def _comments(source):
    comments = []
    for raw in source.splitlines():
        if raw.lstrip().startswith(("#", "//")) and not raw.lstrip().startswith("#@ "):
            comments.append(raw.strip())
    return comments


def render(ws, flow, *, force=False):
    doc = ws.script(flow.id)
    if doc.dirty != "graph" and not force:
        return doc.text
    if doc.text and not force:
        try:
            previous = script_to_flow(doc.text, flow.name)
            mapping = graph_mapping(flow, previous)
            if mapping:
                _adopt_lines(flow, previous, mapping)
                doc.dirty = ""
                return doc.text
        except (ScriptError, ValueError, TypeError, IndexError, OverflowError, RecursionError):
            pass
    script = flow_to_script(flow)
    comments = _comments(doc.text)
    if comments:
        script = "\n".join(comments) + "\n" + script
    other = script_to_flow(script, flow.name)
    mapping = graph_mapping(flow, other)
    if mapping:
        _adopt_lines(flow, other, mapping)
    elif len(flow.nodes) == len(other.nodes):
        for n, ref in zip(flow.nodes, other.nodes):
            n.line = ref.line
    doc.text = script
    doc.dirty = ""
    return script
