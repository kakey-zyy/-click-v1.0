"""Map LCA Studio built-in cards and legacy LCA JSON to native nodes.

This adapter interprets data fields only. Third-party code, plugins, binary
recordings and system instructions are never executed on import.
"""

from __future__ import annotations
from collections import defaultdict
import math
import re
from pathlib import PurePosixPath
from ..automation.flow import Flow
from ..automation.graph import arrange, check_structure
from ..i18n import tr
from ..keycodes import parse_combo
from .lca import color_spec
from .parser import ScriptError


def require(ok, detail):
    if not ok:
        raise ValueError(tr("暂不支持的卡片选项：{0}", detail))


def number(val):
    return round(float(val))


def ms(val):
    return round(float(val) * 1000)


def point(pos):
    if isinstance(pos, dict):
        return number(pos["x"]), number(pos["y"])
    if isinstance(pos, str):
        pos = re.split("[,， ]+", pos.strip(" ()"))
    return number(pos[0]), number(pos[1])


def rect(area):
    if isinstance(area, dict):
        return [
            *point(area),
            number(area.get("w", area.get("width"))),
            number(area.get("h", area.get("height"))),
        ]
    return [number(v) for v in area]


def button(val):
    value = {"左键": "left", "中键": "middle", "右键": "right"}.get(val, val)
    require(value in ("left", "right", "middle"), value)
    return value


def variable(value):
    name = str(value).strip().lstrip("$")
    require(name.isidentifier(), name)
    return name


def image(value):
    if isinstance(value, (tuple, list)):
        require(1 <= len(value) <= 64, "templates")
        return "|".join(dict.fromkeys(image(item) for item in value))
    if isinstance(value, dict):
        value = value.get("path", value.get("file", ""))
    require(bool(value), "template")
    return PurePosixPath(str(value).replace("\\", "/")).name


def keyboard(combo, hold=0, count=1, interval=100):
    combo = combo.strip()
    require(parse_combo(combo) is not None, combo)
    data = dict(combo=combo, count=int(count), interval=max(20, number(interval)))
    if hold:
        data.update(mode="hold", hold_ms=max(20, number(hold)))
    return "key", data


def click_offset(p):
    mode = p.get("click_position_mode", "exact")
    x = y = jitter = 0
    if mode in ("fixed_offset", "offset_then_random"):
        x, y = number(p.get("offset_x", 0)), number(p.get("offset_y", 0))
    if mode in ("random_offset", "offset_then_random"):
        jitter = number(p.get("random_offset_x", 0))
        require(jitter == number(p.get("random_offset_y", 0)), "random_offset_y")
    require(mode in ("fixed_offset", "random_offset", "offset_then_random", "exact", "center"), mode)
    return x, y, jitter


