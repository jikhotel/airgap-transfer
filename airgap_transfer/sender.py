"""B 端发送器：把文件播成一串二维码。

在无法联网的 B 网络机器上运行，占据屏幕的一块区域（默认全屏），
按设定帧率逐帧显示二维码。A 网络只要能"看到"这块屏幕就能还原文件。
"""

from __future__ import annotations

import argparse
import os
import sys
import time
import tkinter as tk

from PIL import Image, ImageTk

from .protocol import build_done_packet, build_packets, pack_packet
from .qr import encode_qr


def _photo_from_qr(array: "object", size: int, invert: bool) -> ImageTk.PhotoImage:
    im = Image.fromarray(array, mode="L")
    im = im.resize((size, size), Image.Resampling.NEAREST)
    if invert:
        im = Image.eval(im, lambda v: 255 - v)
    return ImageTk.PhotoImage(im)


class SenderApp:
    def __init__(self, args: argparse.Namespace) -> None:
        self.args = args
        with open(args.file, "rb") as fh:
            data = fh.read()
        meta_packet, packets, meta = build_packets(
            data, args.file, args.chunk, args.k, args.r
        )
        self.meta = meta
        # 首帧放元信息，后面是数据/校验包；整体循环 cycles 轮
        done_packet = build_done_packet(meta_packet.session, meta, meta.total + 1)
        stream = [meta_packet] + packets + [done_packet]
        self.stream = [pack_packet(p.session, p.kind, p.seq, p.block, p.idx, p.payload) for p in stream]
        self.total = len(self.stream)
        self.cycles = args.cycles
        self.done_cycles = 0
        self.cursor = 0
        self.sent = 0
        self.started = time.time()
        self.running = True

        self.root = tk.Tk()
        self.root.title(f"AirGap Sender — {meta.name} ({len(data)} bytes)")
        self.root.configure(bg="white" if not args.invert else "black")
        if args.fullscreen:
            self.root.attributes("-fullscreen", True)
        self.root.bind("<Escape>", lambda _e: self.stop())
        self.root.protocol("WM_DELETE_WINDOW", self.stop)

        self.qr_label = tk.Label(self.root, bg="white" if not args.invert else "black")
        self.qr_label.pack(expand=True)
        text_color = "black" if not args.invert else "white"
        self.info = tk.Label(
            self.root,
            text="",
            fg=text_color,
            bg="white" if not args.invert else "black",
            font=("Menlo", 13),
        )
        self.info.pack(side="bottom", pady=6)
        self._photo = None

    def stop(self) -> None:
        self.running = False
        try:
            self.root.destroy()
        except Exception:
            pass

    def start(self) -> None:
        self.root.after(80, self._tick)
        self.root.mainloop()

    def _tick(self) -> None:
        if not self.running:
            return
        if self.cursor >= self.total:
            self.done_cycles += 1
            self.cursor = 0
            if self.cycles and self.done_cycles >= self.cycles:
                self.info.configure(text=f"完成：共播放 {self.sent} 帧。可关闭窗口。")
                self.root.after(2000, self.stop)
                return

        raw = self.stream[self.cursor]
        array = encode_qr(raw, ec_level=self.args.ec_level, scale=self.args.scale)
        self._photo = _photo_from_qr(array, self.args.size, self.args.invert)
        self.qr_label.configure(image=self._photo)

        self.cursor += 1
        self.sent += 1
        elapsed = max(time.time() - self.started, 1e-6)
        percent = self.cursor / self.total * 100
        self.info.configure(
            text=(
                f"{self.meta.name} | {self.meta.size} B | "
                f"帧 {self.cursor}/{self.total} ({percent:.1f}%) | "
                f"轮 {self.done_cycles + 1}{'/' + str(self.cycles) if self.cycles else '/∞'} | "
                f"已播 {self.sent} | {self.sent / elapsed:.1f} fps | Esc 退出"
            )
        )
        self.root.after(max(1, int(1000 / self.args.fps)), self._tick)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="B 端：把文件播成二维码流")
    p.add_argument("file", help="要发送的文件路径")
    p.add_argument("--fps", type=float, default=15.0, help="每秒帧数，默认 15")
    p.add_argument("--chunk", type=int, default=2200, help="每包载荷字节数，默认 2200（QR M 级上限约 2300）")
    p.add_argument("--k", type=int, default=32, help="每组数据分包数，默认 32")
    p.add_argument("--r", type=int, default=8, help="每组校验分包数（可容忍丢失的包数），默认 8")
    p.add_argument("--ec-level", type=int, default=2, help="二维码纠错级别：1=L, 2=M, 3=Q, 4=H；默认 2")
    p.add_argument("--size", type=int, default=900, help="二维码显示边长（像素），默认 900")
    p.add_argument("--scale", type=int, default=4, help="二维码模块放大倍数，默认 4")
    p.add_argument("--cycles", type=int, default=3, help="完整播放轮数，0=无限循环，默认 3")
    p.add_argument("--fullscreen", action="store_true", help="全屏显示")
    p.add_argument("--invert", action="store_true", help="反色显示（白码黑底）")
    args = p.parse_args(argv)

    if not os.path.isfile(args.file):
        print(f"文件不存在：{args.file}", file=sys.stderr)
        return 2
    if args.k + args.r > 255:
        print("k+r 必须 <= 255", file=sys.stderr)
        return 2

    app = SenderApp(args)
    print(
        f"开始发送 {args.file}: meta + {app.total - 1} 包, "
        f"{app.meta.nblocks} 组, 预计 {app.total / args.fps:.1f} 秒/轮",
        flush=True,
    )
    app.start()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
