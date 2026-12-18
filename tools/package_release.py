"""Bundle only project files. Never include local application data."""

from pathlib import Path
import argparse
import hashlib
from runpy import run_path
import shutil
import zipfile

root = Path(__file__).resolve().parents[1]
tag = run_path(str(root / "app" / "__init__.py"))["VERSION_TAG"]
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--output", type=Path, default=root / "dist" / "安可click")
out = parser.parse_args().output.resolve()
exe = out / "安可click.exe"
assert exe.is_file()
files = {
    root / p
    for p in (
        "README.md Workflow.md Classic.md main.py requirements.txt requirements-lock.txt install.bat run.bat build_exe.bat FoxholeClicker.spec selftest.py test_windows.py test_ui.py test_workflows.py LCA-Reader/reader.py LCA-Reader/LICENSE LCA-Reader/README.md LCA-Reader/build.bat"
    ).split()
}
for pattern in (
    "app/**/*.py",
    "docs/screenshots/*.png",
    "docs/release/*.txt",
    "app/locales/*.json",
    "tools/*.py",
    "assets/app.ico",
    "assets/app.png",
    "examples/*",
    "LCA-Reader/app_core/**/*.py",
):
    files.update(root.glob(pattern))
for prefix in ("7ad1", "36af", "3a27", "4b75"):
    files.add(next((root / "主题图片素材").glob(prefix + "*.png")))
src = out / f"EncoreClick-{tag}-source.zip"
with zipfile.ZipFile(src, "w", zipfile.ZIP_DEFLATED) as archive:
    for f in sorted(files):
        assert f.is_file() and not f.is_symlink()
        archive.write(f, f.relative_to(root).as_posix())
with zipfile.ZipFile(src) as archive:
    assert archive.testzip() is None
    for f in files:
        assert archive.read(f.relative_to(root).as_posix()) == f.read_bytes()
print(len(files), "verified")
binary = out / f"EncoreClick-{tag}-Windows-x64.zip"
with zipfile.ZipFile(binary, "w", zipfile.ZIP_STORED) as archive:
    for f in [exe, *sorted((root / "docs/release").glob("*.txt")), root / "build/LCA-Reader-source.zip"]:
        archive.write(f, "EncoreClick/" + f.name)
with zipfile.ZipFile(binary) as archive:
    assert archive.testzip() is None
dest = [src, exe, binary]
for f in [
    root / "Workflow.md",
    root / "build" / "LCA-Reader-source.zip",
    *sorted((root / "examples").glob("*")),
]:
    target = out / ("examples" if f.parent.name == "examples" else "") / f.name
    target.parent.mkdir(exist_ok=True)
    shutil.copyfile(f, target)
    dest.append(target)
if (root / "build/finalworkflow.png").exists():
    dest.append(out / "工作流预览.png")
    shutil.copyfile(root / "build/finalworkflow.png", dest[-1])
for i,title in enumerate(("月夜书房","紫藤琴音","冬日茶会","星河")):
    shot=root/"build"/f"art{i}.png"
    if shot.exists():
        dest.append(out/(title+".png"))
        shutil.copyfile(shot,dest[-1])
(out / "SHA256.txt").write_text(
    "".join(
        hashlib.sha256(p.read_bytes()).hexdigest() + "  " + p.relative_to(out).as_posix() + "\n" for p in dest
    ),
    encoding="utf8",
)
