"""Safe arithmetic evaluation shared by the runner and script interpreter."""

from __future__ import annotations

import ast
import math
import operator
import re
from typing import Optional

from app.i18n import tr

_BINOPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}
_UNARY = {ast.UAdd: operator.pos, ast.USub: operator.neg}

DOLLAR_VAR = re.compile(r"\$([A-Za-z_\u4e00-\u9fff][\w\u4e00-\u9fff]*)")


def eval_numeric(expr: str, variables: dict[str, str]) -> Optional[float]:
    expr = (expr or "").strip()
    if not expr or len(expr) > 2048:
        return None
    expr = expr.replace("$", "")
    try:
        tree = ast.parse(expr, mode="eval")
    except (SyntaxError, ValueError, RecursionError):
        return None

    def walk(node):
        if isinstance(node, ast.Expression):
            return walk(node.body)
        if isinstance(node, ast.Constant):
            if isinstance(node.value, (int, float)):
                return float(node.value)
            raise ValueError(tr("非数字常量"))
        if isinstance(node, ast.Name):
            try:
                return float(variables[node.id])
            except (TypeError, ValueError):
                raise ValueError(tr("变量不是数字"))
        if isinstance(node, ast.BinOp) and type(node.op) in _BINOPS:
            return _BINOPS[type(node.op)](walk(node.left), walk(node.right))
        if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY:
            return _UNARY[type(node.op)](walk(node.operand))
        raise ValueError(tr("不支持的表达式"))

    try:
        value = float(walk(tree))
        return value if math.isfinite(value) else None
    except Exception:
        return None


def expand_dollars(text: str, variables: dict[str, str]) -> str:
    return DOLLAR_VAR.sub(lambda m: str(variables.get(m.group(1), m.group(0))), text or "")


def format_number(value: float) -> str:
    return str(int(value)) if abs(value - round(value)) < 1e-9 else str(value)


def numeric_form(value) -> bool:
    """Check a number or an arithmetic expression without assigning variables."""
    if isinstance(value, (int, float)):
        return math.isfinite(value)
    if not isinstance(value, str) or not value.strip() or len(value) > 2048:
        return False
    formula = re.sub(r"\{([^\W\d]\w*)\}", r"$\1", value.strip())
    expr = DOLLAR_VAR.sub("slot", formula)
    try:
        tree = ast.parse(expr, mode="eval")
        for node in ast.walk(tree):
            if isinstance(node, (ast.Expression, ast.Load, ast.BinOp, ast.UnaryOp)):
                continue
            if type(node) in _BINOPS or type(node) in _UNARY:
                continue
            if isinstance(node, ast.Name) and node.id == "slot" and "$" in formula:
                continue
            if (
                isinstance(node, ast.Constant)
                and type(node.value) in (int, float)
                and math.isfinite(node.value)
            ):
                continue
            return False
        return True
    except (SyntaxError, ValueError, RecursionError, OverflowError):
        return False
