# -*- mode: python ; coding: utf-8 -*-
import sys
from pathlib import Path

from PyInstaller.utils.hooks import (
    collect_data_files,
    collect_submodules,
    copy_metadata,
)

raiz = Path(SPECPATH)
datas = [
    (str(raiz / "app" / "web" / "templates"), "app/web/templates"),
    (str(raiz / "app" / "web" / "static"), "app/web/static"),
]
datas += collect_data_files("apscheduler")
datas += copy_metadata("apscheduler")

hiddenimports = collect_submodules("uvicorn") + collect_submodules("apscheduler")
for modulo in ("multipart", "python_multipart", "sqlalchemy.dialects.sqlite"):
    try:
        __import__(modulo)
    except ImportError:
        continue
    hiddenimports.append(modulo)
if sys.platform == "win32":
    hiddenimports.append("pystray._win32")

a = Analysis(
    [str(raiz / "radar.py")],
    pathex=[str(raiz)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Radar",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="Radar",
)