def studio(card, p, i, notices):
    """Return an ordered main chain and additional success-only actions."""
    kind = card.removeprefix("builtin.")
    action = p.get("action_type")
    yes = []
    if kind == "delay_wait":
        if p.get("wait_mode", "fixed") == "random":
            lo, hi = sorted([number(p.get("min_ms", 0)), number(p.get("max_ms", 1000))])
            return [("wait", dict(ms=lo, jitter=hi - lo))], yes
        return [("wait", dict(ms=number(p.get("wait_ms", 0))))], yes
    if kind == "keyboard_action":
        action = action or "press"
        if action == "text":
            return [
                ("type", dict(text=str(p.get("text", "")), interval=number(p.get("char_interval_ms", 20))))
            ], yes
        require(action in ("press", "combo", "hold"), action)
        hold = p.get("hold_ms", 500) if action == "hold" else 0
        return [
            keyboard(
                p["combo" if action == "combo" else "key"],
                hold,
                p.get("repeat_count", 1),
                p.get("repeat_interval_ms", 100),
            )
        ], yes
    if kind == "mouse_action":
        action = action or "click"
        btn = button(p.get("mouse_button", "left"))
        if action == "drag":
            x, y = point(p["drag_start"])
            a, b = point(p["drag_end"])
            return [
                ("drag", dict(x=x, y=y, x2=a, y2=b, ms=number(p.get("drag_duration_ms", 250)), button=btn))
            ], yes
        if action == "relative_move":
            return [
                ("move", dict(x=number(p.get("rel_dx", 0)), y=number(p.get("rel_dy", 0)), relative=True))
            ], yes
        require(not p.get("click_in_place") and not p.get("scroll_in_place"), "in_place")
        if action == "percent_click":
            x = "$width*" + str(float(p.get("percent_x", 0.5)))
            y = "$height*" + str(float(p.get("percent_y", 0.5)))
            j = 0
        else:
            x, y = point(p.get("coord", {"x": 0, "y": 0}))
            dx, dy, j = click_offset(p)
            x += dx
            y += dy
        if action == "scroll":
            return [("wheel", dict(x=x, y=y, delta=number(p.get("scroll_delta", -3))))], yes
        if action == "move":
            require(not j, "move jitter")
            return [("move", dict(x=x, y=y))], yes
        require(action in ("click", "double_click", "percent_click"), action)
        count = 2 if action == "double_click" else int(p.get("click_count", 1))
        interval = (
            p.get("double_click_interval_ms", 60)
            if action == "double_click"
            else p.get("click_interval_ms", 80)
        )
        return [
            ("click", dict(x=x, y=y, button=btn, count=count, interval=max(20, number(interval)), jitter=j))
        ], yes
    if kind == "condition":
        c = p.get("cond_type", "counter")
        if c == "counter":
            params = dict(
                kind="counter",
                var=variable(p.get("counter_name") or "counter_" + i),
                value=str(int(p.get("counter_limit", 5))),
                reset=bool(p.get("counter_reset", False)),
            )
        elif c == "var_cmp":
            params = dict(
                kind="var_compare",
                var=variable(p["var_name"]),
                value=str(p.get("var_value", "")),
                op=p.get("var_op", "=="),
            )
        elif c == "time_check":
            params = dict(kind="clock", value=str(p.get("target_time", "08:00")), op=p.get("time_op", ">="))
        elif c == "probability":
            params = dict(kind="chance", percent=number(p.get("prob_percent", 50)))
        elif c == "window_exists":
            params = dict(kind="var_compare", var="hwnd", value="0", op=">")
        else:
            raise ValueError(c)
        return [("condition", params)], yes
    region = rect(p["region"]) if p.get("use_region") else [0, 0, 0, 0]
    if kind == "yolo_detect":
        model = PurePosixPath(str(p.get("model_path", "")).replace("\\", "/")).name
        desired = str(p.get("target_class", "")).strip()
        require(not desired or desired.lstrip("-").isdecimal(), "target_class")
        notices.append(tr("仅使用可信的本地 ONNX 模型。类别 -1 匹配全部。工程包不含模型。"))
        return [
            (
                "detect",
                dict(
                    model=model,
                    threshold=float(p.get("threshold", 0.5)),
                    class_id=int(desired or "-1"),
                    region=region,
                ),
            )
        ], yes
    if kind == "region_change":
        mode = {"wait_change": "change", "wait_still": "still", "check_change": "check"}[
            p.get("detect_mode", "wait_change")
        ]
        return [
            (
                "region_change",
                dict(
                    mode=mode,
                    region=region,
                    threshold=float(p.get("threshold", 0.015)),
                    interval=number(p.get("check_interval_ms", 300)),
                    timeout=number(p.get("timeout_ms", 10000)),
                    still=number(p.get("still_ms", 800)),
                    name=variable(p.get("save_var") or "change"),
                ),
            )
        ], yes
    if kind in ("find_image", "find_color", "ocr"):
        retry = p.get("on_failure") == "retry"
        interval = max(30, number(p.get("retry_interval_ms", 200)))
        if retry:
            require(int(p.get("retry_count", 1)) > 0 and kind != "ocr", "retry")
            notices.append(tr("卡片 {0} 的重试次数已换算为等待超时，请核对。", i))
        timeout = max(0, number(p.get("retry_count", 1))) * interval if retry else 0
        if kind == "find_image":
            data = dict(
                template=image(p.get("templates")),
                threshold=float(p.get("threshold", 0.85)),
                region=region,
                grayscale=False,
            )
            if retry:
                data.update(timeout=timeout, interval=interval)
            spec = ("wait_find" if retry else "find", data)
        elif kind == "find_color":
            require(p.get("color_mode", "single") == "single", "multi")
            color, tol = color_spec(p.get("color_spec"))
            spec = (
                "find_color",
                dict(color=color, tolerance=tol, region=region, timeout=timeout, interval=interval),
            )
        else:
            require(p.get("ocr_mode", "") not in ("number", "num_cmp", "numeric"), "OCR number")
            spec = (
                "ocr",
                dict(
                    text=str(p.get("target_text", "")),
                    region=region,
                    name=variable(p.get("save_var") or "ocr"),
                ),
            )
            notices.append(tr("OCR 使用 Windows 本机识别，结果可能与原项目不同。"))
        mode = p.get("click_mode", "none" if kind == "ocr" else "click")
        if mode != "none":
            require(mode in ("click", "double"), mode)
            dx, dy, j = click_offset(p)
            yes.append(
                (
                    "click",
                    dict(
                        target="match",
                        offset_x=dx,
                        offset_y=dy,
                        jitter=j,
                        button=button(p.get("mouse_button", "left")),
                        count=2 if mode == "double" else 1,
                        interval=60,
                    ),
                )
            )
        return [spec], yes
    raise ValueError(card)


