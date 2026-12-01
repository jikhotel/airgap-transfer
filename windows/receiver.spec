# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 配置：把接收端打包成单个可执行文件（Windows exe / Linux ELF）。"""
import sys
from pathlib import Path

ROOT = Path(SPECPATH).parent
RECEIVER = ROOT / "receiver"

# mss 按平台用不同的后端模块，只把当前平台的打进去
MSS_MODULES = ["mss", "mss.base"]
if sys.platform == "win32":
    MSS_MODULES += ["mss.windows"]
elif sys.platform == "darwin":
    MSS_MODULES += ["mss.darwin"]
else:
    MSS_MODULES += ["mss.linux"]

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
        *MSS_MODULES,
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
