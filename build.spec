# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 单文件打包配置：python -m PyInstaller build.spec"""
from PyInstaller.utils.hooks import collect_submodules

hiddenimports = (
    collect_submodules("apscheduler")
    + collect_submodules("sqlalchemy.dialects.sqlite")
    + ["markdown_it", "cryptography", "dotenv", "uvicorn.logging", "uvicorn.loops.auto",
       "uvicorn.protocols.http.auto", "uvicorn.lifespan.on"]
)

a = Analysis(
    ["main.py"],
    pathex=["."],
    binaries=[],
    datas=[("static", "static"), ("docs/模板配置规范.json", "docs")],
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="wxpublish",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
