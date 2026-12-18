"""Flow graph model: node catalogue, serialization and helpers."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any, Iterable

from app.i18n import tr


def new_id() -> str:
    return uuid.uuid4().hex[:10]


@dataclass(frozen=True)
class ParamDef:
    key: str
    label: str
    kind: str = "text"  # text | int | float | bool | combo | template | rect | multiline
    default: Any = ""
    options: tuple[tuple[str, str], ...] = ()
    minimum: float = -999999
    maximum: float = 999999
    suffix: str = ""
    hint: str = ""


@dataclass(frozen=True)
class NodeDef:
    type: str
    title: str
    category: str
    color: str
    inputs: tuple[tuple[str, str], ...]
    outputs: tuple[tuple[str, str], ...]
    params: tuple[ParamDef, ...]

    def default_params(self) -> dict[str, Any]:
        return {param.key: param.default for param in self.params}


_BUTTONS = (("left", "左键"), ("right", "右键"), ("middle", "中键"))

NODE_DEFS: dict[str, NodeDef] = {
    "start": NodeDef(
        "start",
        "开始",
        "流程",
        "#4cc38a",
        (),
        (("out", "下一步"),),
        (),
    ),
    "find": NodeDef(
        "find",
        "图像识别",
        "识别",
        "#d9a441",
        (("in", "进入"),),
        (("success", "找到"), ("fail", "未找到")),
        (
            ParamDef("template", "模板", "template", ""),
            ParamDef("threshold", "相似度", "float", 0.85, (), 0.3, 0.999),
            ParamDef("grayscale", "灰度匹配", "bool", True),
            ParamDef("region", "搜索区域", "rect", (0, 0, 0, 0)),
        ),
    ),
    "wait_find": NodeDef(
        "wait_find",
        "等待图像",
        "识别",
        "#ac7c42",
        (("in", "进入"),),
        (("success", "找到"), ("fail", "超时")),
        (
            ParamDef("template", "模板", "template", ""),
            ParamDef("timeout", "超时", "int", 5000, (), 0, 3600000, " ms"),
            ParamDef("interval", "检查间隔", "int", 200, (), 30, 60000, " ms"),
            ParamDef("threshold", "相似度", "float", 0.85, (), 0.3, 0.999),
            ParamDef("grayscale", "灰度匹配", "bool", True),
            ParamDef("region", "搜索区域", "rect", (0, 0, 0, 0)),
        ),
    ),
    "random": NodeDef(
        "random",
        "随机整数",
        "流程",
        "#45867a",
        (("in", "进入"),),
        (("out", "下一步"),),
        (
            ParamDef("name", "变量名", "text", "n"),
            ParamDef("min", "最小值", "int", 0),
            ParamDef("max", "最大值", "int", 100),
        ),
    ),
    "click": NodeDef(
        "click",
        "点击",
        "操作",
        "#8f7ae8",
        (("in", "进入"),),
        (("out", "下一步"),),
        (
            ParamDef(
                "target",
                "目标",
                "combo",
                "point",
                (("point", "固定坐标"), ("match", "识别位置"), ("area", "区域内随机")),
            ),
            ParamDef("x", "X", "int", 0),
            ParamDef("y", "Y", "int", 0),
            ParamDef("offset_x", "偏移 X", "int", 0),
            ParamDef("offset_y", "偏移 Y", "int", 0),
            ParamDef("region", "区域", "rect", (0, 0, 0, 0)),
            ParamDef("button", "按键", "combo", "left", _BUTTONS),
            ParamDef("jitter", "位置抖动", "int", 0, (), 0, 2000),
            ParamDef("count", "连点次数", "int", 1, (), 1, 9999),
            ParamDef("interval", "间隔", "int", 150, (), 20, 60000, " ms"),
        ),
    ),
    "key": NodeDef(
        "key",
        "按键",
        "操作",
        "#5aa9e6",
        (("in", "进入"),),
        (("out", "下一步"),),
        (
            ParamDef("combo", "按键", "text", "f1", hint="例如 f1、space、ctrl+shift+s"),
            ParamDef("mode", "方式", "combo", "tap", (("tap", "点按"), ("hold", "长按"))),
            ParamDef("hold_ms", "长按时长", "int", 500, (), 20, 60000, " ms"),
            ParamDef("count", "次数", "int", 1, (), 1, 9999),
            ParamDef("interval", "间隔", "int", 120, (), 20, 60000, " ms"),
        ),
    ),
    "type": NodeDef(
        "type",
        "输入文本",
        "操作",
        "#5aa9e6",
        (("in", "进入"),),
        (("out", "下一步"),),
        (
            ParamDef("text", "文本", "multiline", ""),
            ParamDef("interval", "字符间隔", "int", 0, (), 0, 10000, " ms"),
        ),
    ),
    "wait": NodeDef(
        "wait",
        "等待",
        "流程",
        "#7d8aa5",
        (("in", "进入"),),
        (("out", "下一步"),),
        (
            ParamDef("ms", "时长", "int", 500, (), 0, 600000, " ms"),
            ParamDef("jitter", "随机浮动", "int", 0, (), 0, 600000, " ms"),
        ),
    ),
    "loop": NodeDef(
        "loop",
        "循环",
        "流程",
        "#b57f2a",
        (("in", "进入"),),
        (("body", "循环体"), ("done", "结束循环")),
        (
            ParamDef("count", "次数（0 为无限）", "int", 10, (), 0, 999999),
            ParamDef("interval", "每轮间隔", "int", 0, (), 0, 600000, " ms"),
        ),
    ),
    "end_loop": NodeDef(
        "end_loop",
        "循环结束",
        "流程",
        "#8a6d33",
        (("in", "进入"),),
        (),
        (),
    ),
    "break_loop": NodeDef(
        "break_loop",
        "跳出循环",
        "流程",
        "#b36a52",
        (("in", "进入"),),
        (("out", "下一步"),),
        (),
    ),
    "condition": NodeDef(
        "condition",
        "条件判断",
        "流程",
        "#e0a458",
        (("in", "进入"),),
        (("true", "成立"), ("false", "不成立")),
        (
            ParamDef(
                "kind",
                "判断",
                "combo",
                "found",
                (
                    ("found", "上次识别到目标"),
                    ("not_found", "上次未识别到"),
                    ("var_compare", "变量比较"),
                    ("chance", "概率"),
                    ("counter", "计数达到上限"),
                    ("clock", "当前时间"),
                ),
            ),
            ParamDef("var", "变量名", "text", "x"),
            ParamDef(
                "op",
                "比较",
                "combo",
                ">",
                (
                    (">", ">"),
                    (">=", "≥"),
                    ("==", "="),
                    ("!=", "≠"),
                    ("<", "<"),
                    ("<=", "≤"),
                    ("contains", "包含"),
                ),
            ),
            ParamDef("value", "比较值", "text", "0"),
            ParamDef("reset", "达到上限后清零", "bool", True),
            ParamDef("percent", "概率", "float", 50, (), 0, 100, " %"),
        ),
    ),
    "set_var": NodeDef(
        "set_var",
        "设置变量",
        "数据",
        "#4aa3a3",
        (("in", "进入"),),
        (("out", "下一步"),),
        (
            ParamDef("name", "变量名", "text", "x"),
            ParamDef("value", "值", "text", "0"),
        ),
    ),
    "log": NodeDef(
        "log",
        "日志",
        "数据",
        "#7a849a",
        (("in", "进入"),),
        (("out", "下一步"),),
        (ParamDef("message", "内容", "text", "", hint="可用 {变量名} 插入变量"),),
    ),
    "stop": NodeDef(
        "stop",
        "停止",
        "流程",
        "#e26055",
        (("in", "进入"),),
        (),
        (),
    ),
}


_IN = (("in", "进入"),)
_OUT = (("out", "下一步"),)
_MATCH = (("success", "找到"), ("fail", "未找到"))
_POINT = (ParamDef("x", "X", "int", 0), ParamDef("y", "Y", "int", 0))
_BUTTON = ParamDef("button", "按键", "combo", "left", _BUTTONS)
_REGION = ParamDef("region", "搜索区域", "rect", (0, 0, 0, 0))
_TIMEOUT = ParamDef("timeout", "超时", "int", 10000, (), 0, 3600000, " ms")
_INTERVAL = ParamDef("interval", "检查间隔", "int", 200, (), 30, 60000, " ms")
NODE_DEFS.update(
    {
        "move": NodeDef(
            "move",
            "移动鼠标",
            "操作",
            "#8f7ae8",
            _IN,
            _OUT,
            _POINT + (ParamDef("relative", "相对移动", "bool", False),),
        ),
        "drag": NodeDef(
            "drag",
            "拖动鼠标",
            "操作",
            "#8f7ae8",
            _IN,
            _OUT,
            _POINT
            + (
                ParamDef("x2", "终点 X", "int", 240),
                ParamDef("y2", "终点 Y", "int", 160),
                ParamDef("ms", "时长", "int", 250, (), 0, 60000, " ms"),
                _BUTTON,
            ),
        ),
        "wheel": NodeDef(
            "wheel",
            "鼠标滚轮",
            "操作",
            "#8f7ae8",
            _IN,
            _OUT,
            _POINT + (ParamDef("delta", "格数（正值向上）", "int", -3, (), -120, 120),),
        ),
        "pixel": NodeDef(
            "pixel",
            "读取像素",
            "识别",
            "#bf7751",
            _IN,
            _OUT,
            _POINT + (ParamDef("name", "变量名", "text", "color"),),
        ),
        "find_color": NodeDef(
            "find_color",
            "查找颜色",
            "识别",
            "#bf7751",
            _IN,
            _MATCH,
            (
                ParamDef("color", "颜色", "text", "#FFAA00", hint="#RRGGBB"),
                ParamDef("tolerance", "色差容限", "int", 10, (), 0, 255),
                _REGION,
                ParamDef("timeout", "超时", "int", 0, (), 0, 3600000, " ms"),
                _INTERVAL,
            ),
        ),
        "region_change": NodeDef(
            "region_change",
            "区域变化",
            "识别",
            "#bf7751",
            _IN,
            (("success", "成立"), ("fail", "超时")),
            (
                ParamDef(
                    "mode",
                    "方式",
                    "combo",
                    "change",
                    (("change", "等待变化"), ("still", "等待稳定"), ("check", "比较两帧")),
                ),
                _REGION,
                ParamDef("threshold", "变化阈值", "float", 0.015, (), 0.0001, 1),
                _TIMEOUT,
                _INTERVAL,
                ParamDef("still", "稳定时长", "int", 800, (), 0, 3600000, " ms"),
                ParamDef("name", "变量名", "text", "change"),
            ),
        ),
        "ocr": NodeDef(
            "ocr",
            "文字识别",
            "识别",
            "#bf7751",
            _IN,
            _MATCH,
            (
                ParamDef("text", "包含文字", "text", ""),
                _REGION,
                ParamDef("name", "变量名", "text", "ocr"),
                ParamDef("language", "识别语言", "text", "", hint="zh-Hans · en-US · ja-JP"),
            ),
        ),
        "detect": NodeDef(
            "detect",
            "目标检测",
            "识别",
            "#bf7751",
            _IN,
            _MATCH,
            (
                ParamDef("model", "模型", "model", ""),
                ParamDef(
                    "format",
                    "模型输出",
                    "combo",
                    "v8",
                    (("v8", "YOLO v8 / 11"), ("v5", "YOLO v5 / 7"), ("nms", "NMS · xyxy")),
                ),
                ParamDef("size", "输入边长", "int", 640, (), 32, 2048),
                ParamDef("threshold", "置信度", "float", 0.5, (), 0.001, 1.0),
                ParamDef("class_id", "类别编号", "int", -1, (), -1, 4096),
                _REGION,
            ),
        ),
        "subflow": NodeDef(
            "subflow",
            "子工作流",
            "流程",
            "#457b81",
            _IN,
            _OUT,
            (
                ParamDef("title", "名称", "text", ""),
                ParamDef("source", "脚本", "script", ""),
                ParamDef("parallel", "并行执行", "bool", False),
                ParamDef("second", "第二个脚本", "script", ""),
            ),
        ),
        "note": NodeDef(
            "note", "注释", "数据", "#7d8aa5", _IN, _OUT, (ParamDef("text", "内容", "multiline", ""),)
        ),
    }
)

PALETTE_ORDER = (
    "detect",
    "subflow",
    "move",
    "drag",
    "wheel",
    "pixel",
    "find_color",
    "region_change",
    "ocr",
    "note",
    "find",
    "wait_find",
    "random",
    "click",
    "key",
    "type",
    "wait",
    "loop",
    "end_loop",
    "break_loop",
    "condition",
    "set_var",
    "log",
    "stop",
)


@dataclass
class FlowNode:
    id: str = field(default_factory=new_id)
    type: str = "start"
    x: float = 0.0
    y: float = 0.0
    params: dict[str, Any] = field(default_factory=dict)

    breakpoint: bool = False
    line: int = 0

    @property
    def definition(self) -> NodeDef:
        return NODE_DEFS.get(self.type, NODE_DEFS["stop"])

    def get(self, key: str, default: Any = None) -> Any:
        return self.params.get(key, default)

    def summary(self) -> str:
        defs = self.definition
        if self.type in ("find", "wait_find"):
            template = self.params.get("template", "")
            return template or tr("请选择模板")
        if self.type == "click":
            target = self.params.get("target", "point")
            if target == "point":
                return tr("坐标 ({0}, {1})", self.params.get("x", 0), self.params.get("y", 0))
            if target == "match":
                return tr(
                    "识别点 + ({0}, {1})", self.params.get("offset_x", 0), self.params.get("offset_y", 0)
                )
            return tr("区域内随机")
        if self.type in ("move", "drag", "wheel", "pixel"):
            return tr("坐标 ({0}, {1})", self.get("x", 0), self.get("y", 0))
        if self.type == "detect":
            return self.get("model") or "ONNX"
        if self.type == "subflow":
            return self.get("title") or tr("子工作流")
        if self.type == "find_color":
            return str(self.get("color", ""))
        if self.type in ("type", "note", "ocr"):
            return str(self.get("text", "")).split("\n")[0][:32] or tr(defs.title)
        if self.type == "key":
            return str(self.params.get("combo", ""))
        if self.type == "wait":
            return f"{self.params.get('ms', 0)} ms"
        if self.type == "loop":
            count = self.params.get("count", 0)
            return tr("无限循环") if not count else tr("循环 {0} 次", count)
        if self.type == "condition":
            kind = self.params.get("kind", "found")
            if kind == "found":
                return tr("上次识别到目标？")
            if kind == "not_found":
                return tr("上次未识别到？")
            if kind == "chance":
                return tr("{0}% 概率", self.params.get("percent", 50))
            return (
                f"{self.params.get('var', 'x')} {self.params.get('op', '>')} {self.params.get('value', '0')}"
            )
        if self.type == "set_var":
            return f"{self.params.get('name', 'x')} = {self.params.get('value', '')}"
        if self.type == "log":
            return str(self.params.get("message", ""))[:24]
        if self.type == "end_loop":
            return tr("返回循环开始")
        if self.type == "break_loop":
            return tr("跳出最近一层循环")
        return tr(defs.title)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "FlowNode":
        node_type = str(data.get("type", "stop"))
        if node_type not in NODE_DEFS:
            node_type = "stop"
        params = dict(NODE_DEFS[node_type].default_params())
        incoming = data.get("params", {})
        if isinstance(incoming, dict):
            for key in list(params):
                if key in incoming:
                    params[key] = incoming[key]
        return cls(
            id=str(data.get("id") or new_id()),
            type=node_type,
            x=float(data.get("x", 0.0)),
            y=float(data.get("y", 0.0)),
            params=params,
            breakpoint=bool(data.get("breakpoint", False)),
            line=int(data.get("line") or 0),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "type": self.type,
            "x": self.x,
            "y": self.y,
            "params": self.params,
            "breakpoint": self.breakpoint,
            "line": self.line,
        }


@dataclass
class FlowEdge:
    src: str
    src_port: str
    dst: str

    def key(self) -> tuple[str, str]:
        return self.src, self.src_port

    def to_dict(self) -> dict[str, Any]:
        return {"src": self.src, "port": self.src_port, "dst": self.dst}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "FlowEdge":
        return cls(str(data.get("src", "")), str(data.get("port", "out")), str(data.get("dst", "")))


@dataclass
class Flow:
    id: str = field(default_factory=new_id)
    name: str = "新流程"
    enabled: bool = True
    nodes: list[FlowNode] = field(default_factory=list)
    edges: list[FlowEdge] = field(default_factory=list)

    def node_map(self) -> dict[str, FlowNode]:
        return {node.id: node for node in self.nodes}

    def start_node(self) -> FlowNode | None:
        for node in self.nodes:
            if node.type == "start":
                return node
        return None

    def get_node(self, node_id: str) -> FlowNode | None:
        for node in self.nodes:
            if node.id == node_id:
                return node
        return None

    def next_id(self, node_id: str, port: str) -> str | None:
        for edge in self.edges:
            if edge.src == node_id and edge.src_port == port:
                return edge.dst if self.get_node(edge.dst) else None
        return None

    def inbound(self, node_id: str) -> list[FlowEdge]:
        return [edge for edge in self.edges if edge.dst == node_id]

    def add_node(self, node_type: str, x: float, y: float) -> FlowNode | None:
        if node_type not in NODE_DEFS:
            return None
        node = FlowNode(type=node_type, x=float(x), y=float(y), params=NODE_DEFS[node_type].default_params())
        self.nodes.append(node)
        return node

    def remove_node(self, node_id: str) -> None:
        self.nodes = [node for node in self.nodes if node.id != node_id]
        self.edges = [e for e in self.edges if e.src != node_id and e.dst != node_id]

    def set_edge(self, src: str, src_port: str, dst: str) -> None:
        if src == dst:
            return
        self.edges = [e for e in self.edges if not (e.src == src and e.src_port == src_port)]
        self.edges.append(FlowEdge(src, src_port, dst))

    def remove_edge(self, src: str, src_port: str) -> None:
        self.edges = [e for e in self.edges if not (e.src == src and e.src_port == src_port)]

    def outgoing(self, node_id: str, port: str) -> FlowEdge | None:
        for edge in self.edges:
            if edge.src == node_id and edge.src_port == port:
                return edge if self.get_node(edge.dst) else None
        return None

    def ensure_start(self, x: float = 60, y: float = 60) -> FlowNode:
        node = self.start_node()
        if node is None:
            node = FlowNode(type="start", x=x, y=y, params={})
            self.nodes.append(node)
        return node

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "enabled": self.enabled,
            "nodes": [node.to_dict() for node in self.nodes],
            "edges": [edge.to_dict() for edge in self.edges],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Flow":
        flow = cls(
            id=str(data.get("id") or new_id()),
            name=str(data.get("name") or tr("新流程")),
            enabled=bool(data.get("enabled", True)),
        )
        for item in data.get("nodes", []) or []:
            if isinstance(item, dict):
                flow.nodes.append(FlowNode.from_dict(item))
        ids = {node.id for node in flow.nodes}
        for item in data.get("edges", []) or []:
            if not isinstance(item, dict):
                continue
            edge = FlowEdge.from_dict(item)
            if edge.src in ids and edge.dst in ids and edge.src != edge.dst:
                flow.edges.append(edge)
        flow.ensure_start()
        return flow

    @classmethod
    def blank(cls, name: str = tr("新流程")) -> "Flow":
        flow = cls(name=name)
        flow.ensure_start()
        return flow


def iter_edges(flow: Flow) -> Iterable[FlowEdge]:
    return iter(flow.edges)
