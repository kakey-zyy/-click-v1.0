"""Workflow conversion, storage and import tests. No user data or physical input."""

from __future__ import annotations
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile
import cv2
import numpy as np

TEMP = tempfile.TemporaryDirectory()
os.environ["FOXHOLE_CLICKER_DATA"] = TEMP.name
from app import workflows, storage
from app.automation.flow import Flow, NODE_DEFS
from app.automation.graph import inspect_flow
from app.automation.runtime import Runtime
from app.automation.sink import RuntimeTarget, InputSink
from app.automation.detection import decode
from app.config import TEMPLATE_DIR, WORKSPACE_FILE
from app.project_io import save_package, load_project, same_graph, from_macro
from app.scripting.convert import script_to_flow, flow_to_script
from app.scripting.interpreter import ScriptInterpreter
from app.scripting.parser import parse_script, ScriptError
from app.workspace import Workspace, Macro, MacroAction


class Fake(InputSink):
    def __init__(self):
        self.actions = []

    def click(self, *args):
        self.actions.append(("click", *args))
        return True

    def key_tap(self, *args):
        self.actions.append(("key", *args))
        return True

    def pointer(self, *args):
        self.actions.append(("pointer", *args))
        return True

    def text(self, value):
        self.actions.append(("text", value))
        return True


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(dir=TEMP.name))
        self.messages = []
        self.sink = Fake()
        self.rt = Runtime(RuntimeTarget(self.sink, 0), self.messages.append)
        self.rt.client_size = lambda: (600, 400)
        self.rt.variables.update(width="600", height="400")

    def run_text(self, text):
        ScriptInterpreter(self.rt).run(parse_script(text))
        return self.messages

    def roundtrip(self, f):
        script = flow_to_script(f)
        again = script_to_flow(script)
        self.assertTrue(same_graph(f, again), (f.to_dict(), script))
        return script

    def test_entire_catalogue(self):
        for kind in NODE_DEFS:
            with self.subTest(kind=kind):
                graph = Flow.blank()
                if kind != "start":
                    node = graph.add_node(kind, 340, 60)
                    graph.set_edge(graph.start_node().id, "out", node.id)
                self.roundtrip(graph)
                self.roundtrip(Flow.from_dict(graph.to_dict()))

    def test_structured(self):
        text = """# start
set $n = 0
loop 3 50 {
    if not $n == 2 {
        click 35 50 left times 2 every 40 jitter 1
    } else {
        hold ctrl+f 45
    }
    set $n = $n + 1
}
while $n < 5 {
    set $n = $n + 1
}
if not false {
    log "done {n}"
}
"""
        graph = script_to_flow(text)
        self.assertEqual(len({(n.x, n.y) for n in graph.nodes}), len(graph.nodes))
        script = self.roundtrip(graph)
        self.assertEqual(self.run_text(script), ["done 5"])
        self.assertEqual(len(self.sink.actions), 5)
        self.assertEqual(self.sink.actions[-1], ("key", "ctrl+f", 45))

    def test_back_edge_and_detached(self):
        f = script_to_flow('set $i = 0\nset $i = $i + 1\nif $i < 3 {\n    log "$i"\n} else {\n    stop\n}')
        f.set_edge(f.nodes[4].id, "out", f.nodes[2].id)
        f.add_node("note", 44, 320).params.update(text="preserve detached notes")
        f.nodes[2].breakpoint = True
        text = self.roundtrip(f)
        self.assertTrue(text.startswith("graph 1"))
        self.assertTrue(script_to_flow(text).nodes[2].breakpoint)
        self.assertEqual(self.run_text(text), ["1", "2"])

    def test_quotes_and_paths(self):
        f = Flow.blank()
        n = f.add_node("log", 20, 20)
        n.params["message"] = '  //A "x" # {text} \\n\n\t$foo'
        f.set_edge(f.start_node().id, "out", n.id)
        text = self.roundtrip(f)
        self.assertEqual(self.run_text(text), [n.params["message"]])
        n.params["message"] = "two words · 🎵"
        self.roundtrip(f)

    def test_no_invalid_coordinates(self):
        for bad in [
            "click x 3",
            "click 2.4.2 1",
            "drag 1 2 3",
            "break",
            "loop 1 {\n}",
            "hold ??? 20",
            "wait inf",
            "if found typo {\nstop\n}",
        ]:
            with self.subTest(bad=bad), self.assertRaises((ScriptError, ValueError)):
                script_to_flow(bad)
        with self.assertRaises(ScriptError):
            self.run_text("click $typo 10")
        self.assertEqual(self.sink.actions, [])

    def test_nested(self):
        text = 'set $x = 1\ncall "a" "set $x = $x + 1"\nparallel "b" "set $x = 5\\nlog \\"$x\\"" "set $x = 7\\nlog \\"$x\\""\nlog "$x"'
        s = self.roundtrip(script_to_flow(text))
        self.run_text(s)
        self.assertCountEqual(self.messages[:2], ["[1] 5", "[2] 7"])
        self.assertEqual(self.messages[-1], "2")

    def test_expression_area(self):
        f = script_to_flow("area_click $width/2 10 1 1 left\nmove $width/2 $height/2")
        self.run_text(self.roundtrip(f))
        self.assertEqual(self.sink.actions[0][1:3], (300, 10))
        self.assertEqual(self.sink.actions[1][2], (300, 200))

    def test_migrate_and_restore(self):
        old = Flow.blank("same")
        data = dict(
            active_mode="script",
            active_script_id="abc",
            flows=[old.to_dict()],
            scripts=[dict(id="abc", name="same", text="???"), dict(id=old.id, name="same", text="log 123")],
        )
        ws = Workspace.from_dict(data)
        self.assertEqual(ws.active_mode, "workflow")
        self.assertEqual(ws.active_flow_id, "abc")
        self.assertEqual(len({n.id for n in ws.flows}), 3)
        self.assertEqual(len({n.name for n in ws.flows}), 3)
        again = Workspace.from_dict(ws.to_dict())
        self.assertEqual(ws.to_dict(), again.to_dict())
        self.assertEqual(again.script("abc").text, "???")
        self.assertEqual(again.script("abc").dirty, "script")

    def test_storage_backup(self):
        self.assertEqual(WORKSPACE_FILE.parent, Path(TEMP.name))
        data = json.dumps({"active_mode": "flow", "flows": [Flow.blank().to_dict()]})
        WORKSPACE_FILE.write_text(data, encoding="utf8")
        ws = storage.load_workspace()
        storage.save_workspace(ws)
        self.assertEqual(WORKSPACE_FILE.with_name("workspace.before-workflows.json").read_text("utf8"), data)
        self.assertEqual(storage.load_workspace().active_mode, "workflow")

    def test_draft_is_transactional(self):
        ws = Workspace()
        ws.ensure_defaults()
        src = '# heading\nlog "a"\n'
        f = workflows.add_script(ws, src, "one")
        doc = ws.script(f.id)
        f.nodes[1].y = 740
        doc.dirty = "graph"
        self.assertEqual(workflows.render(ws, f), src)
        doc.text = "if bad"
        doc.dirty = "script"
        before = f.to_dict()
        with self.assertRaises(ScriptError):
            workflows.compile_draft(ws, f)
        self.assertEqual(f.to_dict(), before)
        doc.text = 'log "new"'
        workflows.compile_draft(ws, f)
        self.assertEqual(f.nodes[1].y, 740)
        self.assertEqual(f.nodes[1].params["message"], "new")

    def test_image_package(self):
        image = np.full((41, 32, 3), 155, np.uint8)
        template = TEMPLATE_DIR / "left.png"
        template.write_bytes(cv2.imencode(".png", image)[1].tobytes())
        text = '# test\nif find "left.png" 0.9 {\n    click_match 3 2\n}'
        flow = script_to_flow(text, "sample")
        flow.nodes[1].x = 754
        flow.nodes[1].breakpoint = True
        out = self.tmp / "example.zip"
        self.assertFalse(save_package(out, flow, text))
        imported = load_project(out)
        self.assertEqual(imported.text, text)
        self.assertTrue(imported.flow.nodes[1].breakpoint)
        self.assertEqual(imported.flow.nodes[1].x, 754)
        other = cv2.imencode(".png", 255 - image)[1].tobytes()
        template.write_bytes(other)
        renamed = load_project(out)
        self.assertEqual(template.read_bytes(), other)
        name = renamed.flow.nodes[1].get("template")
        self.assertNotEqual(name, template.name)
        self.assertEqual((TEMPLATE_DIR / name).read_bytes(), cv2.imencode(".png", image)[1].tobytes())
        self.assertTrue(renamed.notices)

    def test_bad_import(self):
        for i, name in enumerate(("../unsafe.png", "C:/fake.png", "/boss.txt")):
            out = self.tmp / f"{i}.zip"
            with ZipFile(out, "w") as z:
                z.writestr("workflow.json", json.dumps(Flow.blank().to_dict()))
                z.writestr(name, b"123")
            with self.assertRaises(ValueError):
                load_project(out)
        p = self.tmp / "demo.json"
        p.write_text(json.dumps({"nodes": [{"id": 1, "card_id": "builtin.window_element"}], "edges": []}))
        with self.assertRaises(ScriptError):
            load_project(p)

    def test_template_set(self):
        from app.scripting.export_lca import export_lca

        rng = np.random.default_rng(3)
        a, b = [rng.integers(0, 255, (18, 26, 3), dtype=np.uint8) for i in range(2)]
        for img, name in ((a, "first.png"), (b, "second.png")):
            (TEMPLATE_DIR / name).write_bytes(cv2.imencode(".png", img)[1].tobytes())
        frame = np.zeros((60, 70, 3), np.uint8)
        frame[10:28, 20:46] = b
        with (
            patch.object(self.rt, "_capture_manager") as cap,
            patch("app.winapi.is_minimized", return_value=False),
        ):
            cap.return_value.capture.return_value = frame
            code = 'if find "first.png|second.png" 0.95 {\n    click_match 0 0\n}'
            self.run_text(export_lca(code))
            self.assertEqual(self.rt.variables["template"], "second.png")
            self.assertEqual(self.rt.last_match, (33, 19))
            self.assertEqual(cap.return_value.capture.call_count, 1)
            path = self.tmp / "images.zip"
            save_package(path, script_to_flow(code), code)
            with ZipFile(path) as a:
                self.assertEqual(len(a.namelist()), 3)
            self.assertEqual(load_project(path).text, code)

    def test_replay(self):
        p = self.tmp / "replay.json"
        p.write_text(
            json.dumps(
                [
                    dict(type="key_press", key="ctrl_l", time=0),
                    dict(type="key_press", key="c", time=0.005),
                    dict(type="key_release", key="c", time=0.01),
                    dict(type="key_release", key="ctrl_l", time=0.015),
                    dict(type="mouse_click", x=5, y=9, pressed=True, time=0.02),
                    dict(type="mouse_click", x=5, y=9, pressed=False, time=0.03),
                ]
            )
        )
        project = load_project(p)
        self.run_text(project.text)
        self.assertEqual(self.sink.actions, [("key", "ctrl+c", 30), ("click", 5, 9, "left", 0)])

    def test_weighted_and_parallel(self):
        from app.scripting.cards import import_cards

        data = dict(
            cards=[
                dict(id=1, task_type="线程起点"),
                dict(id=2, task_type="随机跳转", parameters={"random_weights": {"3": 1, "4": 3}}),
                dict(id=3, task_type="延迟", parameters={"fixed_delay": 1}),
                dict(id=4, task_type="延迟", parameters={"fixed_delay": 2}),
            ],
            connections=[
                dict(start_card_id=1, end_card_id=2),
                *[dict(start_card_id=2, end_card_id=end, type="random") for end in (3, 4)],
            ],
        )
        graph = import_cards(data, "test", [])
        self.assertIn("if chance 25", self.roundtrip(graph))
        data["cards"].append(dict(id=5, task_type="线程起点"))
        data["connections"].append(dict(start_card_id=5, end_card_id=4))
        self.assertIn("parallel", self.roundtrip(import_cards(data, "test", [])))

    def test_native_condition_cards(self):
        source = {
            "threads": [{"entry_node_id": 1}],
            "nodes": [
                {
                    "id": 1,
                    "card_id": "builtin.condition",
                    "params": {"cond_type": "probability", "prob_percent": 100},
                },
                {
                    "id": 2,
                    "card_id": "builtin.mouse_action",
                    "params": {"action_type": "double_click", "coord": {"x": 12, "y": 26}},
                },
                {
                    "id": 3,
                    "card_id": "builtin.keyboard_action",
                    "params": {"action_type": "combo", "combo": "ctrl+c"},
                },
            ],
            "edges": [
                {"from_node": 1, "from_port": "ok", "to_node": 2},
                {"from_node": 1, "from_port": "err", "to_node": 3},
            ],
        }
        path = self.tmp / "studio.zip"
        with ZipFile(path, "w") as z:
            z.writestr("studio/project.toml", 'name = "Studio test"')
            z.writestr("studio/workflow.json", json.dumps(source))
        project = load_project(path)
        self.assertEqual(project.flow.name, "Studio test")
        self.run_text(self.roundtrip(project.flow))
        self.assertEqual(self.sink.actions, [("click", 12, 26, "left", 0)] * 2)

    def test_lca_container(self):
        sys.path.insert(0, str(Path(__file__).parent / "LCA-Reader"))
        try:
            from app_core.lca_format.container import seal_lca_bytes

            data = {
                "workflow": {
                    "cards": [
                        {"id": 1, "task_type": "线程起点"},
                        {"id": 2, "task_type": "延迟", "parameters": {"fixed_delay": 0.04}},
                        {
                            "id": 3,
                            "task_type": "模拟键盘操作",
                            "parameters": {"input_type": "键盘按键", "combo_key_sequence_text": "f4"},
                        },
                    ],
                    "connections": [
                        {"start_card_id": a, "end_card_id": a + 1, "type": "sequential"} for a in (1, 2)
                    ],
                }
            }
            blob = seal_lca_bytes(
                {
                    "workflows/main.json": json.dumps(data).encode(),
                    "assets/ignored.py": b"raise RuntimeError()",
                }
            )
            p = self.tmp / "example.lca"
            p.write_bytes(blob)
            imported = load_project(p)
            self.assertEqual(imported.flow.nodes[2].get("ms"), 40)
            self.run_text(self.roundtrip(imported.flow))
            self.assertEqual(self.sink.actions, [("key", "f4", 30)])
            self.assertEqual(p.read_bytes(), blob)
        finally:
            sys.path.pop(0)

    def test_lca_script(self):
        source = """日志.信息("测试")
循环 i 从 1 到 3:
    日志.信息("第 " .. i .. " 轮")
    如果 i == 2:
        鼠标.双击(0.5, 0.5, { 比例 = 真, 间隔毫秒 = 80 })
键盘.组合键("Ctrl+A")
等待.毫秒(2)
卡片.成功("完成")"""
        flow = script_to_flow(source)
        self.run_text(self.roundtrip(flow))
        self.assertEqual(self.messages, ["测试", "第 1 轮", "第 2 轮", "第 3 轮", "完成"])
        self.assertEqual(self.sink.actions[0][1:3], (300, 200))
        self.assertEqual(self.sink.actions[-1][1], "Ctrl+A")
        with self.assertRaises(ScriptError) as error:
            script_to_flow('日志.信息("test")\n未知.运行("test")')
        self.assertEqual(error.exception.line, 2)

    def test_chinese_export(self):
        from app.scripting.export_lca import export_lca

        example = "loop 3 {\n drag 1 2 3 4 250 left\n click 4 5 right times 2\n wait 300 50\n}\nkey ctrl+c\nhold b 75\nstop"
        result = export_lca(example)
        self.assertIn("鼠标.双击", result)
        self.assertTrue(same_graph(script_to_flow(result), script_to_flow(example)))
        finding = export_lca('wait_find "target.png" 5000 200 0.85\nif found {\nclick_match\n}')
        self.assertTrue(any(n.type == "wait_find" for n in script_to_flow(finding).nodes))
        with self.assertRaises(ScriptError):
            export_lca("click $width $height")

    def test_pixels(self):
        frame = np.zeros((45, 70, 3), np.uint8)
        frame[10, 14] = [255, 32, 100]
        self.rt.frame = lambda r: (frame, 100, 150)
        self.run_text('find_color "#6420FF" 0\nif found {\nclick_match\n}')
        self.assertEqual(self.rt.last_match, (114, 160))
        self.assertEqual(self.sink.actions[0][1:3], (114, 160))
        self.rt.frame = lambda r: (frame[10:11, 14:15], 0, 0)
        self.run_text("pixel $name 14 10")
        self.assertEqual(self.rt.variables["name"], "#6420FF")
        other = 255 - frame
        sofar = iter([frame, other])
        self.rt.frame = lambda r: (next(sofar), 0, 0)
        self.run_text('if region_change check 0.05 1000 30 60 {\nlog "yes"\n}')
        self.assertEqual(self.messages[-1], "yes")

    def test_detector(self):
        for kind, array in [
            ("v8", np.array([[[32], [32], [16], [16], [0.2], [0.93]]])),
            ("v5", np.array([[[32, 32, 16, 16, 0.92, 0.2, 0.95]]])),
            ("nms", np.array([[[24, 24, 40, 40, 0.9, 1]]])),
        ]:
            self.assertEqual(decode(array, kind, 0.4, 0, 12, 160, 100, 0.7, 1)[:3], (80, 50, 1))
            self.assertIsNone(decode(array, kind, 0.4, 0, 12, 160, 100, 0.7, 0))
            self.assertIsNone(decode(array, kind, 0.4, 0, 12, 160, 100, 0.99, -1))

    def test_macro(self):
        macro = Macro(
            name="macro",
            actions=[MacroAction("wait", dict(ms=20)), MacroAction("hold", dict(combo="shift+j", ms=120))],
        )
        flow = from_macro(macro)
        self.assertFalse(inspect_flow(flow))
        self.run_text(self.roundtrip(flow))
        self.assertEqual(self.sink.actions, [("key", "shift+j", 120)])

    def test_ocr_local(self):
        from app.automation.ocr import recognize
        from winrt.windows.media.ocr import OcrEngine

        if not list(OcrEngine.available_recognizer_languages):
            self.skipTest("No Windows OCR language")
        frame = np.full((150, 480, 3), 255, np.uint8)
        cv2.putText(frame, "ABC 123", (20, 95), cv2.FONT_HERSHEY_SIMPLEX, 2, (0, 0, 0), 3, cv2.LINE_AA)
        text, match = recognize(frame, "", "123")
        self.assertIn("123", text)
        self.assertTrue(150 <= match[0] <= 270)
        self.rt.frame = lambda r: (frame, 15, 35)
        self.run_text('ocr "123" $text')
        self.assertEqual(self.rt.last_match, (match[0] + 15, match[1] + 35))


if __name__ == "__main__":
    unittest.main(verbosity=2)
