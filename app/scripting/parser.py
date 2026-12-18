"""A tiny automation language.

Example::

    # 采集循环
    set $n = 0
    loop 10 {
        if find "ore.png" 0.85 {
            click_match 0 6
            set $n = $n + 1
        } else {
            wait 500 200
        }
    }
    log "完成，识别 {n} 次"

Supported statements: click, click_match, area_click, find, key, hold,
type/text, wait, log, set, if/else, while, loop/repeat, stop.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any
import math
import re

from app.i18n import tr

from ..keycodes import parse_combo


class ScriptError(Exception):
    def __init__(self, message: str, line: int = 0) -> None:
        super().__init__(tr("第 {0} 行：{1}", line, message) if line else message)
        self.line = line


@dataclass
class Stmt:
    kind: str
    args: list[str] = field(default_factory=list)
    body: list["Stmt"] = field(default_factory=list)
    orelse: list["Stmt"] = field(default_factory=list)
    cond: dict[str, Any] | None = None
    line: int = 0


@dataclass
class Program:
    statements: list[Stmt]
    graph: Any = None


def _tokenize(line: str) -> list[tuple[str, str]]:
    tokens: list[tuple[str, str]] = []
    i = 0
    length = len(line)
    while i < length:
        char = line[i]
        if char.isspace():
            i += 1
            continue
        if char == "#":
            break
        if char == "/" and i + 1 < length and line[i + 1] == "/":
            break
        if char == '"':
            i += 1
            buffer: list[str] = []
            while i < length and line[i] != '"':
                if line[i] == "\\" and i + 1 < length:
                    char = line[i + 1]
                    buffer.append(
                        {"n": "\n", "t": "\t", "r": "\r", '"': '"', "\\": "\\"}.get(char, "\\" + char)
                    )
                    i += 2
                else:
                    buffer.append(line[i])
                    i += 1
            if i >= length:
                raise ScriptError(tr("字符串缺少结束引号"))
            i += 1
            tokens.append(("str", "".join(buffer)))
            continue
        if char == "{":
            tokens.append(("brace", "{"))
            i += 1
            continue
        if char == "}":
            tokens.append(("brace", "}"))
            i += 1
            continue
        start = i
        while i < length and not line[i].isspace() and line[i] not in '{}"':
            i += 1
        tokens.append(("word", line[start:i]))
    return tokens


class _Parser:
    def __init__(self, text: str) -> None:
        self.lines: list[tuple[int, list[tuple[str, str]]]] = []
        for index, raw in enumerate((text or "").splitlines(), start=1):
            cleaned = raw.strip()
            if not cleaned:
                continue
            try:
                tokens = _tokenize(cleaned)
            except ScriptError as exc:
                raise ScriptError(str(exc), index) from exc
            if tokens:
                self.lines.append((index, tokens))
        self.pos = 0

    def parse(self) -> Program:
        statements = self._parse_block(top=True)
        return Program(statements)

    def _parse_block(self, top: bool = False) -> list[Stmt]:
        statements: list[Stmt] = []
        while self.pos < len(self.lines):
            line_no, tokens = self.lines[self.pos]
            if _is_close(tokens):
                if top:
                    raise ScriptError(tr("多余的右花括号"), line_no)
                return statements
            if _is_else(tokens):
                if top:
                    raise ScriptError(tr("else 没有对应的 if"), line_no)
                return statements

            head = tokens[0][1]
            if head in ("if", "while") and _ends_open(tokens):
                statements.append(self._parse_conditional(tokens, line_no))
            elif head in ("loop", "repeat") and _ends_open(tokens):
                statements.append(self._parse_loop(tokens, line_no))
            elif _ends_open(tokens):
                raise ScriptError(tr("未知的块语句：{0}", head), line_no)
            elif _has_brace(tokens):
                raise ScriptError(tr("花括号位置不正确"), line_no)
            else:
                self.pos += 1
                statements.append(self._parse_simple(tokens, line_no))
        if not top:
            raise ScriptError(tr("缺少右花括号"))
        return statements

    def _parse_conditional(self, tokens: list[tuple[str, str]], line_no: int) -> Stmt:
        head = tokens[0][1]
        cond_tokens = tokens[1:-1]
        cond = _parse_condition(cond_tokens, line_no)
        self.pos += 1
        body = self._parse_block()
        orelse: list[Stmt] = []
        if self.pos < len(self.lines):
            _peek_line, peek_tokens = self.lines[self.pos]
            if (
                _is_close(peek_tokens)
                and len(peek_tokens) == 1
                and self.pos + 1 < len(self.lines)
                and _is_else(self.lines[self.pos + 1][1])
            ):
                self.pos += 1
                peek_tokens = self.lines[self.pos][1]
            if _is_else(peek_tokens):
                if not _ends_open(peek_tokens) or head == "while":
                    raise ScriptError(tr("花括号位置不正确"), _peek_line)
                self.pos += 1
                orelse = self._parse_block()
        self._consume_close(line_no)
        kind = "while" if head == "while" else "if"
        return Stmt(kind=kind, cond=cond, body=body, orelse=orelse, line=line_no)

    def _parse_loop(self, tokens: list[tuple[str, str]], line_no: int) -> Stmt:
        args = [value for _kind, value in tokens[1:-1]]
        if not args or len(args) > 2:
            raise ScriptError(tr("循环缺少次数，0 表示无限"), line_no)
        self.pos += 1
        body = self._parse_block()
        self._consume_close(line_no)
        kind = "repeat" if tokens[0][1] == "repeat" else "loop"
        return Stmt(kind=kind, args=args, body=body, line=line_no)

    def _consume_close(self, line_no: int) -> None:
        if self.pos >= len(self.lines):
            raise ScriptError(tr("缺少右花括号"), line_no)
        close_line, close_tokens = self.lines[self.pos]
        if not _is_close(close_tokens) or len(close_tokens) != 1:
            raise ScriptError(tr("缺少右花括号"), close_line)
        self.pos += 1

    @staticmethod
    def _parse_simple(tokens: list[tuple[str, str]], line_no: int) -> Stmt:
        kind = tokens[0][1].lower()
        args = [value for _t, value in tokens[1:]]
        if kind in ("type", "text"):
            kind = "type"
        elif kind in ("hold", "holdkey"):
            kind = "hold"
        elif kind == "clickmatch":
            kind = "click_match"
        elif kind in ("areaclick", "area"):
            kind = "area_click"
        elif kind in ("set", "let"):
            if len(args) < 3 or args[1] != "=":
                raise ScriptError(tr("变量赋值格式：set $x = 值"), line_no)
            name = args[0].lstrip("$")
            if not name.isidentifier():
                raise ScriptError(tr("变量名不能为空"), line_no)
            return Stmt(kind="set", args=[name, " ".join(args[2:])], line=line_no)
        elif kind in ("call", "parallel"):
            if len(args) != (2 if kind == "call" else 3):
                raise ScriptError(tr("参数数量不正确：{0}", kind), line_no)
            return Stmt(kind=kind, args=args, line=line_no)
        elif kind in (
            "detect",
            "move",
            "move_rel",
            "drag",
            "wheel",
            "pixel",
            "find_color",
            "note",
            "ocr",
            "type_slow",
            "region_change",
        ):
            low, high = {
                "detect": (1, 5),
                "move": (2, 2),
                "move_rel": (2, 2),
                "drag": (4, 6),
                "wheel": (3, 3),
                "pixel": (3, 3),
                "find_color": (1, 4),
                "note": (1, 1),
                "ocr": (1, 3),
                "type_slow": (2, 2),
                "region_change": (2, 6),
            }[kind]
            if not low <= len(args) <= high:
                raise ScriptError(tr("参数数量不正确：{0}", kind), line_no)
            if kind == "drag" and len(args) == 6 and args[5] not in ("left", "middle", "right"):
                raise ScriptError(tr("无效按键 ") + args[5], line_no)
            if kind == "region_change" and args[0] not in ("change", "still", "check"):
                raise ScriptError(tr("参数无效：{0} / {1}", kind, args[0]), line_no)
            return Stmt(kind=kind, args=args, line=line_no)
        elif kind in ("stop", "end"):
            return Stmt(kind="stop", args=args, line=line_no)
        elif kind in ("break", "跳出"):
            return Stmt(kind="break", args=args, line=line_no)
        elif kind == "random":
            if len(args) != 3 or not args[0].startswith("$") or len(args[0]) < 2:
                raise ScriptError("random $n 1 100", line_no)
        elif kind in (
            "wait_find",
            "click",
            "click_match",
            "area_click",
            "find",
            "key",
            "hold",
            "type",
            "wait",
            "log",
        ):
            pass
        else:
            raise ScriptError(tr("未知语句：{0}", tokens[0][1]), line_no)
        if kind == "click_match" and not args:
            return Stmt(kind=kind, line=line_no)
        if kind in ("key", "hold", "click", "click_match", "area_click"):
            n = {"key": 1, "hold": 2, "click": 3, "click_match": 3, "area_click": 5}[kind]
            if len(args) > n:
                tail = args[n:]
                if len(tail) % 2 or any(
                    k not in (("times", "every") if kind in ("key", "hold") else ("times", "every", "jitter"))
                    for k in tail[::2]
                ):
                    raise ScriptError(tr("参数数量不正确：{0}", kind), line_no)
                base = _Parser._parse_simple(tokens[: n + 1], line_no)
                base.args += tail
                return base
        if kind in ("key", "hold") and args and parse_combo(args[0]) is None:
            raise ScriptError(tr("无效按键 ") + args[0], line_no)
        if kind == "click" and len(args) < 2 or kind == "area_click" and len(args) < 4:
            raise ScriptError(tr("缺少坐标"), line_no)
        if not args:
            raise ScriptError(tr("语句 {0} 缺少参数", kind), line_no)
        max_args = {
            "click": 3,
            "area_click": 5,
            "click_match": 3,
            "wait_find": 4,
            "find": 2,
            "key": 1,
            "hold": 2,
            "wait": 2,
        }
        if len(args) > max_args.get(kind, len(args)):
            raise ScriptError(tr("无法转换的语句：{0}", kind), line_no)
        if kind in ("click", "click_match", "area_click") and len(args) == max_args[kind]:
            args[-1] = args[-1].lower()
            if args[-1] not in ("left", "middle", "right"):
                raise ScriptError(tr("无效按键 ") + args[-1], line_no)
        if kind in ("type", "log"):
            args = [" ".join(args)]
        return Stmt(kind=kind, args=args, line=line_no)


def _ends_open(tokens: list[tuple[str, str]]) -> bool:
    return bool(tokens) and tokens[-1] == ("brace", "{")


def _is_close(tokens: list[tuple[str, str]]) -> bool:
    return bool(tokens) and tokens[0] == ("brace", "}")


def _is_else(tokens: list[tuple[str, str]]) -> bool:
    if not tokens:
        return False
    kind, value = tokens[0]
    if kind == "word" and value == "else":
        return True
    if kind == "brace" and value == "}" and len(tokens) > 1:
        return tokens[1] == ("word", "else")
    return False


def _has_brace(tokens: list[tuple[str, str]]) -> bool:
    return any(kind == "brace" for kind, _value in tokens)


def _parse_condition(tokens: list[tuple[str, str]], line_no: int) -> dict[str, Any]:
    if not tokens:
        raise ScriptError(tr("条件为空"), line_no)
    negate = False
    if tokens[0][1] in ("not", "!"):
        negate = True
        tokens = tokens[1:]
    elif tokens[0][1].startswith("!"):
        negate = True
        tokens = [("word", tokens[0][1][1:])] + tokens[1:]
    if not tokens:
        raise ScriptError(tr("条件为空"), line_no)

    head = tokens[0][1].lower()
    if (
        head in ("found", "last", "not_found", "notfound", "true", "false")
        and len(tokens) != 1
        or head == "chance"
        and len(tokens) > 2
    ):
        raise ScriptError(tr("参数数量不正确：{0}", head), line_no)
    if head in ("wait_find", "find_color", "ocr", "region_change", "detect"):
        action = _Parser._parse_simple(tokens, line_no)
        return {"kind": head, "args": action.args, "negate": negate}
    if head == "find":
        if len(tokens) > 3:
            raise ScriptError(tr("参数数量不正确：{0}", head), line_no)
        if len(tokens) < 2:
            raise ScriptError(tr("find 条件缺少模板名"), line_no)
        template = tokens[1][1]
        threshold = 0.85
        if len(tokens) >= 3:
            try:
                threshold = float(tokens[2][1])
                if not math.isfinite(threshold):
                    raise ValueError
            except ValueError:
                raise ScriptError(tr("相似度必须是数字"), line_no)
        return {"kind": "find", "template": template, "threshold": threshold, "negate": negate}
    if head in ("found", "last"):
        return {"kind": "found", "negate": negate}
    if head in ("not_found", "notfound"):
        return {"kind": "not_found", "negate": negate}
    if head == "chance":
        if len(tokens) < 2:
            raise ScriptError(tr("chance 缺少百分比"), line_no)
        try:
            percent = float(tokens[1][1].rstrip("%"))
            if not math.isfinite(percent):
                raise ValueError
        except ValueError:
            raise ScriptError(tr("概率必须是数字"), line_no)
        return {"kind": "chance", "percent": percent, "negate": negate}
    if head == "true":
        return {"kind": "true", "negate": negate}
    if head == "false":
        return {"kind": "false", "negate": negate}
    if head.startswith("$"):
        name = tokens[0][1][1:]
        if len(tokens) < 3:
            raise ScriptError(tr("变量比较格式：$x > 0"), line_no)
        op = tokens[1][1]
        if op not in ("==", "!=", ">", "<", ">=", "<=", "contains"):
            raise ScriptError(tr("变量比较格式：$x > 0"), line_no)
        value = " ".join(token[1] for token in tokens[2:])
        return {"kind": "var_compare", "var": name, "op": op, "value": value, "negate": negate}
    raise ScriptError(tr("无法识别的条件：{0}", head), line_no)


def parse_script(text: str) -> Program:
    text = (text or "").lstrip("\ufeff")
    if len(text) > 4_000_000:
        raise ScriptError(tr("工作流文件过大"))
    first = next(
        (
            line.strip()
            for line in text.splitlines()
            if line.strip() and not line.lstrip().startswith(("#", "//"))
        ),
        "",
    )
    if first == "graph 1":
        from .wiring import read_graph

        return Program([], read_graph(text))
    source_lines = None
    if re.match(r"(?:[\u4e00-\u9fff]+[.。]|本地\s|如果\s|循环\s|当\s)", first):
        from .lca import translate

        text, source_lines = translate(text, True)
    try:
        reader = _Parser(text)
        if source_lines:
            reader.lines = [(source_lines[n - 1], tokens) for n, tokens in reader.lines]
        program = reader.parse()
    except RecursionError as exc:
        raise ScriptError(tr("嵌套层级过多")) from exc

    def validate(stmts, in_loop=False):
        for stmt in stmts:
            if stmt.kind == "break" and not in_loop:
                raise ScriptError(tr("跳出循环必须放在循环内"), stmt.line)
            if stmt.kind in ("loop", "repeat", "while") and not stmt.body:
                raise ScriptError(tr("循环体为空"), stmt.line)
            if stmt.kind in ("stop", "break") and stmt.args:
                raise ScriptError(tr("参数数量不正确：{0}", stmt.kind), stmt.line)
            validate(stmt.body, in_loop or stmt.kind in ("loop", "repeat", "while"))
            validate(stmt.orelse, in_loop)

    validate(program.statements)
    return program
