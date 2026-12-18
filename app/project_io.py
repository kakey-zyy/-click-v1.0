"""Workflow interchange. Only recognized JSON, text, and referenced images are imported."""

from __future__ import annotations
from contextlib import contextmanager
from dataclasses import dataclass, field
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import subprocess
import sys
import tempfile
import tomllib
import zipfile

from .config import ROOT, TEMPLATE_DIR
from .automation.flow import Flow, new_id, NODE_DEFS
from .automation.graph import safe_image, check_structure, graph_mapping, arrange
from .i18n import tr
from .scripting.convert import script_to_flow
from .scripting.cards import import_cards

MAX_BYTES = 128 * 1024 * 1024
MAX_TEXT = 4_000_000
MAX_IMAGE = 24 * 1024 * 1024


@dataclass
class Project:
    flow: Flow
    text: str | None = None
    notices: list[str] = field(default_factory=list)


def require(condition):
    if not condition:
        raise ValueError(tr("无法识别的工程格式"))


def limited(data, limit):
    if len(data) > limit:
        raise ValueError(tr("工作流文件过大"))
    return data


def _read(path, limit):
    with path.open("rb") as file:
        return limited(file.read(limit + 1), limit)


def decode(data):
    limited(data, MAX_TEXT)
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16")
    try:
        return data.decode("utf-8-sig")
    except UnicodeError:
        return data.decode("gb18030")


@contextmanager
def atomic_output(path):
    with tempfile.NamedTemporaryFile(dir=path.parent, suffix=".tmp", delete=False) as stream:
        temp = Path(stream.name)
    try:
        yield temp
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def save_text(path, text):
    with atomic_output(path) as temp:
        temp.write_text(text, encoding="utf8", newline="\n")


def templates(flow, depth=0):
    if depth > 8:
        raise ValueError(tr("嵌套层级过多"))
    names = set()
    for node in flow.nodes:
        if node.type in ("find", "wait_find") and node.get("template"):
            names.update(node.get("template").split("|"))
        if node.type == "subflow":
            for key in ("source", "second"):
                if node.get(key):
                    names.update(templates(script_to_flow(node.get(key)), depth + 1))
    return names


def _rename_template(flow, name, new):
    from .scripting.convert import flow_to_script

    for node in flow.nodes:
        if node.get("template"):
            node.params["template"] = "|".join(
                new if s == name else s for s in node.get("template").split("|")
            )
        if node.type == "subflow":
            for key in ("source", "second"):
                if node.get(key):
                    sub = script_to_flow(node.get(key))
                    if name in templates(sub):
                        _rename_template(sub, name, new)
                        node.params[key] = flow_to_script(sub)


