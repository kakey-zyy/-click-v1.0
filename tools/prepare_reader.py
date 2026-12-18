"""Prepare the standalone LCA-Reader distribution and a generated test file."""

from pathlib import Path
import hashlib
import json
import sys
import zipfile

root = Path(__file__).resolve().parent.parent
reader = root / "LCA-Reader"
build = root / "build"
build.mkdir(exist_ok=True)
exe = reader / "dist" / "LcaReader.exe"
(build / "reader.sha256").write_text(hashlib.sha256(exe.read_bytes()).hexdigest(), encoding="ascii")
with zipfile.ZipFile(build / "LCA-Reader-source.zip", "w", compression=zipfile.ZIP_DEFLATED) as archive:
    for f in [
        reader / "reader.py",
        reader / "README.md",
        reader / "LICENSE",
        reader / "build.bat",
        *sorted((reader / "app_core").rglob("*.py")),
    ]:
        archive.write(f, f.relative_to(root).as_posix())
sys.path.insert(0, str(reader))
from app_core.lca_format.container import seal_lca_bytes

demo = {
    "workflow": {
        "cards": [
            {"id": 1, "task_type": "线程起点"},
            {"id": 2, "task_type": "延迟", "parameters": {"fixed_delay": 0.01}},
        ],
        "connections": [{"start_card_id": 1, "end_card_id": 2, "type": "sequential"}],
    }
}
(build / "reader-sample.lca").write_bytes(
    seal_lca_bytes({"workflows/main.json": json.dumps(demo).encode("utf8")})
)
