# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 配置：把接收端打包成单个 exe。"""
from pathlib import Path

ROOT = Path(SPECPATH).parent
RECEIVER = ROOT / "receiver"

a = Analysis(
    [str(RECEIVER / "receiver_gui.py")],
    pathex=[str(RECEIVER)],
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
        "cv2",
        "mss",
        "mss.base",
        "mss.windows",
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
    name="AirGap-Receiver",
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
    icon=None,
)