def save_package(path, flow, text):
    check_structure(flow)
    notices = []
    manifest = {
        "format": "Foxhole.Workflow",
        "version": 1,
        "graph": flow.to_dict(),
        "source": text,
        "assets": {},
    }
    total = 0
    with atomic_output(path) as temp, zipfile.ZipFile(temp, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name in sorted(templates(flow)):
            if not safe_image(name):
                raise ValueError(tr("无效的模板名：{0}", name))
            source = TEMPLATE_DIR / name
            if not source.is_file() or source.is_symlink():
                notices.append(tr("找不到模板图片：{0}", name))
                continue
            data = _read(source, MAX_IMAGE)
            total += len(data)
            if total > MAX_BYTES - MAX_TEXT:
                raise ValueError(tr("工作流文件过大"))
            archive.writestr("assets/" + name, data)
            manifest["assets"][name] = hashlib.sha256(data).hexdigest()
        document = json.dumps(manifest, ensure_ascii=False, allow_nan=False).encode("utf-8")
        archive.writestr("workflow.json", limited(document, MAX_TEXT))
    return notices


def _reader(blob):
    if getattr(sys, "frozen", False):
        executable = Path(sys._MEIPASS) / "LCA-Reader" / "LcaReader.exe"
        expected = Path(sys._MEIPASS) / "reader.sha256"
        if (
            not executable.is_file()
            or not expected.is_file()
            or hashlib.sha256(_read(executable, MAX_BYTES)).hexdigest()
            != expected.read_text("ascii").strip().lower()
        ):
            raise ValueError(tr("缺少匹配的 LCA 读取工具，请保留完整发布目录。"))
        cmd = [str(executable), "-", "-"]
    else:
        cmd = [sys.executable, str(ROOT / "LCA-Reader" / "reader.py"), "-", "-"]
    result = subprocess.run(
        cmd,
        input=blob,
        capture_output=True,
        timeout=40,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        env=dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1"),
    )
    if result.returncode:
        raise ValueError(tr("无法识别的工程格式"))
    return limited(result.stdout, MAX_BYTES)


def _unpack(blob):
    files = {}
    with zipfile.ZipFile(io.BytesIO(blob)) as archive:
        items = archive.infolist()
        if len(items) > 5000 or sum(i.file_size for i in items) > MAX_BYTES:
            raise ValueError(tr("工作流文件过大"))
        for info in items:
            path = PurePosixPath(info.filename.replace("\\", "/"))
            require(path.parts and not path.is_absolute() and ".." not in path.parts and ":" not in str(path))
            if info.is_dir():
                continue
            if path.name in ("workflow.json", "project.toml", "main.json", "scripts.lca1") or safe_image(
                path.name
            ):
                require(str(path) not in files)
                limit = (
                    MAX_IMAGE
                    if safe_image(path.name)
                    else (MAX_BYTES if path.name == "scripts.lca1" else MAX_TEXT)
                )
                if info.file_size > limit:
                    raise ValueError(tr("工作流文件过大"))
                files[str(path)] = limited(archive.read(info), limit)
    return files


def _raw_graph(data):
    require(isinstance(data, dict) and isinstance(data.get("nodes"), list) and 0 < len(data["nodes"]) <= 5000)
    require(isinstance(data.get("edges"), list) and len(data["edges"]) <= 12000)
    for n in data["nodes"]:
        require(isinstance(n, dict) and n.get("id") and n.get("type") in NODE_DEFS)
        require(
            isinstance(n.get("params", {}), dict)
            and set(n.get("params", {})) <= set(NODE_DEFS[n["type"]].default_params())
        )
        require(isinstance(n.get("line", 0), int) and 0 <= n.get("line", 0) < 10_000_000)
    graph = Flow.from_dict(data)
    require(len(graph.nodes) == len(data["nodes"]) and len(graph.edges) == len(data["edges"]))
    check_structure(graph)
    return graph


def same_graph(a, b):
    if graph_mapping(a, b) is not None:
        return True

    # Explicit graph syntax can include disconnected components.
    def identity(g):
        keys = {n.id: i for i, n in enumerate(g.nodes)}
        return (
            [(n.type, json.dumps(n.params, sort_keys=True)) for n in g.nodes],
            sorted((keys[e.src], e.src_port, keys[e.dst]) for e in g.edges),
        )

    return identity(a) == identity(b)


def _document(data, name):
    if isinstance(data, list) or isinstance(data, dict) and ("recorded_actions" in data or "actions" in data):
        from .scripting.replay import replay

        records = data if isinstance(data, list) else data.get("recorded_actions", data.get("actions"))
        script = replay(records)
        return Project(
            script_to_flow(script, name),
            script,
            [tr("录制已转换为顺序动作，同时发生的操作和路径可能有差异。")],
        )
    require(isinstance(data, dict))
    if data.get("format") == "Foxhole.Workflow":
        require(data.get("version") == 1)
        flow = _raw_graph(data["graph"])
        text = data.get("source")
        require(isinstance(text, str) and same_graph(flow, script_to_flow(text)))
        return Project(flow, text)
    if (
        isinstance(data.get("nodes"), list)
        and data["nodes"]
        and "type" in data["nodes"][0]
        and "card_id" not in data["nodes"][0]
    ):
        return Project(_raw_graph(data))
    notices = []
    graph = import_cards(data, name, notices)
    return Project(graph, None, notices)


def _store_assets(project, assets, hashes):
    from PySide6.QtCore import QByteArray, QBuffer, QIODevice
    from PySide6.QtGui import QImageReader

    needed = templates(project.flow)
    require(isinstance(hashes, dict) and set(hashes) <= needed)
    queue = []
    for name in sorted(needed):
        if not safe_image(name):
            raise ValueError(tr("无效的模板名：{0}", name))
        data = assets.get(name)
        if name in hashes:
            require(data is not None and hashlib.sha256(data).hexdigest() == hashes[name])
        if data is None:
            if not (TEMPLATE_DIR / name).is_file():
                project.notices.append(tr("找不到模板图片：{0}", name))
            continue
        limited(data, MAX_IMAGE)
        buf = QBuffer()
        buf.setData(QByteArray(data))
        buf.open(QIODevice.ReadOnly)
        reader = QImageReader(buf)
        size = reader.size()
        require(
            bytes(reader.format()) in (b"png", b"jpeg", b"bmp")
            and min(size.width(), size.height()) > 0
            and size.width() * size.height() <= 25_000_000
            and not reader.read().isNull()
        )
        queue.append((name, data))
    for name, data in queue:
        path = TEMPLATE_DIR / name
        suffix = hashlib.sha256(data).hexdigest()[:10]
        for i in range(101):
            if i:
                path = TEMPLATE_DIR / (
                    Path(name).stem[:185] + "_" + suffix + ("_" + str(i) if i > 1 else "") + Path(name).suffix
                )
            if path.is_symlink():
                continue
            try:
                with path.open("xb") as stream:
                    stream.write(data)
                break
            except FileExistsError:
                if path.is_file() and path.stat().st_size == len(data) and path.read_bytes() == data:
                    break
        else:
            raise ValueError(tr("无效的模板名：{0}", name))
        if path.name != name:
            _rename_template(project.flow, name, path.name)
            project.notices.append(tr("模板重名，已改用 {0}", path.name))
            project.text = None


def load_project(path):
    path = Path(path)
    if path.is_dir():
        path = path / "project.toml" if (path / "project.toml").is_file() else path / "workflow.json"
    name = path.stem
    assets = {}
    toml = None
    if path.suffix.lower() == ".toml":
        toml = _read(path, MAX_TEXT)
        path = path.with_name("workflow.json")
    blob = _read(path, MAX_BYTES)
    archive = blob.startswith(b"PK")
    if archive or blob.startswith(b"LCA1"):
        files = _unpack(blob) if archive else _unpack(_reader(blob))
        if "scripts.lca1" in files:
            files = _unpack(_reader(blob))
        json_files = [
            n for n in files if PurePosixPath(n).name == "workflow.json" or n == "workflows/main.json"
        ]
        require(len(json_files) == 1)
        key = json_files[0]
        prefix = key[: -len("workflow.json")] if key.endswith("workflow.json") else ""
        blob = files[key]
        toml = files.get(prefix + "project.toml")
        for n, value in files.items():
            basename = PurePosixPath(n).name
            if safe_image(basename) and n.startswith(prefix):
                require(basename not in assets or value == assets[basename])
                assets[basename] = value
        archive = True
    if toml:
        meta = tomllib.loads(decode(toml))
        info = meta.get("project", meta)
        name = str(info.get("name", info.get("title", name)))
    text = decode(blob)
    if archive or path.suffix.lower() == ".json" or text.lstrip().startswith("{"):
        document = json.loads(text)
        project = _document(document, name)
        hashes = (
            document.get("assets", {})
            if isinstance(document, dict) and document.get("format") == "Foxhole.Workflow"
            else {}
        )
    else:
        hashes = {}
        project = Project(script_to_flow(text, name), text)
        check_structure(project.flow)
    if not archive:
        folder = path.parent / "assets"
        if folder.is_dir() and folder.resolve().parent == path.parent.resolve():
            for image in templates(project.flow):
                if not safe_image(image):
                    continue
                file = folder / image
                if file.is_file() and not file.is_symlink():
                    assets[image] = _read(file, MAX_IMAGE)
    project.flow.id = new_id()
    _store_assets(project, assets, hashes)
    project.notices = list(dict.fromkeys(project.notices))
    return project


def from_macro(macro):
    flow = Flow.blank(macro.name)
    tail = flow.start_node()
    loop = None
    if macro.mode == "toggle":
        loop = flow.add_node("loop", 0, 0)
        loop.params.update(count=0, interval=macro.interval_ms)
        flow.set_edge(tail.id, "out", loop.id)
        tail = loop
    for action in macro.actions:
        n = flow.add_node("key" if action.type == "hold" else action.type, 0, 0)
        if n is None:
            raise ValueError(action.type)
        n.params.update({k: v for k, v in action.params.items() if k in n.params})
        if action.type == "hold":
            n.params.update(mode="hold", hold_ms=action.params.get("ms", 500))
        flow.set_edge(tail.id, "body" if tail is loop else "out", n.id)
        tail = n
    if loop and tail is not loop:
        end = flow.add_node("end_loop", 0, 0)
        flow.set_edge(tail.id, "out", end.id)
    arrange(flow)
    return flow


def reader_source():
    if getattr(sys, "frozen", False):
        return (Path(sys._MEIPASS) / "LCA-Reader-source.zip").read_bytes()
    root = ROOT / "LCA-Reader"
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in [
            root / "reader.py",
            root / "README.md",
            root / "LICENSE",
            root / "build.bat",
            *sorted((root / "app_core").rglob("*.py")),
        ]:
            archive.write(path, path.relative_to(ROOT).as_posix())
    return buffer.getvalue()


def workspace_projects(path):
    """Bring in workflows (including drafts) and templates, never window or hotkey bindings."""
    path = Path(path)
    if path.suffix.lower() != ".json":
        return None
    data = json.loads(decode(_read(path, MAX_TEXT)))
    if not isinstance(data, dict) or ("flows" not in data and "scripts" not in data):
        return None
    from .workspace import Workspace

    if not data.get("flows") and not data.get("scripts"):
        raise ValueError(tr("无法识别的工程格式"))
    for f in data.get("flows", []):
        _raw_graph(f)
    ws = Workspace.from_dict(data)
    items = []
    folder = path.parent / "templates"
    for f in ws.flows:
        doc = ws.script(f.id)
        project = Project(f, None if doc.dirty == "graph" else doc.text)
        assets = {}
        if folder.is_dir() and folder.resolve().parent == path.parent.resolve():
            for name in templates(f):
                if not safe_image(name):
                    continue
                file = folder / name
                if file.is_file() and not file.is_symlink():
                    assets[name] = _read(file, MAX_IMAGE)
        _store_assets(project, assets, {})
        if doc.dirty == "script":
            project.text = doc.text
        items.append((project, "script" if doc.dirty == "script" else None))
    return items
