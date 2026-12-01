#!/usr/bin/env bash
# AirGap Linux 一键构建（麒麟 / 统信 / 普通 Linux 桌面）
# 在目标架构的机器上直接运行，产出两个独立可执行文件。
set -euo pipefail

cd "$(dirname "$0")/.."
echo "=================================================="
echo " AirGap Linux 构建（当前架构: $(uname -m)）"
echo "=================================================="

if ! command -v python3 >/dev/null 2>&1; then
    echo "[错误] 未找到 python3，请先安装 Python 3.10+"
    exit 1
fi
python3 --version

echo "[1/3] 安装依赖..."
python3 -m pip install --upgrade pip
python3 -m pip install -r sender/requirements.txt -r receiver/requirements.txt pyinstaller

echo "[2/3] 构建发送端 AirGap-Sender ..."
python3 -m PyInstaller windows/sender.spec --distpath dist --workpath build --noconfirm --clean

echo "[3/3] 构建接收端 AirGap-Receiver ..."
python3 -m PyInstaller windows/receiver.spec --distpath dist --workpath build --noconfirm --clean

echo "=================================================="
echo " 构建完成："
echo "   $(pwd)/dist/AirGap-Sender"
echo "   $(pwd)/dist/AirGap-Receiver"
echo "   （用 file 命令确认架构，拷到同架构的麒麟机器即可）"
echo "=================================================="
