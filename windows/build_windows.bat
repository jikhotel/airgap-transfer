@echo off
chcp 65001 >nul
setlocal enabledelayedexpansion

echo ==================================================
echo  AirGap Windows EXE 一键构建
echo  产出两个独立 exe，拷到隔离网络机器即可双击运行
echo ==================================================
echo.

cd /d "%~dp0\.."

where python >nul 2>nul
if errorlevel 1 (
    echo [错误] 未找到 Python。请先安装 Python 3.10+ 并勾选 "Add Python to PATH"。
    pause
    exit /b 1
)

python --version

echo.
echo [1/3] 安装构建依赖...
python -m pip install --upgrade pip
python -m pip install -r sender\requirements.txt -r receiver\requirements.txt pyinstaller
if errorlevel 1 (
    echo [错误] 依赖安装失败
    pause
    exit /b 1
)

echo.
echo [2/3] 构建发送端 AirGap-Sender.exe ...
python -m PyInstaller windows\sender.spec --distpath dist --workpath build --noconfirm --clean
if errorlevel 1 (
    echo [错误] 发送端构建失败
    pause
    exit /b 1
)

echo.
echo [3/3] 构建接收端 AirGap-Receiver.exe ...
python -m PyInstaller windows\receiver.spec --distpath dist --workpath build --noconfirm --clean
if errorlevel 1 (
    echo [错误] 接收端构建失败
    pause
    exit /b 1
)

echo.
echo ==================================================
echo  构建完成！
echo  发送端: %cd%\dist\AirGap-Sender.exe
echo  接收端: %cd%\dist\AirGap-Receiver.exe
echo.
echo  两个 exe 各自独立，无需安装 Python 或任何依赖。
echo  直接拷到对应网络机器双击运行即可。
echo ==================================================
pause
