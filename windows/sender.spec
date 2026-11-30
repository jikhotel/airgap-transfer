# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 配置：把发送端打包成单个 exe。"""
from pathlib import Path

ROOT = Path(SPECPATH).parent          # windows/ 的上一级 = 项目根目录
SENDER = ROOT / "sender"

a = Analysis(
    [str(SENDER / "sender_gui.py")],
    pathex=[str(SENDER)],
    binaries=[],
    datas=[],
    hiddenimports=[
        "core",
        "core.fec",
        "core.protocol",
        "core.qr",
        "zxingcpp",
        "zxingcpp.zxingcpp",
        "numpy",
        "PIL",
        "PIL.Image",
        "PIL.ImageTk",
        "tkinter",
    ],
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
    name="AirGap-Sender",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,               # GUI 程序，不弹黑框
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=None,
)
