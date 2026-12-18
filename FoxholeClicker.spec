# -*- mode: python ; coding: utf-8 -*-


from PyInstaller.utils.hooks import collect_data_files,collect_submodules
from pathlib import Path
from runpy import run_path
from PyInstaller.utils.win32 import versioninfo as vi

metadata = run_path(str(Path(SPECPATH) / "app" / "__init__.py"))
version = metadata["__version__"]
parts = tuple(map(int, version.split(".")))
numeric = parts + (0,) * (4 - len(parts))
fields = {
    "CompanyName": "Kakey",
    "FileDescription": "安可click",
    "FileVersion": version,
    "InternalName": "EncoreClick",
    "OriginalFilename": "安可click.exe",
    "ProductName": "安可click",
    "ProductVersion": metadata["VERSION_TAG"],
}
win_version = vi.VSVersionInfo(
    ffi=vi.FixedFileInfo(filevers=numeric, prodvers=numeric, fileType=1),
    kids=[
        vi.StringFileInfo([vi.StringTable("080404B0", [vi.StringStruct(k, v) for k, v in fields.items()])]),
        vi.VarFileInfo([vi.VarStruct("Translation", [2052, 1200])]),
    ],
)
winrt_tables=collect_data_files("winrt",includes=["**/*.pywinrt"])
a = Analysis(
    ['main.py'],
    pathex=[],
    binaries=[],
    datas=winrt_tables+[
        ('LCA-Reader/dist/LcaReader.exe','LCA-Reader'),('build/reader.sha256','.'),
        ('build/LCA-Reader-source.zip','.'),('build/reader-sample.lca','.'),
        ('app/locales/*.json','app/locales')]+[
        ('主题图片素材/'+prefix+'*.png','主题图片素材')
        for prefix in ('7ad1','36af','3a27','4b75')
    ],
    hiddenimports=['mss.windows', 'app.scripting.convert']+collect_submodules('winrt'),
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['tkinter', 'PySide6.QtWebEngineCore'],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='安可click',
    version=win_version,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=['assets/app.ico'],
)