def legacy(t, p, i, notices):
    if t in ("线程起点", "随机跳转"):
        return [("note", {"text": t})], []
    if t == "录制回放":
        from .replay import replay

        require(not p.get("start_from_index"), "start_from_index")
        code = replay(p.get("recorded_actions"), p.get("speed", 1), p.get("loop_count", 1))
        notices.append(tr("录制已转换为顺序动作，同时发生的操作和路径可能有差异。"))
        return [("subflow", dict(title=t, source=code))], []
    if t == "延迟":
        if p.get("delay_mode") in ("random", "随机延迟"):
            lo, hi = sorted([ms(p.get("min_delay", 0.5)), ms(p.get("max_delay", 2))])
            return [("wait", dict(ms=lo, jitter=hi - lo))], []
        return [("wait", dict(ms=ms(p.get("fixed_delay", 1))))], []
    if t == "模拟键盘操作":
        if p.get("input_type") == "文本输入":
            require(not p.get("text_groups"), "text_groups")
            steps = [
                (
                    "type",
                    dict(
                        text=str(p.get("text_to_type", "")), interval=ms(p.get("delay_between_keystrokes", 0))
                    ),
                )
            ]
            if p.get("press_enter_after_text"):
                steps.append(keyboard("enter"))
            return steps, []
        keys = [
            s.strip()
            for s in re.split(r"[\n,，;；]+", str(p.get("combo_key_sequence_text", "")))
            if s.strip()
        ]
        require(bool(keys), "combo_key_sequence_text")
        repeats = int(p.get("combo_key_repeat", 1))
        require(1 <= repeats <= 999 and repeats * len(keys) < 3000, "combo_key_repeat")
        steps = []
        for r in range(repeats):
            if r:
                steps.append(("wait", dict(ms=ms(p.get("combo_key_repeat_interval", 0.1)))))
            steps.extend(keyboard(k) for k in keys)
        return steps, []
    if t == "条件控制" and p.get("condition_type") == "计数器判断":
        require(p.get("counter_comparison", ">=") == ">=", "counter_comparison")
        return studio(
            "condition",
            dict(
                cond_type="counter",
                counter_limit=p.get("target_execution_count", 1),
                counter_reset=p.get("enable_counter_reset", False),
            ),
            i,
            notices,
        )
    mode = {"点击指定坐标": "坐标点击", "图片点击": "找图功能", "OCR文字识别": "文字点击"}.get(t)
    if t == "模拟鼠标操作":
        mode = p.get("operation_mode", "坐标点击")
    if mode == "坐标点击":
        require(p.get("coordinate_mode", "客户区坐标") == "客户区坐标", "coordinate_mode")
        require(
            not any(
                p.get(k)
                for k in (
                    "coordinate_random_offset_x",
                    "coordinate_random_offset_y",
                    "random_offset_x",
                    "random_offset_y",
                )
            ),
            "random_offset",
        )
        x = number(p["coordinate_x"]) + number(p.get("coordinate_fixed_offset_x", p.get("fixed_offset_x", 0)))
        y = number(p["coordinate_y"]) + number(p.get("coordinate_fixed_offset_y", p.get("fixed_offset_y", 0)))
        if not p.get("coordinate_enable_click", p.get("enable_click", True)):
            return [("move", dict(x=x, y=y))], []
        action = p.get("coordinate_click_action", p.get("click_action", "完整点击"))
        require(action in ("完整点击", "双击", "click", "double"), action)
        return [
            (
                "click",
                dict(
                    x=x,
                    y=y,
                    button=button(p.get("coordinate_button", p.get("button", "left"))),
                    count=2
                    if action in ("双击", "double")
                    else int(p.get("coordinate_clicks", p.get("clicks", 1))),
                    interval=max(20, ms(p.get("coordinate_interval", p.get("interval", 0.1)))),
                ),
            )
        ], []
    if mode == "鼠标移动":
        x, y = point(p.get("move_end_position", "500,300"))
        notices.append(tr("卡片 {0} 的移动转换为直接到达终点。", i))
        return [("move", dict(x=x, y=y))], []
    if mode == "鼠标滚轮":
        x, y = point(p.get("scroll_start_position", "500,300"))
        delta = int(p.get("scroll_clicks", 1)) * (1 if p.get("scroll_direction") == "向上" else -1)
        return [("wheel", dict(x=x, y=y, delta=delta))], []
    if mode == "鼠标拖拽":
        require(p.get("drag_mode", "简单拖拽") == "简单拖拽", "drag_mode")
        x, y = point(p["drag_start_position"])
        a, b = point(p["drag_end_position"])
        return [
            (
                "drag",
                dict(
                    x=x,
                    y=y,
                    x2=a,
                    y2=b,
                    button=button(p.get("drag_button", "left")),
                    ms=ms(p.get("drag_duration", 1)),
                ),
            )
        ], []
    if mode in ("文字点击", "找图功能"):
        ocr = mode == "文字点击"
        click = (
            p.get("text_enable_click", t != "OCR文字识别")
            if ocr
            else p.get("image_enable_click", p.get("enable_click", True))
        )
        settings = dict(
            templates=p.get("image_path"),
            threshold=float(p.get("confidence", 0.85)),
            target_text=p.get("target_text", ""),
            click_mode="click" if click else "none",
            mouse_button=p.get("button", "left"),
            use_region=p.get("use_recognition_region", False),
            region=[p.get("recognition_region_" + a, 0) for a in ("x", "y", "width", "height")],
            on_failure="retry" if p.get("enable_retry") else "next",
            retry_count=p.get("retry_attempts", 1),
            retry_interval_ms=ms(p.get("retry_interval", 0.2)),
        )
        return studio("ocr" if ocr else "find_image", settings, i, notices)
    raise ValueError(t)


