# Linux / 麒麟系统 零安装程序

银河麒麟、统信 UOS 等都是 Linux。Windows 的 `.exe` 不能直接在上面运行，所以单独提供 Linux 版可执行文件（无扩展名，赋予执行权限后双击或命令行启动）。

架构要对得上：

| 机器 CPU | 架构名 | 用哪个产物 |
|---|---|---|
| 飞腾、鲲鹏、多数国产 ARM | `aarch64` / `arm64` | ARM64 版 |
| Intel/AMD x86 机器 | `x86_64` / `amd64` | x86_64 版 |

在麒麟终端里用 `uname -m` 查看架构。

---

## 获取方式

### 方式 A：GitHub Actions 构建（推荐，本机不用装东西）

仓库 https://github.com/jikhotel/airgap-transfer 已配置好 Linux 构建：

1. 打开仓库 → **Actions** → 左侧 **Build Linux (Kylin)**
2. 点 **Run workflow** → 绿色按钮确认
3. 跑完后下载两个 artifact：
   - `AirGap-Linux-x86_64`（Intel/AMD）
   - `AirGap-Linux-arm64`（飞腾/鲲鹏）
4. 按你的机器架构选一个，解压得到 `AirGap-Sender` 和 `AirGap-Receiver`

### 方式 B：在麒麟本机构建（兼容性最好）

如果下载版在你的麒麟上提示 `GLIBC_2.xx not found`（老版本麒麟的 glibc 太旧），就在目标机器上自己构建——这样编出来的二进制和本机 glibc 完全匹配：

```bash
# 1. 确保有 python3 和 tkinter
sudo apt install python3 python3-pip python3-tk      # 麒麟/统信（Debian 系）
# 或银河麒麟的 yum/dnf 系：
sudo yum install python3 python3-pip python3-tkinter

# 2. 进去跑一键脚本
cd airgap-transfer/linux
chmod +x build_linux.sh
./build_linux.sh
```

产出在 `dist/AirGap-Sender` 和 `dist/AirGap-Receiver`。

---

## 现场使用

把对应架构的两个可执行文件拷到目标机器：

```bash
chmod +x AirGap-Sender AirGap-Receiver
./AirGap-Sender       # B 网络
./AirGap-Receiver     # A 网络
```

桌面环境里也可以右键 → 属性 → 允许作为程序执行，然后双击。

- 两个程序各自独立，不需要 Python、不需要联网。
- 接收端默认保存到可执行文件同目录下的 `AirGap接收文件/` 文件夹，可在界面里改。
- 若提示缺少 `libtk` / `libX11`，安装图形库：
  ```bash
  sudo apt install tk libx11-6 libxcb1
  ```
- 无图形桌面（纯命令行服务器）无法运行 GUI 程序。

## 已知限制

- **架构必须匹配**：x86_64 的程序不能在 arm64 上跑，反之亦然。用 `uname -m` 确认。
- **glibc 兼容**：GitHub 构建用的是较新的 glibc。如果老版本麒麟报 `GLIBC_2.xx not found`，用方式 B 在本机重建。
- 屏幕采集依赖 X11 Wayland 下可能不可用，建议在 X11 会话中使用；摄像头走 `camera:0`。
