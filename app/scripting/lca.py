"""Import a subset of Chinese LCA card scripts, without evaluating code."""

from __future__ import annotations
import ast
import re
from pathlib import PurePosixPath
from app.i18n import tr
from .parser import ScriptError
from .wiring import compact


def _error(line, source):
    raise ScriptError(tr("不支持的 LCA 语句：{0}", str(source)[:105]), line)


def _literal(node, line):
    if isinstance(node, ast.Constant) and type(node.value) in (str, int, float):
        return node.value
    if isinstance(node, ast.Name) and node.id in ("真", "假"):
        return node.id == "真"
    if (
        isinstance(node, ast.UnaryOp)
        and isinstance(node.op, ast.USub)
        and isinstance(node.operand, ast.Constant)
    ):
        return -node.operand.value
    _error(line, ast.unparse(node))


def _num(node, line):
    if isinstance(node, ast.Name):
        return "$" + node.id
    if isinstance(node, ast.Attribute) and node.attr in ("x", "y"):
        return "$match_" + node.attr
    if isinstance(node, ast.BinOp) and type(node.op) in (ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Mod):
        op = {ast.Add: "+", ast.Sub: "-", ast.Mult: "*", ast.Div: "/", ast.Mod: "%"}[type(node.op)]
        return "(" + _num(node.left, line) + op + _num(node.right, line) + ")"
    n = _literal(node, line)
    if not isinstance(n, (int, float)):
        _error(line, n)
    return str(n)


def _name(call):
    if (
        isinstance(call, ast.Call)
        and isinstance(call.func, ast.Attribute)
        and isinstance(call.func.value, ast.Name)
    ):
        return call.func.value.id + "." + call.func.attr
    return ""


def _value(node, line):
    if isinstance(node, ast.Name) and node.id not in ("真", "假"):
        return "$" + node.id
    if isinstance(node, ast.Call) and _name(node) == "变量.获取" and len(node.args) == 1:
        name = str(_literal(node.args[0], line))
        if name.isidentifier():
            return "$" + name
    if isinstance(node, ast.Attribute) or isinstance(node, ast.BinOp):
        return _num(node, line)
    val = _literal(node, line)
    return str(int(val) if type(val) == bool else val)


def _text(source, line):
    parts = re.split(r'\s*\.\.\s*(?=(?:[^"]*"[^"]*")*[^"]*$)', source)
    values = []
    for part in parts:
        expr = ast.parse(part.strip(), mode="eval").body
        value = _value(expr, line)
        if len(parts) > 1 and value.startswith("$") and value[1:].isidentifier():
            value = "{" + value[1:] + "}"
        values.append(value)
    return "".join(values)


def _call(source, line):
    opts = {}
    m = re.search(r",\s*\{\s*([^{}]*)\s*\}\s*\)$", source)
    if m:
        extras = ast.parse("f(" + m[1] + ")", mode="eval").body
        if not isinstance(extras, ast.Call) or extras.args:
            _error(line, source)
        opts = {k.arg: _literal(k.value, line) for k in extras.keywords}
        source = source[: m.start()] + ")"
    call = ast.parse(source.strip(), mode="eval").body
    if not _name(call) or call.keywords:
        _error(line, source)
    return _name(call), call.args, opts


def color_spec(value):
    val = str(value).strip().lstrip("#")
    m = re.fullmatch("([0-9a-fA-F]{6})(?:-([0-9a-fA-F]{2})\\2\\2)?", val)
    if not m:
        raise ValueError(tr("颜色格式应为 #RRGGBB"))
    return "#" + m[1], int(m[2] or "00", 16)


def _image(value):
    if isinstance(value, list):
        if not 1 <= len(value) <= 64:
            raise ValueError("templates")
        return "|".join(_image(v) for v in value)
    src = PurePosixPath(str(value).replace("\\", "/"))
    if ".." in src.parts or src.is_absolute() or ":" in str(src):
        raise ValueError(value)
    return src.name


