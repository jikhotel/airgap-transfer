#!/usr/bin/env python3
"""B 端发送器 GUI —— 可独立拷贝到隔离网络机器运行。

把文件播成一串二维码。界面上的参数分两类：
  · 实时生效：帧率、显示尺寸、轮数、反色（边播边调，立即响应）
  · 重启生效：分包载荷、k/r、二维码纠错级别、模块放大倍数
    改完点「应用新参数并重新开始」，会话 ID 保持不变，接收端会自动清空重收。
"""

from __future__ import annotations

import argparse
import hashlib
import os
import sys
import time
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

from PIL import Image, ImageTk

from core.protocol import build_done_packet, build_packets, pack_packet
from core.qr import encode_qr

EC_MAP = {"L": 1, "M": 2, "Q": 3, "H": 4}
EC_REVERSE = {v: k for k, v in EC_MAP.items()}


class SenderGUI:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("AirGap 发送端 (B) — 屏幕二维码文件传输")
        self.root.geometry("1180x820")
        self.root.minsize(900, 650)

        # --- 变量 ---
        self.var_path = tk.StringVar()
        self.var_fps = tk.DoubleVar(value=15.0)
        self.var_chunk = tk.IntVar(value=2900)
        self.var_k = tk.IntVar(value=32)
        self.var_r = tk.IntVar(value=8)
        self.var_ec = tk.StringVar(value="L")
        self.var_size = tk.IntVar(value=900)
        self.var_slots = tk.IntVar(value=1)
        self.var_scale = tk.IntVar(value=4)
        self.var_cycles = tk.IntVar(value=0)  # 默认无限循环，接收端凑齐后才停
        self.var_fullscreen = tk.BooleanVar(value=False)
        self.var_topmost = tk.BooleanVar(value=True)
        self.var_invert = tk.BooleanVar(value=False)

        # --- 运行状态 ---
        self.running = False
        self.dirty = False
        self.stream: list[bytes] = []
        self.session: int | None = None
        self.meta = None
        self.cursor = 0
        self.done_cycles = 0
        self.total = 0
        self.sent_frames = 0
        self.sent_packets = 0
        self.started = 0.0
        self.photo = None
        self._real_fps = 0.0
        self._last_fps_check = 0.0
        self._fps_counter = 0

        self._build_ui()
        self.root.protocol("WM_DELETE_WINDOW", self.stop)
        self.root.bind("<Escape>", lambda _e: self.stop() if self.running else None)

    # ---------------- UI ----------------
    def _build_ui(self) -> None:
        style = ttk.Style()
        style.configure("Title.TLabel", font=("PingFang SC", 14, "bold"))
        style.configure("Hint.TLabel", font=("PingFang SC", 10), foreground="#666")
        style.configure("Run.TButton", font=("PingFang SC", 12, "bold"))

        top = ttk.Frame(self.root, padding=10)
        top.pack(side="top", fill="x")
        ttk.Label(top, text="① 选择要发送的文件", style="Title.TLabel").grid(row=0, column=0, sticky="w", columnspan=3)
        ttk.Entry(top, textvariable=self.var_path, width=70).grid(row=1, column=0, sticky="we", padx=(0, 6))
        ttk.Button(top, text="浏览…", command=self._browse).grid(row=1, column=1)
        ttk.Button(top, text="读取信息", command=self._refresh_info).grid(row=1, column=2, padx=(6, 0))
        top.columnconfigure(0, weight=1)
        self.info = ttk.Label(top, text="未选择文件", style="Hint.TLabel", wraplength=1080, justify="left")
        self.info.grid(row=2, column=0, columnspan=3, sticky="w", pady=(6, 0))

        main = ttk.Frame(self.root, padding=10)
        main.pack(side="top", fill="both", expand=True)

        left = ttk.LabelFrame(main, text="② 传输参数", padding=12)
        left.pack(side="left", fill="y", padx=(0, 10))
        ttk.Label(left, text="实时生效：帧率 / 尺寸 / 轮数 / 反色\n重启生效：载荷 / k / r / 纠错 / 放大", style="Hint.TLabel", wraplength=280).pack(anchor="w", pady=(0, 10))

        rows = [
            ("帧率 (fps)", self.var_fps, 1, 60, 1, "实时"),
            ("二维码边长 (px)", self.var_size, 300, 1600, 50, "实时"),
            ("播放轮数 (0=无限)", self.var_cycles, 0, 100, 1, "实时"),
        ]
        for label, var, lo, hi, step, tag in rows:
            f = ttk.Frame(left)
            f.pack(fill="x", pady=3)
            ttk.Label(f, text=label, width=19).pack(side="left")
            ttk.Spinbox(f, from_=lo, to=hi, increment=step, textvariable=var, width=9).pack(side="left")
            ttk.Label(f, text=tag, style="Hint.TLabel").pack(side="left", padx=6)

        rows2 = [
            ("每包载荷 (B)", self.var_chunk, 500, 2900, 100),
            ("数据包数 k", self.var_k, 4, 200, 4),
            ("校验包数 r", self.var_r, 0, 100, 2),
            ("模块放大", self.var_scale, 1, 10, 1),
        ]
        for label, var, lo, hi, step in rows2:
            f = ttk.Frame(left)
            f.pack(fill="x", pady=3)
            ttk.Label(f, text=label, width=19).pack(side="left")
            sp = ttk.Spinbox(f, from_=lo, to=hi, increment=step, textvariable=var, width=9)
            sp.pack(side="left")
            var.trace_add("write", lambda *_a: self._mark_dirty())

        f = ttk.Frame(left)
        f.pack(fill="x", pady=3)
        ttk.Label(f, text="每帧二维码数", width=19).pack(side="left")
        ttk.Spinbox(f, from_=1, to=8, increment=1, textvariable=self.var_slots, width=9).pack(side="left")
        ttk.Label(f, text="1~8，越大越快", style="Hint.TLabel").pack(side="left", padx=6)
        self.var_slots.trace_add("write", lambda *_a: self._mark_dirty())

        f = ttk.Frame(left)
        f.pack(fill="x", pady=3)
        ttk.Label(f, text="二维码纠错", width=19).pack(side="left")
        cb = ttk.Combobox(f, textvariable=self.var_ec, values=list(EC_MAP), state="readonly", width=7)
        cb.pack(side="left")
        self.var_ec.trace_add("write", lambda *_a: self._mark_dirty())

        ttk.Checkbutton(left, text="全屏显示（推荐）", variable=self.var_fullscreen).pack(anchor="w", pady=(10, 2))
        ttk.Checkbutton(left, text="窗口置顶（防止二维码被遮挡）", variable=self.var_topmost).pack(anchor="w", pady=2)
        ttk.Checkbutton(left, text="反色显示（白码黑底）", variable=self.var_invert).pack(anchor="w", pady=2)

        self.apply_btn = ttk.Button(left, text="应用新参数并重新开始", command=self._apply_params, state="disabled")
        self.apply_btn.pack(fill="x", pady=(12, 0))

        right = ttk.Frame(main)
        right.pack(side="left", fill="both", expand=True)
        self.qr_label = tk.Label(right, bg="white", text="\n\n二维码将显示在这里\n选择文件并点击「开始发送」\n\n", font=("PingFang SC", 14), fg="#888")
        self.qr_label.pack(fill="both", expand=True)
        self.status = ttk.Label(right, text="状态：待机", font=("Menlo", 11), anchor="w")
        self.status.pack(side="bottom", fill="x", pady=(6, 0))

        bottom = ttk.Frame(self.root, padding=(10, 6, 10, 12))
        bottom.pack(side="bottom", fill="x")
        self.start_btn = ttk.Button(bottom, text="▶ 开始发送", style="Run.TButton", command=self.start)
        self.start_btn.pack(side="left")
        self.stop_btn = ttk.Button(bottom, text="■ 停止", command=self.stop, state="disabled")
        self.stop_btn.pack(side="left", padx=8)
        self.resend_btn = ttk.Button(bottom, text="↻ 重新发送", command=self.resend, state="disabled")
        self.resend_btn.pack(side="left", padx=8)
        ttk.Label(bottom, text="提示：先让接收端「开始接收」，再点这里开始发送；帧率可调高，但接收端采集跟不上会丢帧。", style="Hint.TLabel").pack(side="left", padx=12)

    # ---------------- 参数处理 ----------------
    def _mark_dirty(self) -> None:
        if self.running:
            self.dirty = True
            self.apply_btn.configure(state="normal", text="⚠ 应用新参数并重新开始")

    def _browse(self) -> None:
        path = filedialog.askopenfilename(title="选择要发送的文件")
        if path:
            self.var_path.set(path)
            self._refresh_info()

    def _refresh_info(self) -> None:
        path = self.var_path.get().strip()
        if not os.path.isfile(path):
            self.info.configure(text="未选择有效文件")
            return
        data = open(path, "rb").read()
        chunk, k, r = self.var_chunk.get(), self.var_k.get(), self.var_r.get()
        if k <= 0 or chunk <= 0 or k + r > 255:
            self.info.configure(text="参数无效：k/r 需为正且 k+r ≤ 255")
            return
        packets = ((len(data) + chunk * k - 1) // (chunk * k)) * (k + r)
        slots = max(int(self.var_slots.get()), 1)
        digest = hashlib.sha256(data).hexdigest()[:16]
        seconds = (packets + 1) / max(self.var_fps.get(), 0.1)
        per_frame = chunk * slots * k / (k + r)
        self.info.configure(
            text=f"{os.path.basename(path)} | {len(data):,} 字节 | SHA256 {digest}… | "
                 f"约 {packets} 包 | 每轮约 {seconds:.1f} 秒 | "
                 f"每帧 {slots} 码 / {per_frame/1024:.1f} KiB | "
                 f"有效速率约 {per_frame*self.var_fps.get()/1024:.1f} KiB/s"
        )

    def _apply_params(self) -> None:
        if not self.running:
            return
        self._prepare()
        self.dirty = False
        self.apply_btn.configure(state="disabled", text="应用新参数并重新开始")

    # ---------------- 发送循环 ----------------
    def _prepare(self) -> None:
        path = self.var_path.get().strip()
        if not os.path.isfile(path):
            messagebox.showerror("错误", "请先选择有效文件")
            return
        k, r, chunk = self.var_k.get(), self.var_r.get(), self.var_chunk.get()
        if k <= 0 or chunk <= 0 or r < 0 or k + r > 255:
            messagebox.showerror("错误", "参数无效：k/r 需为正，且 k+r ≤ 255，载荷 > 0")
            return
        ec = EC_MAP[self.var_ec.get()]
        limits = {1: 2930, 2: 2300, 3: 1650, 4: 1250}
        if chunk + 22 > limits[ec]:
            messagebox.showerror("载荷过大", f"纠错级别 {self.var_ec.get()} 下载荷最多约 {limits[ec]-22} 字节；请降低载荷或改用 L 级")
            return

        data = open(path, "rb").read()
        # 保持会话 ID：接收端见到相同会话但元信息变化会自动清空重收
        meta_pkt, packets, meta = build_packets(
            data, path, chunk, k, r, session=self.session
        )
        self.session = meta_pkt.session
        self.meta = meta
        done_pkt = build_done_packet(meta_pkt.session, meta, meta.total + 1)
        self.stream = [
            pack_packet(p.session, p.kind, p.seq, p.block, p.idx, p.payload)
            for p in ([meta_pkt] + packets + [done_pkt])
        ]
        self.total = len(self.stream)
        self.cursor = 0
        self.done_cycles = 0
        self.sent_frames = 0
        self.sent_packets = 0
        self.started = time.time()
        self._refresh_info()

    def start(self) -> None:
        if self.running:
            return
        self._prepare()
        if not self.stream:
            return
        self.running = True
        self.start_btn.configure(state="disabled")
        self.stop_btn.configure(state="normal")
        self.resend_btn.configure(state="normal")
        self.root.attributes("-fullscreen", bool(self.var_fullscreen.get()))
        self.root.attributes("-topmost", bool(self.var_topmost.get()))
        self.root.lift()
        self._tick()

    def stop(self) -> None:
        if not self.running:
            self.root.destroy()
            return
        self.running = False
        self.start_btn.configure(state="normal")
        self.stop_btn.configure(state="disabled")
        self.resend_btn.configure(state="normal")
        self.root.attributes("-fullscreen", False)
        self.root.attributes("-topmost", False)
        self.qr_label.configure(image="", text="\n\n已停止 — 点「开始发送」或「重新发送」继续\n")
        self.status.configure(text="已停止")

    def resend(self) -> None:
        """停止后从头重播当前文件（换新的会话 ID，接收端能识别为新一轮）。"""
        self.running = False
        self.session = None  # 新会话，避免接收端误认为旧数据续传
        self.start()
        self.status.configure(text="已重新发送（新会话）")

    def _tick(self) -> None:
        if not self.running:
            return
        fps = max(float(self.var_fps.get()), 0.1)
        cycles = int(self.var_cycles.get())
        if self.cursor >= self.total:
            self.done_cycles += 1
            self.cursor = 0
            if cycles and self.done_cycles >= cycles:
                self.status.configure(text=f"完成：共播放 {self.sent_packets} 包 / {self.sent_frames} 帧。可关闭窗口。")
                self.running = False
                self.start_btn.configure(state="normal")
                self.stop_btn.configure(state="disabled")
                self.resend_btn.configure(state="normal")
                self.root.attributes("-fullscreen", False)
                self.root.attributes("-topmost", False)
                return

        slots = max(1, min(int(self.var_slots.get()), 8))
        batch: list[bytes] = []
        for _ in range(slots):
            if self.cursor >= self.total:
                break
            batch.append(self.stream[self.cursor])
            self.cursor += 1

        # 本批是否包含"完毕信号"帧（最后一帧）
        has_done = self.cursor >= self.total and self.total > 1

        try:
            ec = EC_MAP[self.var_ec.get()]
            scale = int(self.var_scale.get())
            imgs = [Image.fromarray(encode_qr(raw, ec_level=ec, scale=scale), mode="L") for raw in batch]
            cols = min(slots, 4)
            rows = (len(imgs) + cols - 1) // cols
            w, h = imgs[0].size
            canvas = Image.new("L", (w * cols, h * rows), 255)
            for i, im in enumerate(imgs):
                canvas.paste(im, ((i % cols) * w, (i // cols) * h))
            size = int(self.var_size.get())
            ratio = min(size / canvas.width, size / canvas.height)
            canvas = canvas.resize((max(1, int(canvas.width * ratio)), max(1, int(canvas.height * ratio))), Image.Resampling.LANCZOS)
            if self.var_invert.get():
                canvas = Image.eval(canvas, lambda v: 255 - v)
            self.photo = ImageTk.PhotoImage(canvas)
            self.qr_label.configure(image=self.photo, text="")
            self.qr_label.configure(bg="black" if self.var_invert.get() else "white")
        except Exception as exc:
            self.status.configure(text=f"二维码生成失败：{exc}")
            self.running = False
            return

        self.sent_frames += 1
        self.sent_packets += len(batch)
        self._fps_counter += 1
        now = time.time()

        if now - self._last_fps_check >= 1.0:
            self._real_fps = self._fps_counter / (now - self._last_fps_check)
            self._fps_counter = 0
            self._last_fps_check = now

        elapsed = max(now - self.started, 1e-6)
        pct = self.cursor / self.total * 100
        extra = "  [参数已改，待应用]" if self.dirty else ""
        done_tag = "  ✅ 完毕信号已发出" if has_done else ""
        self.status.configure(
            text=(
                f"{self.meta.name} | {self.meta.size:,} B | 包 {self.cursor}/{self.total} ({pct:.1f}%) | "
                f"轮 {self.done_cycles + 1}{'/' + str(cycles) if cycles else '/∞'} | "
                f"实际 {self._real_fps:.1f} fps × {slots} 码 | 已播 {self.sent_packets} 包 | 用时 {elapsed:.0f}s{done_tag}{extra}"
            )
        )
        delay = max(1, int(1000 / fps))
        self.root.after(delay, self._tick)


def main(argv: list[str] | None = None) -> int:
    if sys.platform == "win32":
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
            sys.stderr.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    p = argparse.ArgumentParser(description="AirGap 发送端 GUI")
    p.add_argument("--auto", metavar="FILE", help="启动后自动加载并播放该文件（用于测试/脚本化）")
    p.add_argument("--fullscreen", action="store_true", help="自动模式下使用全屏")
    p.add_argument("--fps", type=float, default=None, help="自动模式下覆盖帧率")
    p.add_argument("--slots", type=int, default=None, help="自动模式下每帧二维码数 1~8")
    p.add_argument("--chunk", type=int, default=None, help="自动模式下每包载荷字节数")
    p.add_argument("--ec", default=None, help="自动模式下纠错级别 L/M/Q/H")
    args = p.parse_args(argv)

    root = tk.Tk()
    app = SenderGUI(root)
    if args.auto:
        app.var_path.set(args.auto)
        if args.fps is not None:
            app.var_fps.set(args.fps)
        if args.slots is not None:
            app.var_slots.set(args.slots)
        if args.chunk is not None:
            app.var_chunk.set(args.chunk)
        if args.ec is not None:
            app.var_ec.set(args.ec.upper())
        if args.fullscreen:
            app.var_fullscreen.set(True)
        app._refresh_info()
        root.after(200, app.start)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
