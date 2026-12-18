"""Independent LCA project reader CLI. SPDX-License-Identifier: AGPL-3.0-only

Reads an LCA Python project using upstream's unmodified format library.
Writes a plain ZIP containing the main JSON and ordinary still images.
"""

import io
from pathlib import Path, PurePosixPath
import sys
import zipfile
from app_core.lca_format.container import unseal_lca_bytes
from app_core.lca_format.constants import ENTRY_WORKFLOW


def convert(blob):
    if len(blob) > 128 * 1024 * 1024:
        raise ValueError("Input exceeds 128 MiB")
    files = unseal_lca_bytes(blob)
    if ENTRY_WORKFLOW not in files:
        raise ValueError("No main workflow")
    output = io.BytesIO()
    total = 0
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as dst:
        for name, value in files.items():
            path = PurePosixPath(name.replace("\\", "/"))
            if path.is_absolute() or ".." in path.parts or ":" in str(path):
                raise ValueError("Invalid entry")
            if name == ENTRY_WORKFLOW or path.suffix.lower() in (".png", ".jpg", ".jpeg", ".bmp"):
                total += len(value)
                if total > 128 * 1024 * 1024:
                    raise ValueError("Output exceeds 128 MiB")
                dst.writestr(str(path), value)
    return output.getvalue()


def main():
    if len(sys.argv) != 3:
        print(
            "LCA Reader · AGPL-3.0 · wuzhijing88/LCA\nLcaReader INPUT.lca OUTPUT.zip\nUse - for stdin or stdout."
        )
        return 2
    src, dst = sys.argv[1:]
    if src == "-":
        blob = sys.stdin.buffer.read(128 * 1024 * 1024 + 1)
    else:
        with Path(src).open("rb") as stream:
            blob = stream.read(128 * 1024 * 1024 + 1)
    out = convert(blob)
    if dst == "-":
        sys.stdout.buffer.write(out)
    else:
        with Path(dst).open("xb") as stream:
            stream.write(out)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        print(str(exc)[:400], file=sys.stderr)
        sys.exit(1)
