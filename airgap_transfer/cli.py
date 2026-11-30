"""统一命令行入口：airgap send / airgap recv / airgap selftest。"""

from __future__ import annotations

import sys

from . import __version__

HELP = f"""airgap {__version__} — 跨物理隔离网络，用屏幕二维码单向传输文件

用法:
  airgap send  <文件> [选项]     B 端：在屏幕上播放二维码流
  airgap recv  [选项]            A 端：采集屏幕/摄像头并还原文件
  airgap selftest                 自测：协议 + 真实二维码回环

各子命令用 --help 查看完整参数。常用示例:
  airgap send report.pdf --fps 15 --fullscreen
  airgap recv --source screen --region 0,0,1920,1080 --out report.pdf
  airgap recv --source camera:0
"""


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(HELP)
        return 0
    if argv[0] == "--version":
        print(f"airgap {__version__}")
        return 0

    cmd, rest = argv[0], argv[1:]
    if cmd == "send":
        from .sender import main as send_main

        return send_main(rest)
    if cmd == "recv":
        from .receiver import main as recv_main

        return recv_main(rest)
    if cmd == "selftest":
        from .selftest import main as selftest_main

        return selftest_main(rest)
    print(f"未知命令：{cmd}\n", file=sys.stderr)
    print(HELP, file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
