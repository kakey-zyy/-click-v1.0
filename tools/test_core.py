"""Headless checks for the automation core. Run with the project venv."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.automation.flow import Flow
from app.scripting.convert import flow_to_script, script_to_flow
from app.scripting.interpreter import ScriptInterpreter, eval_numeric
from app.scripting.parser import parse_script
from app.workspace import Macro, MacroAction, SyncConfig, Workspace

SAMPLE = """
# 示例
set $n = 0
loop 3 {
    if find "ore.png" 0.85 {
        click_match 0 6
        set $n = $n + 1
        log "hit {n}"
    } else {
        wait 100 20
    }
}
while $n < 3 {
    key space
    set $n = $n + 1
}
if chance 50 {
    area_click 10 20 100 80
} else {
    click 5 6 right
}
stop
"""


class FakeRuntime:
    def __init__(self) -> None:
        self.variables: dict[str, str] = {}
        self.last_match = None
        self.actions: list[str] = []
        self.logs: list[str] = []
        self.stopped_flag = False

    def stopped(self):
        return self.stopped_flag

    def interpolate(self, text):
        for name, value in self.variables.items():
            text = text.replace("{" + name + "}", str(value))
        return text

    def get_number(self, text, default=0.0):
        try:
            return float(text)
        except (TypeError, ValueError):
            return default

    def find(self, template, threshold=0.85, grayscale=True, region=None):
        self.last_match = (10, 20)
        return True

    def click(self, x, y, button="left", jitter=0):
        self.actions.append(("click", int(x), int(y), button))
        return True

    def click_match(self, ox=0, oy=0, button="left", jitter=0):
        self.actions.append(("click_match", ox, oy, button))
        return True

    def area_click(self, region=None, button="left", jitter=0):
        self.actions.append(("area_click", button))
        return True

    def key(self, combo, mode="tap", hold_ms=500):
        self.actions.append(("key", combo, mode))
        return True

    def text(self, value):
        self.actions.append(("text", value))
        return True

    def sleep(self, ms, jitter=0):
        return True

    def log(self, message):
        self.logs.append(str(message))

    def log_limited(self, key, message, interval=3.0):
        self.logs.append(str(message))


def test_parser() -> None:
    program = parse_script(SAMPLE)
    assert len(program.statements) == 5, [s.kind for s in program.statements]
    print("[ok] parser")


def test_interpreter() -> None:
    runtime = FakeRuntime()
    interpreter = ScriptInterpreter(runtime)
    interpreter.run(
        parse_script(
            "set $n = 1\nset $n = $n + 1\n"
            'if $n == 2 {\n    log "ok"\n} else {\n    log "bad"\n}\n'
            "loop 3 {\n    set $n = $n + 1\n}\n"
            'log "{n}"\n'
        )
    )
    assert runtime.logs[0] == "ok", runtime.logs
    assert runtime.variables["n"] == "5", runtime.variables
    assert eval_numeric("1 + 2 * 3", {}) == 7.0
    assert eval_numeric("$x + 1", {"x": "4"}) == 5.0
    print("[ok] interpreter")


def test_conversion() -> None:
    flow = script_to_flow(SAMPLE, "转换测试")
    assert any(node.type == "find" for node in flow.nodes)
    assert any(node.type == "loop" for node in flow.nodes)
    assert any(node.type == "end_loop" for node in flow.nodes)
    assert len(flow.edges) >= 8
    text = flow_to_script(flow)
    parse_script(text)  # must stay parseable
    again = script_to_flow(text, "再次转换")
    parse_script(flow_to_script(again))
    print(f"[ok] conversion ({len(flow.nodes)} nodes, {len(flow.edges)} edges)")


def test_workspace() -> None:
    workspace = Workspace()
    workspace.ensure_defaults()
    workspace.macros.append(Macro(name="采集宏", trigger="f6", actions=[MacroAction("key", {"combo": "f"})]))
    workspace.sync = SyncConfig(enabled=True, hwnds=[1, 2], titles=["a", "b"], mode="message")
    restored = Workspace.from_dict(workspace.to_dict())
    assert restored.flows and restored.flows[0].nodes
    assert restored.macros[0].trigger == "f6"
    assert restored.sync.enabled and restored.sync.hwnds == [1, 2]
    assert restored.active_flow_id
    print("[ok] workspace serialization")


def test_blank_flow() -> None:
    flow = Flow.blank("空")
    assert flow.start_node() is not None
    assert Flow.from_dict(flow.to_dict()).start_node() is not None
    print("[ok] blank flow")


def test_flow_execution() -> None:
    from app.automation.runner import FlowRunner

    script = (
        "set $n = 0\n"
        "loop 3 {\n"
        "    set $n = $n + 1\n"
        "    if $n == 2 {\n"
        '        log "two"\n'
        "    } else {\n"
        '        log "other"\n'
        "    }\n"
        "    click 10 20\n"
        "}\n"
        "while $n < 5 {\n"
        "    set $n = $n + 1\n"
        "}\n"
        'log "end {n}"\n'
        "stop\n"
    )
    flow = script_to_flow(script, "执行测试")
    runtime = FakeRuntime()
    runner = FlowRunner()
    loops: list = []
    node = flow.start_node()
    steps = 0
    while node is not None and steps < 500:
        steps += 1
        port, override = runner._execute(flow, runtime, node, loops)
        if override is not None:
            node = flow.get_node(override)
        elif port is None:
            node = None
            break
        else:
            nxt = flow.next_id(node.id, port)
            node = flow.get_node(nxt) if nxt else None
    assert node is None, "flow did not stop"

    expected = FakeRuntime()
    ScriptInterpreter(expected).run(parse_script(script))
    assert runtime.logs == expected.logs, (runtime.logs, expected.logs)
    assert runtime.actions == expected.actions, (runtime.actions, expected.actions)
    assert runtime.variables == expected.variables, (runtime.variables, expected.variables)
    print(f"[ok] flow execution matches interpreter ({steps} steps)")


def test_click_count_export() -> None:
    flow = Flow.blank("连点")
    start = flow.start_node()
    click = flow.add_node("click", 300, 60)
    assert start and click
    click.params.update({"target": "point", "x": 12, "y": 34, "count": 3})
    flow.set_edge(start.id, "out", click.id)
    text = flow_to_script(flow)
    assert "click 12 34 left times 3" in text, text
    result = script_to_flow(text)
    assert len(result.nodes) == 2
    assert result.nodes[1].params == click.params
    runtime = FakeRuntime()
    delays = []
    runtime.sleep = lambda ms: delays.append(ms) or True
    ScriptInterpreter(runtime).run(parse_script(text))
    assert runtime.actions == [("click", 12, 34, "left")] * 3
    assert delays == [150, 150], delays
    print("[ok] click count export")


if __name__ == "__main__":
    test_parser()
    test_interpreter()
    test_conversion()
    test_workspace()
    test_blank_flow()
    test_flow_execution()
    test_click_count_export()
    print("all core checks passed")
