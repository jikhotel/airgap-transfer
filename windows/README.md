# Windows 零安装程序

目标：产出两个**独立 exe**，拷到隔离网络机器双击即用，不需要装 Python、不需要装依赖、不需要联网。

由于 macOS 不能交叉编译 Windows exe，这里提供两条构建路径。构建只需在一台能联网的 Windows 机器（或云端）做一次，产出的 exe 拿到现场就能用。

---

## 方案 A：云端自动构建（推荐，本机完全不用装 Python）

我已经配置好 GitHub Actions。把项目推到 GitHub 后：

1. 打开仓库页面 → **Actions** 标签
2. 左侧选 **Build Windows EXE** → 点 **Run workflow**
3. 等约 3~5 分钟，构建完成后点进那次运行
4. 页面底部 **Artifacts** 里下载 `AirGap-Windows-EXE`（zip）
5. 解压得到 `AirGap-Sender.exe` 和 `AirGap-Receiver.exe`

也可以给仓库打一个 `v` 开头的 tag（如 `v1.0`），推送后自动触发构建。

---

## 方案 B：Windows 本地一键构建

在一台**已装 Python 3.10+** 的 Windows 机器上：

1. 把整个 `airgap-transfer` 文件夹拷过去
2. 进入 `windows/` 目录，**双击 `build_windows.bat`**
3. 脚本自动装依赖并构建，完成后显示两个 exe 的路径

产出位置：

```
airgap-transfer\dist\AirGap-Sender.exe
airgap-transfer\dist\AirGap-Receiver.exe
```

脚本会先把 `sender/requirements.txt` 和 `receiver/requirements.txt` 的依赖都装上（含 pyinstaller），然后分别打包。

---

## 现场使用

| 文件 | 放到哪 | 用法 |
|---|---|---|
| `AirGap-Sender.exe` | B 网络，有文件的机器 | 双击，选文件，勾选全屏 + 置顶，点开始 |
| `AirGap-Receiver.exe` | A 网络，能看到 B 屏幕的机器 | 双击，选采集源，框选二维码区域，点开始接收 |

- 两个 exe 互不依赖，各自单独拷走即可。
- 无需安装、无需 Python、无需联网。
- 首次运行 Windows 可能弹"Windows 保护了你的电脑"→ 点 **更多信息 → 仍要运行**（PyInstaller 未签名，属正常现象）。
- exe 是单文件，启动时会解压到临时目录，首次启动稍慢（几秒）。

## 参数

GUI 里的参数与 macOS 版完全一致，见各自的 README：

- 发送端：`sender/README.md`
- 接收端：`receiver/README.md`

常用：发送端设 **L 级 / 2900B / 每帧 4 码 / 15fps**，接收端框选二维码区域。

---

## 高级：自己改后重新打包

修改 `sender/sender_gui.py` 或 `receiver/receiver_gui.py` 后，重跑 `build_windows.bat` 即可。

PyInstaller 配置在 `windows/sender.spec` 和 `windows/receiver.spec`，已包含所有隐藏导入（zxingcpp、cv2、mss、tkinter 等）。若新增第三方库，在对应 spec 的 `hiddenimports` 里补一行。

## 常见问题

**Q：exe 打开闪退？**
A：exe 是 GUI 模式，报错不显示。临时把 spec 里的 `console=False` 改成 `True` 重新构建，就能看到黑框里的错误信息。

**Q：接收端 exe 找不到摄像头/屏幕？**
A：确认 Windows 允许应用访问摄像头；屏幕采集用 mss，需显示器正常连接。

**Q：能做成真正的一个文件都不解压吗？**
A：PyInstaller 的 `--onefile` 就是当前方式（启动时解压到临时目录）。若想完全不解压，可改成 `--onedir`（一个文件夹，启动快但文件多），把 spec 里的 EXE 配置改为 COLLECT 即可。