def _action(source, line, binding=""):
    m = re.fullmatch(r"(日志\.(?:信息|警告|错误)|卡片\.(?:下一步|成功|停止))\s*\((.*)\)", source)
    if m:
        out = ["log " + compact(_text(m[2], line))] if m[2].strip() else []
        if m[1].startswith("卡片."):
            out.append("stop")
        return out
    if re.fullmatch(r"\w+:点击\(\s*\)", source):
        return ["click_match 0 0"]
    wait = re.fullmatch(r"等待\.直到\(\s*匿名\(\)\s*:\s*(画面\.找图\(.*\)),\s*(\d+),\s*(\d+)\s*\)", source)
    if wait:
        _, args, opts = _call(wait[1], line)
        if len(args) != 1 or set(opts) - {"阈值"}:
            _error(line, source)
        expr = args[0]
        template = compact(
            _image(
                [_literal(v, line) for v in expr.elts]
                if isinstance(expr, (ast.List, ast.Set))
                else _literal(expr, line)
            )
        )
        return [f"wait_find {template} {wait[2]} {wait[3]} {float(opts.get('阈值', 0.85))}"]
    name, args, opts = _call(source, line)

    def spec(count, keys=()):
        if len(args) != count or not set(opts).issubset(keys):
            _error(line, source)

    def numbers(n):
        return " ".join(_num(a, line) for a in args[:n])

    def literal(i):
        if isinstance(args[i], (ast.List, ast.Set)):
            return [_literal(v, line) for v in args[i].elts]
        return _literal(args[i], line)

    if name == "等待.毫秒":
        spec(1)
        return ["wait " + numbers(1)]
    if name == "等待.随机":
        spec(2)
        lo, hi = sorted((int(literal(0)), int(literal(1))))
        return [f"wait {lo} {hi - lo}"]
    if name == "随机.整数" and binding:
        spec(2)
        return ["random $" + binding + " " + numbers(2)]
    if name == "变量.设置":
        spec(2)
        var = str(literal(0))
        if not var.isidentifier():
            _error(line, source)
        return ["set $" + var + " = " + compact(_value(args[1], line))]
    if name == "画面.取色" and binding:
        spec(2)
        return ["pixel $" + binding + " " + numbers(2)]
    if name == "画面.找图":
        spec(1, ("阈值",))
        return ["find " + compact(_image(literal(0))) + " " + str(float(opts.get("阈值", 0.85)))]
    if name == "画面.找色":
        spec(1)
        color, tolerance = color_spec(literal(0))
        return [f"find_color {compact(color)} {tolerance}"]
    if name in ("画面.找字", "画面.识别文字"):
        spec(1 if name == "画面.找字" else 0)
        return [
            "ocr "
            + compact(literal(0) if args else "")
            + " $"
            + (binding if name == "画面.识别文字" and binding else "ocr")
        ]
    if name in ("键盘.按键", "键盘.组合键"):
        spec(1)
        key = (
            "+".join(str(_literal(v, line)) for v in args[0].elts)
            if isinstance(args[0], (ast.List, ast.Set))
            else str(literal(0))
        )
        return ["key " + compact(key)]
    if name == "键盘.输入":
        if len(args) not in (1, 2) or opts:
            _error(line, source)
        text = compact(_value(args[0], line))
        return ["type " + text if len(args) == 1 else f"type_slow {_num(args[1], line)} {text}"]
    if name in ("鼠标.移动", "鼠标.相对移动", "鼠标.双击", "鼠标.点击", "鼠标.拖动", "鼠标.滚轮"):
        n = 4 if name == "鼠标.拖动" else 3 if name == "鼠标.滚轮" else 2
        spec(n, ("按键", "比例", "间隔毫秒", "耗时毫秒"))
        coords = []
        for i, a in enumerate(args):
            val = _num(a, line)
            if opts.get("比例") and not (i == 2 and name == "鼠标.滚轮"):
                val = ("$height" if i % 2 else "$width") + "*(" + val + ")"
            coords.append(val)
        xy = " ".join(coords)
        button = opts.get("按键", "left")
        button = {"左键": "left", "右键": "right", "中键": "middle"}.get(button, button)
        if name in ("鼠标.点击", "鼠标.双击"):
            extra = f" times 2 every {int(opts.get('间隔毫秒', 60))}" if name == "鼠标.双击" else ""
            return [f"click {xy} {button}{extra}"]
        if name == "鼠标.拖动":
            return [f"drag {xy} {int(opts.get('耗时毫秒', 250))} {button}"]
        return [{"鼠标.移动": "move ", "鼠标.相对移动": "move_rel ", "鼠标.滚轮": "wheel "}[name] + xy]
    _error(line, source)


def _condition(source, line):
    source = source.strip()
    if source.startswith(("非 ", "不是 ")):
        return "not " + _condition(source.split(maxsplit=1)[1], line)
    if source in ("真", "假"):
        return "true" if source == "真" else "false"
    if source.startswith(("画面.找图(", "画面.找色(", "画面.找字(")):
        return _action(source, line)[0]
    if source.startswith("随机.概率("):
        _, args, _ = _call(source, line)
        return "chance " + str(float(_literal(args[0], line)) * 100)
    if source.isidentifier():
        return "$" + source + " != 0"
    m = re.fullmatch(r"(\w+)\s*(==|!=|~=|>=|<=|>|<)\s*(.+)", source)
    if m and m[1].isidentifier():
        return "$" + m[1] + " " + m[2].replace("~", "!") + " " + compact(_text(m[3], line))
    _error(line, source)