def import_cards(source, name, notices):
    data = source.get("workflow", source)
    old = "cards" in data
    cards = data.get("cards" if old else "nodes")
    edges = data.get("connections" if old else "edges", [])
    if isinstance(cards, dict):
        cards = [dict(row, id=key) for key, row in cards.items()]
    if (
        not isinstance(cards, list)
        or not cards
        or len(cards) > 4000
        or not isinstance(edges, list)
        or len(edges) > 12000
    ):
        raise ValueError(tr("无法识别的工程格式"))
    flow = Flow.blank(name)
    nodes = {}
    entries = []
    outcomes = {}
    links = defaultdict(dict)
    targets = set()
    groups = defaultdict(list)
    random_weights = (
        {str(c.get("id")): (c.get("parameters") or {}).get("random_weights", {}) for c in cards}
        if old
        else {}
    )
    for link in edges:
        a, b = (link["start_card_id"], link["end_card_id"]) if old else (link["from_node"], link["to_node"])
        port = str(link.get("type" if old else "from_port", "next")).lower()
        port = {"success": "ok", "failure": "err", "sequential": "next", "fail": "err"}.get(port, port)
        require(port in ("ok", "err", "next", "random"), port)
        weight = link.get("weight", 1)
        if port == "random":
            weight = (random_weights.get(str(a)) or {}).get(str(b), 1)
        val = float(1 if weight is None else weight)
        require(math.isfinite(val) and 0 <= val < 1e10, "weight")
        groups[str(a), port].append((str(b), val))
        targets.add(str(b))
    branches = {}
    for (src, port), options in groups.items():
        if (src, "random") in groups and port != "random":
            continue
        if port == "random":
            port = "next"
        if not any(w for _, w in options):
            options = [(k, 1.0) for k, _ in options]
        if len(options) > 1:
            require(len(options) <= 256, "weight")
            branches[src, port] = options
            links[src][port] = options[0][0]
        else:
            links[src][port] = options[0][0]

    def chain(specs):
        a = b = None
        for kind, params in specs:
            require(len(flow.nodes) < 5000, "5000")
            n = flow.add_node(kind, 0, 0)
            n.params.update(params)
            if b:
                require("out" in dict(b.definition.outputs), b.type)
                flow.set_edge(b.id, "out", n.id)
            else:
                a = n
            b = n
        return a, b

    errors = []
    for row in cards:
        i = str(row["id"])
        require(i not in nodes, i)
        kind = str(row.get("task_type" if old else "card_id", ""))
        p = row.get("parameters" if old else "params", {}) or {}
        if kind == "线程起点":
            entries.append(i)
        try:
            require(isinstance(p, dict), kind)
            if not old and (str(row.get("edit_mode", "param")).lower() == "code" or row.get("code")):
                from .convert import script_to_flow, flow_to_script

                source = row.get("code", row.get("script"))
                require(isinstance(source, str) and source.strip(), "code")
                require("卡片.停止(" not in source and "卡片.失败(" not in source, "code / stop")
                body = script_to_flow(source)
                steps, positive = [("subflow", dict(title=kind, source=flow_to_script(body)))], []
            else:
                steps, positive = (legacy if old else studio)(kind, p, i, notices)
            head, tail = chain(steps)
            nodes[i] = head.id
            aliases = {
                "on_complete": ("next", "complete_jump_target"),
                "on_success": ("ok", "success_jump_target"),
                "on_failure": ("err", "failure_jump_target"),
            }
            for flag, (port, key) in aliases.items():
                value = p.get(flag)
                if value in ("jump", "跳转", "跳转到卡片"):
                    target = str(p.get(key, p.get(key + "_id", ""))).lstrip("#")
                    require(target.isdecimal(), target)
                    links[i][port] = target
                elif value in ("stop", "停止", "停止工作流"):
                    links[i][port] = None
                elif value in ("thread", "parallel", "start_thread"):
                    raise ValueError(value)
            if "out" in dict(tail.definition.outputs) and "err" in links[i]:
                gate = flow.add_node("condition", 0, 0)
                gate.params.update(kind="var_compare", var="last_ok", op="==", value="1")
                flow.set_edge(tail.id, "out", gate.id)
                tail = gate
            if positive:
                success, last = chain(positive)
                flow.set_edge(tail.id, "success", success.id)
                outcomes[i] = (last, "out", tail, "fail")
            elif tail.type == "condition":
                outcomes[i] = (tail, "true", tail, "false")
            elif len(tail.definition.outputs) == 2:
                outcomes[i] = (tail, "success", tail, "fail")
            else:
                outcomes[i] = (tail, "out", None, None)
        except (
            KeyError,
            TypeError,
            ValueError,
            IndexError,
            AttributeError,
            OverflowError,
            ScriptError,
        ) as exc:
            errors.append(f"#{i} {kind} · {str(exc)[:120]}")
    if errors:
        raise ScriptError(tr("以下卡片无法完整转换，未导入：{0}", "\n" + "\n".join(errors[:20])))
    if not old:
        threads = data.get("threads", [])
        if isinstance(threads, dict):
            threads = list(threads.values())
        entries = [
            str(t.get("entry_node_id", t.get("entry_node")))
            for t in threads
            if t.get("enabled", True) and t.get("entry_node_id", t.get("entry_node")) is not None
        ]
        if not entries and "entry_node_id" in data:
            entries.append(str(data["entry_node_id"]))
    if not entries:
        roots = [key for key in nodes if key not in targets]
        require(len(roots) == 1, "entry_node_id")
        entries = roots
    require(len(entries) in (1, 2) and all(e in nodes for e in entries), "threads / entry_node_id")
    for (src, port), options in branches.items():
        require(all(k in nodes for k, _ in options), "weight")
        options = [(k, w) for k, w in options if w > 0]
        last_key, last_weight = options[-1]
        dest = nodes[last_key]
        for key, w in reversed(options[:-1]):
            n = flow.add_node("condition", 0, 0)
            n.params.update(kind="chance", percent=100 * w / (w + last_weight))
            flow.set_edge(n.id, "true", nodes[key])
            flow.set_edge(n.id, "false", dest)
            dest = n.id
            last_weight += w
        token = "!weighted-" + src + "-" + port
        require(token not in nodes, token)
        nodes[token] = dest
        links[src][port] = token
    flow.set_edge(flow.start_node().id, "out", nodes[entries[0]])
    for i, outputs in links.items():
        require(i in nodes, i)
        positive, ok, negative, err = outcomes[i]
        for source_node, port, key in [(positive, ok, "ok"), (negative, err, "err")]:
            dst = outputs.get(key, outputs.get("next"))
            if not source_node or dst is None:
                continue
            require(dst in nodes, dst)
            if source_node.id == nodes[dst]:
                via = flow.add_node("wait", 0, 0)
                via.params["ms"] = 1
                flow.set_edge(source_node.id, port, via.id)
                flow.set_edge(via.id, "out", nodes[dst])
            else:
                flow.set_edge(source_node.id, port, nodes[dst])
    check_structure(flow)
    arrange(flow)
    if len(entries) == 2:
        import copy
        from .convert import flow_to_script

        def branch(entry):
            graph = copy.deepcopy(flow)
            graph.set_edge(graph.start_node().id, "out", nodes[entry])
            children = defaultdict(list)
            for link in graph.edges:
                children[link.src].append(link.dst)
            todo = [graph.start_node().id]
            seen = set()
            while todo:
                nid = todo.pop()
                if nid in seen:
                    continue
                seen.add(nid)
                todo.extend(children[nid])
            graph.nodes = [n for n in graph.nodes if n.id in seen]
            graph.edges = [e for e in graph.edges if e.src in seen]
            arrange(graph)
            return flow_to_script(graph)

        a, b = map(branch, entries)
        flow = Flow.blank(name)
        node = flow.add_node("subflow", 340, 60)
        node.params.update(title=name, parallel=True, source=a, second=b)
        flow.set_edge(flow.start_node().id, "out", node.id)
        notices.append(tr("两个入口已转为同一目标上的并行分支，请检查窗口分配。"))
    notices.append(tr("已转换 LCA 卡片。运行前请核对坐标、模板、分支和间隔。"))
    return flow