def _strip(line):
    quote = ""
    skip = False
    for i, c in enumerate(line):
        if skip:
            skip = False
        elif c == "\\" and quote:
            skip = True
        elif quote:
            if c == quote:
                quote = ""
        elif c in ("'", '"'):
            quote = c
        elif c == "#":
            return line[:i].rstrip()
    return line.rstrip()


def translate(text, with_lines=False):
    """Translate literal calls, conditions and loops. Never invoke Lua or Python."""
    rows = []
    for number, raw in enumerate(text.expandtabs(4).splitlines(), 1):
        raw = _strip(raw)
        if raw:
            rows.append((number, len(raw) - len(raw.lstrip()), raw.strip()))
    result = []
    sources = []
    stack = []

    def append(code, number):
        result.append("    " * len(stack) + code)
        sources.append(number)

    def finish(number):
        old, body, kind, tail = stack.pop()
        if body is None:
            _error(number, kind)
        if tail:
            append(tail, number)
        append("}", number)

    i = 0
    while i < len(rows):
        number, indent, code = rows[i]
        i += 1
        try:
            if len(code) > 16384 or len(stack) > 70:
                _error(number, code)
            if code.endswith("："):
                code = code[:-1] + ":"
            previous = None
            while stack and indent <= stack[-1][0]:
                previous = stack[-1]
                finish(number)
            if stack:
                if stack[-1][1] is None:
                    stack[-1][1] = indent
                if stack[-1][1] != indent:
                    _error(number, code)
            elif indent != 0:
                _error(number, code)
            if code.endswith(":"):
                head = code[:-1].strip()
                tail = ""
                if head.startswith(("如果 ", "当 ")):
                    kind = "if" if head.startswith("如果 ") else "while"
                    append(kind + " " + _condition(head.split(maxsplit=1)[1], number) + " {", number)
                elif head == "否则" and previous and previous[2] == "if" and previous[0] == indent:
                    kind = "else"
                    append("else {", number)
                elif m := re.fullmatch(r"循环\s+(\w+)\s*次", head):
                    kind = "loop"
                    count = m[1]
                    if count.isdecimal():
                        if int(count) <= 0:
                            _error(number, code)
                        append("loop " + count + " {", number)
                    else:
                        _error(number, code)
                elif m := re.fullmatch(
                    r"循环\s+(\w+)\s+从\s+(-?\d+)\s+到\s+(-?\d+)(?:\s+步进\s+(-?\d+))?", head
                ):
                    kind = "loop"
                    var = m[1]
                    first, last, step = int(m[2]), int(m[3]), int(m[4] or 1)
                    if not step or (last - first) * step < 0 or not var.isidentifier():
                        _error(number, code)
                    append("set $" + var + " = " + str(first), number)
                    append("loop " + str((last - first) // step + 1) + " {", number)
                    tail = "set $" + var + " = $" + var + " + " + str(step)
                else:
                    _error(number, code)
                stack.append([indent, None, kind, tail])
                continue
            if code in ("跳出", "中断", "返回"):
                append("stop" if code == "返回" else "break", number)
                continue
            if code.startswith("键盘.按下(") and i + 1 < len(rows):
                key = _literal(_call(code, number)[1][0], number)
                j, a, delay = rows[i]
                k, b, up = rows[i + 1]
                if (
                    a != indent
                    or b != indent
                    or not delay.startswith("等待.毫秒(")
                    or not up.startswith("键盘.松开(")
                    or _literal(_call(up, k)[1][0], k) != key
                ):
                    _error(number, code)
                append("hold " + compact(key) + " " + _action(delay, j)[0][5:], number)
                i += 2
                continue
            assignment = re.fullmatch(r"(?:本地\s+)?(\w+)\s*=\s*(.+)", code)
            if assignment:
                binding, expr = assignment[1], assignment[2]
                if not binding.isidentifier():
                    _error(number, code)
                if expr.startswith(("画面.找图(", "画面.找色(", "画面.找字(", "等待.直到(")):
                    append(_action(expr, number)[0], number)
                    append("set $" + binding + " = $found", number)
                elif expr.startswith(("随机.整数(", "画面.取色(", "画面.识别文字(")):
                    append(_action(expr, number, binding)[0], number)
                else:
                    append("set $" + binding + " = " + compact(_text(expr, number)), number)
                continue
            for action in _action(code, number):
                append(action, number)
        except (
            SyntaxError,
            TypeError,
            ValueError,
            IndexError,
            OverflowError,
            RecursionError,
            AttributeError,
        ) as exc:
            raise ScriptError(tr("不支持的 LCA 语句：{0}", code[:105]), number) from exc
    while stack:
        finish(rows[-1][0])
    script = "\n".join(result)
    return (script, sources) if with_lines else script
