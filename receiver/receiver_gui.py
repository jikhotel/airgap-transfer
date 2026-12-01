#!/usr/bin/env python3
"""A 端接收器 GUI —— 可独立拷贝到隔离网络机器运行。

从屏幕/摄像头/视频流采集二维码并还原文件。采集解码放在后台线程，
界面线程只做刷新，避免拖动参数时卡死。

实时生效：采集间隔、超时、旋转解码、反色解码、预览、输出路径
重启生效：采集源、采集区域、显示器编号（改完点「应用并重启采集」）
"""

from __future__ import annotations

import argparse
import datetime
import os
import queue
import sys
import threading
import time
import tkinter as tk
import traceback
from tkinter import ttk, filedialog, messagebox

import cv2
import numpy as np
from PIL import Image, ImageTk

from core.protocol import Collector
from core.qr import decode_qrs


class DiagLog:
    """诊断日志：记录解码链路每一步，写到默认目录，便于现场排查。"""

    def __init__(self, directory: str) -> None:
        self.path = os.path.join(directory, "诊断日志.txt")
        self._lock = threading.RLock()
        self.lines: list[str] = []
        try:
            os.makedirs(directory, exist_ok=True)
        except OSError:
            pass
        self.log(f"AirGap 接收端诊断日志 开始于 {datetime.datetime.now():%Y-%m-%d %H:%M:%S}")
        self.log(f"平台={sys.platform} frozen={getattr(sys, 'frozen', False)} python={sys.version.split()[0]}")
        self.flush()  # 启动时立刻建文件，避免现场看不到日志

    def log(self, msg: str) -> None:
        ts = datetime.datetime.now().strftime("%H:%M:%S.%f")[:-3]
        line = f"[{ts}] {msg}"
        with self._lock:
            self.lines.append(line)
            # 每条立即落盘，保证现场排查不丢失（文件不大，性能可忽略）
            self.flush()

    def flush(self) -> None:
        with self._lock:
            try:
                os.makedirs(os.path.dirname(self.path), exist_ok=True)
                with open(self.path, "w", encoding="utf-8") as fh:
                    fh.write("\n".join(self.lines) + "\n")
            except OSError:
                pass

    def open(self) -> None:
        self.flush()
        ReceiverGUI._open_folder(self.path)


def enable_dpi_awareness() -> None:
    """Windows 上声明 DPI 感知，让 tkinter 坐标与 mss 截屏的物理像素一致。

    不调用的话，Windows 150% 缩放下 tkinter 用逻辑坐标、mss 用物理像素，
    框选区域会和实际抓取区域错位。必须在创建 Tk() 之前调用。
    """
    if sys.platform != "win32":
        return
    try:
        import ctypes
        # Win10 1703+ 的 Per-Monitor v2，最准确
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            import ctypes
            ctypes.windll.user32.SetProcessDPIAware()  # 老版本兜底
        except Exception:
            pass


def _writable(path: str) -> bool:
    """检测目录是否可写。"""
    try:
        os.makedirs(path, exist_ok=True)
        probe = os.path.join(path, ".airgap_write_test")
        with open(probe, "wb") as fh:
            fh.write(b"ok")
        os.remove(probe)
        return True
    except OSError:
        return False


def default_output_dir() -> str:
    """默认保存目录：优先 exe 同目录，只读时回退到用户目录。

    Windows 下若把 exe 放在 C:\\Program Files 等只读位置，exe 同目录不可写，
    此时回退到 用户目录/AirGap接收文件，避免落盘静默失败。
    """
    exe_dir = os.path.dirname(sys.executable) if getattr(sys, "frozen", False) else os.path.dirname(os.path.abspath(__file__))
    preferred = os.path.join(exe_dir, "AirGap接收文件")
    if _writable(preferred):
        return preferred
    home = os.path.expanduser("~")
    fallback = os.path.join(home, "AirGap接收文件")
    if _writable(fallback):
        return fallback
    return home  # 最后兜底：用户主目录


class RegionSelector:
    """半透明全屏蒙层，鼠标拖拽框选采集区域。"""

    def __init__(self, parent: tk.Tk) -> None:
        self.result: tuple[int, int, int, int] | None = None
        self.top = tk.Toplevel(parent)
        self.top.attributes("-fullscreen", True)
        self.top.attributes("-alpha", 0.35)
        self.top.configure(bg="black")
        self.canvas = tk.Canvas(self.top, cursor="crosshair", highlightthickness=0, bg="black")
        self.canvas.pack(fill="both", expand=True)
        self.canvas.create_text(
            20, 20, anchor="nw", fill="white",
            text="拖拽框选二维码区域 · Esc 取消", font=("PingFang SC", 16),
        )
        self.start: tuple[int, int] | None = None
        self.rect = None
        self.canvas.bind("<ButtonPress-1>", self._down)
        self.canvas.bind("<B1-Motion>", self._move)
        self.canvas.bind("<ButtonRelease-1>", self._up)
        self.top.bind("<Escape>", lambda _e: self._cancel())
        self.top.transient(parent)
        self.top.grab_set()
        parent.wait_window(self.top)

    def _down(self, e: tk.Event) -> None:
        # 用屏幕绝对坐标 x_root/y_root，避免窗口偏移；启用 DPI 感知后与 mss 像素一致
        self.start = (e.x_root, e.y_root)
        self.rect = self.canvas.create_rectangle(e.x, e.y, e.x, e.y, outline="red", width=3)

    def _move(self, e: tk.Event) -> None:
        if self.start and self.rect:
            self.canvas.coords(self.rect, self.start[0] - self.top.winfo_rootx(),
                               self.start[1] - self.top.winfo_rooty(), e.x, e.y)

    def _up(self, e: tk.Event) -> None:
        if self.start:
            x1, y1 = self.start
            x2, y2 = e.x_root, e.y_root
            x, y = min(x1, x2), min(y1, y2)
            w, h = abs(x2 - x1), abs(y2 - y1)
            if w > 20 and h > 20:
                self.result = (int(x), int(y), int(w), int(h))
        self.top.destroy()

    def _cancel(self) -> None:
        self.result = None
        self.top.destroy()


class ScreenSource:
    def __init__(self, region: tuple[int, int, int, int] | None, monitor: int) -> None:
        import mss

        self.sct = mss.mss()
        monitors = self.sct.monitors
        if monitor >= len(monitors):
            raise ValueError(f"显示器编号 {monitor} 不存在，共 {len(monitors) - 1} 个")
        base = monitors[monitor] if monitor else monitors[0]
        if region is None:
            region = (base["left"], base["top"], base["width"], base["height"])
        self.region = {"left": region[0], "top": region[1], "width": region[2], "height": region[3]}
        self.label = f"屏幕区域 {region}"

    def read(self) -> np.ndarray | None:
        return cv2.cvtColor(np.asarray(self.sct.grab(self.region)), cv2.COLOR_BGRA2BGR)

    def close(self) -> None:
        self.sct.close()


class VideoSource:
    def __init__(self, spec: str) -> None:
        index = int(spec.split(":", 1)[1]) if spec.startswith("camera:") else spec
        self.cap = cv2.VideoCapture(index)
        if not self.cap.isOpened():
            raise ValueError(f"无法打开采集源：{spec}")
        self.label = spec

    def read(self) -> np.ndarray | None:
        ok, frame = self.cap.read()
        return frame if ok else None

    def close(self) -> None:
        self.cap.release()


class ReceiverGUI:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("AirGap 接收端 (A) — 屏幕二维码文件还原")
        self.root.geometry("1180x820")
        self.root.minsize(900, 650)

        self.var_source = tk.StringVar(value="screen")
        self.var_region = tk.StringVar(value="")
        self.var_monitor = tk.IntVar(value=1)
        self.var_out = tk.StringVar(value="")
        self.var_outdir = tk.StringVar(value=default_output_dir())
        self.var_interval = tk.IntVar(value=0)
        self.var_timeout = tk.DoubleVar(value=0)
        self.var_rotate = tk.BooleanVar(value=False)
        self.var_invert = tk.BooleanVar(value=False)
        self.var_preview = tk.BooleanVar(value=True)
        self.var_open_after = tk.BooleanVar(value=True)

        self.running = False
        self.restart_needed = False
        self.sender_done = False
        self.stop_event = threading.Event()
        self.worker: threading.Thread | None = None
        self.events: queue.Queue = queue.Queue()
        self.photo = None
        self.last_preview = 0.0
        self.cfg: dict = {}
        self._sync_cfg()
        self.diag = DiagLog(default_output_dir())

        self._build_ui()
        self.root.protocol("WM_DELETE_WINDOW", self.stop_all)
        self.root.after(120, self._poll_events)

    def _sync_cfg(self) -> None:
        """主线程把界面参数快照到普通 dict，后台线程只读快照，避免跨线程访问 Tk 变量。"""
        self.cfg = {
            "source": self.var_source.get().strip(),
            "region": self.var_region.get().strip(),
            "monitor": int(self.var_monitor.get()),
            "out": self.var_out.get().strip(),
            "outdir": self.var_outdir.get().strip(),
            "interval": int(self.var_interval.get()),
            "timeout": float(self.var_timeout.get()),
            "rotate": bool(self.var_rotate.get()),
            "invert": bool(self.var_invert.get()),
            "preview": bool(self.var_preview.get()),
            "open_after": bool(self.var_open_after.get()),
        }

    # ---------------- UI ----------------
    def _build_ui(self) -> None:
        style = ttk.Style()
        style.configure("Title.TLabel", font=("PingFang SC", 14, "bold"))
        style.configure("Hint.TLabel", font=("PingFang SC", 10), foreground="#666")
        style.configure("Run.TButton", font=("PingFang SC", 12, "bold"))

        top = ttk.Frame(self.root, padding=10)
        top.pack(side="top", fill="x")
        ttk.Label(top, text="① 采集源", style="Title.TLabel").grid(row=0, column=0, sticky="w", columnspan=4)
        ttk.Label(top, text="来源", width=8).grid(row=1, column=0, sticky="w")
        src = ttk.Combobox(
            top, textvariable=self.var_source, width=30,
            values=["screen", "camera:0", "camera:1", "camera:2", "rtsp://监控地址"],
        )
        src.grid(row=1, column=1, sticky="we", padx=(0, 8))
        self.var_source.trace_add("write", lambda *_a: self._mark_restart())
        ttk.Button(top, text="框选屏幕区域…", command=self._pick_region).grid(row=1, column=2)
        ttk.Label(top, text="x,y,w,h", width=9).grid(row=1, column=3, sticky="e")
        ttk.Entry(top, textvariable=self.var_region, width=22).grid(row=1, column=4, sticky="w", padx=(4, 0))

        ttk.Label(top, text="默认保存目录", width=12).grid(row=2, column=0, sticky="w", pady=(6, 0))
        ttk.Entry(top, textvariable=self.var_outdir, width=52).grid(row=2, column=1, columnspan=2, sticky="we", pady=(6, 0))
        ttk.Button(top, text="选择…", command=self._browse_outdir).grid(row=2, column=3, sticky="w", pady=(6, 0))
        ttk.Button(top, text="打开", command=self._open_outdir).grid(row=2, column=4, sticky="w", pady=(6, 0), padx=(4, 0))
        ttk.Label(top, text="指定文件名（可选）", width=12).grid(row=3, column=0, sticky="w", pady=(4, 0))
        ttk.Entry(top, textvariable=self.var_out, width=52).grid(row=3, column=1, columnspan=2, sticky="we", pady=(4, 0))
        ttk.Label(top, text="留空则用原文件名", style="Hint.TLabel").grid(row=3, column=3, sticky="w", pady=(4, 0))
        top.columnconfigure(1, weight=1)

        main = ttk.Frame(self.root, padding=10)
        main.pack(side="top", fill="both", expand=True)

        left = ttk.LabelFrame(main, text="② 采集参数", padding=12)
        left.pack(side="left", fill="y", padx=(0, 10))
        ttk.Label(left, text="实时生效：间隔 / 超时 / 旋转 / 反色 / 预览\n重启生效：采集源 / 区域 / 显示器", style="Hint.TLabel", wraplength=280).pack(anchor="w", pady=(0, 10))

        f = ttk.Frame(left)
        f.pack(fill="x", pady=3)
        ttk.Label(f, text="采集间隔 (ms)", width=19).pack(side="left")
        ttk.Spinbox(f, from_=0, to=500, increment=10, textvariable=self.var_interval, width=9).pack(side="left")

        f = ttk.Frame(left)
        f.pack(fill="x", pady=3)
        ttk.Label(f, text="超时 (0=不限)", width=19).pack(side="left")
        ttk.Spinbox(f, from_=0, to=3600, increment=10, textvariable=self.var_timeout, width=9).pack(side="left")

        f = ttk.Frame(left)
        f.pack(fill="x", pady=3)
        ttk.Label(f, text="显示器编号", width=19).pack(side="left")
        ttk.Spinbox(f, from_=0, to=4, increment=1, textvariable=self.var_monitor, width=9).pack(side="left")
        self.var_monitor.trace_add("write", lambda *_a: self._mark_restart())

        ttk.Checkbutton(left, text="旋转解码（90/270°）", variable=self.var_rotate).pack(anchor="w", pady=(10, 2))
        ttk.Checkbutton(left, text="反色解码（白码黑底）", variable=self.var_invert).pack(anchor="w", pady=2)
        ttk.Checkbutton(left, text="显示采集预览", variable=self.var_preview).pack(anchor="w", pady=2)
        ttk.Checkbutton(left, text="完成后自动打开保存文件夹", variable=self.var_open_after).pack(anchor="w", pady=2)

        self.apply_btn = ttk.Button(left, text="应用并重启采集", command=self._restart_worker, state="disabled")
        self.apply_btn.pack(fill="x", pady=(14, 0))
        ttk.Label(left, text="提速建议：先框选仅含二维码的区域，\n再提高发送端帧率；丢帧多则发送端加大 r。", style="Hint.TLabel", wraplength=280, justify="left").pack(anchor="w", pady=(12, 0))

        right = ttk.Frame(main)
        right.pack(side="left", fill="both", expand=True)
        self.preview = tk.Label(right, bg="#222", text="\n\n采集预览（缩略图）\n", fg="#aaa", font=("PingFang SC", 12))
        self.preview.pack(side="top", fill="both", expand=True)

        self.state_label = ttk.Label(
            right, text="● 待机 — 点击「开始接收」后，请到 B 网络机器点击「开始发送」",
            font=("PingFang SC", 13, "bold"), foreground="#1a73e8", anchor="w",
        )
        self.state_label.pack(side="top", fill="x", pady=(8, 0))
        self.save_hint = ttk.Label(
            right, text=f"保存位置：{self.var_outdir.get()}",
            font=("PingFang SC", 10), foreground="#444", anchor="w", wraplength=760,
        )
        self.save_hint.pack(side="top", fill="x", pady=(2, 0))
        self.progress = ttk.Progressbar(right, mode="determinate", maximum=100)
        self.progress.pack(side="top", fill="x", pady=(8, 4))
        self.detail = ttk.Label(right, text="状态：待机", font=("Menlo", 11), anchor="w", justify="left", wraplength=760)
        self.detail.pack(side="top", fill="x")

        bottom = ttk.Frame(self.root, padding=(10, 6, 10, 12))
        bottom.pack(side="bottom", fill="x")
        self.start_btn = ttk.Button(bottom, text="▶ 开始接收", style="Run.TButton", command=self.start)
        self.start_btn.pack(side="left")
        self.stop_btn = ttk.Button(bottom, text="■ 停止", command=self.stop_worker, state="disabled")
        self.stop_btn.pack(side="left", padx=8)
        self.reset_btn = ttk.Button(bottom, text="↻ 停止并重新接收", command=self.reset_receive, state="disabled")
        self.reset_btn.pack(side="left", padx=8)
        ttk.Button(bottom, text="查看诊断日志", command=self.diag.open).pack(side="left", padx=8)
        ttk.Label(bottom, text="流程：先点这里「开始接收」→ 再到 B 机器点「开始发送」。参数由元信息自动读取。", style="Hint.TLabel").pack(side="left", padx=12)

    # ---------------- 参数处理 ----------------
    def _mark_restart(self) -> None:
        if self.running:
            self.restart_needed = True
            self.apply_btn.configure(state="normal", text="⚠ 应用并重启采集")

    def _pick_region(self) -> None:
        sel = RegionSelector(self.root)
        if sel.result:
            x, y, w, h = sel.result
            self.var_region.set(f"{x},{y},{w},{h}")

    def _browse_outdir(self) -> None:
        path = filedialog.askdirectory(title="选择默认保存目录", initialdir=self.var_outdir.get())
        if path:
            self.var_outdir.set(path)
            self.save_hint.configure(text=f"保存位置：{path}")
            try:
                os.makedirs(path, exist_ok=True)
            except OSError:
                pass

    def _open_outdir(self) -> None:
        self._open_folder(self.var_outdir.get().strip() or default_output_dir())

    @staticmethod
    def _open_folder(path: str) -> None:
        try:
            os.makedirs(path, exist_ok=True)
        except OSError:
            pass
        try:
            if sys.platform == "win32":
                os.startfile(path)  # type: ignore[attr-defined]
            elif sys.platform == "darwin":
                os.system(f'open "{path}"')
            else:
                os.system(f'xdg-open "{path}"')
        except Exception:
            pass

    def _parse_region(self, text: str) -> tuple[int, int, int, int] | None:
        if not text:
            return None
        try:
            parts = [int(v) for v in text.replace("x", ",").split(",")]
            if len(parts) != 4:
                raise ValueError
            return parts[0], parts[1], parts[2], parts[3]
        except ValueError:
            messagebox.showerror("错误", "区域格式应为 x,y,w,h，例如 100,80,900,900")
            return None

    # ---------------- 采集线程 ----------------
    def _open_source(self) -> ScreenSource | VideoSource:
        cfg = self.cfg
        if cfg["source"] == "screen":
            return ScreenSource(self._parse_region(cfg["region"]), cfg["monitor"])
        return VideoSource(cfg["source"])

    def start(self) -> None:
        if self.running:
            return
        self._sync_cfg()
        self.running = True
        self.stop_event.clear()
        self.start_btn.configure(state="disabled")
        self.stop_btn.configure(state="normal")
        self.reset_btn.configure(state="normal")
        self.progress.configure(value=0)
        self.sender_done = False
        self.state_label.configure(
            text="● 等待发送端 — 请现在到 B 网络机器点击「开始发送」，二维码出现后会自动开始接收",
            foreground="#e37400",
        )
        self.detail.configure(text="状态：等待发送端开始播放二维码…")
        self._spawn_worker()

    def _spawn_worker(self) -> None:
        self.worker = threading.Thread(target=self._worker, daemon=True)
        self.worker.start()
        self.restart_needed = False
        self.apply_btn.configure(state="disabled", text="应用并重启采集")

    def _restart_worker(self) -> None:
        self.stop_worker()
        self.root.after(150, self.start)

    def reset_receive(self) -> None:
        """停止当前接收并清空状态，立刻重新进入等待发送端状态。"""
        self.stop_worker()
        self.root.after(150, self.start)

    def stop_worker(self) -> None:
        if not self.running:
            return
        self.stop_event.set()
        self.running = False
        self.start_btn.configure(state="normal")
        self.stop_btn.configure(state="disabled")
        self.reset_btn.configure(state="disabled")
        self.state_label.configure(text="● 已停止 — 可点「开始接收」重新接收", foreground="#666")
        self.detail.configure(text="状态：已停止")

    def stop_all(self) -> None:
        self.stop_event.set()
        self.running = False
        self.root.destroy()

    def _worker(self) -> None:
        """接收状态机：等待首个二维码 -> 收包计数 -> 收到结束信号才停并还原。"""
        cfg0 = self.cfg
        self.diag.log(
            f"=== 开始接收 === 源={cfg0['source']} 区域={cfg0['region'] or '全屏'} "
            f"显示器={cfg0['monitor']} 旋转={cfg0['rotate']} 反色={cfg0['invert']} "
            f"间隔={cfg0['interval']}ms 保存目录={cfg0['outdir']}"
        )
        try:
            source = self._open_source()
            self.diag.log(f"采集源已打开: {getattr(source, 'label', source)}")
            if hasattr(source, "region"):
                self.diag.log(f"实际采集区域(mss): {source.region}")
        except Exception as exc:
            self.diag.log(f"采集源启动失败: {exc}\n{traceback.format_exc()}")
            self.diag.flush()
            self.events.put(("error", f"采集源启动失败：{exc}"))
            self.running = False
            return

        collector = Collector()
        frames = decoded = 0
        started: float | None = None      # 收到第一个二维码才开始计时
        first_seen = False
        done_reported = False
        last_report = time.time()
        last_preview = 0.0
        last_done_hint = 0.0

        try:
            while not self.stop_event.is_set():
                cfg = self.cfg
                now = time.time()

                # 超时从"收到第一个二维码"起算；等待阶段不计时
                if started is not None and cfg["timeout"] and now - started > cfg["timeout"]:
                    self.events.put(("timeout", "接收超时，未收到完整文件"))
                    break

                frame = source.read()
                if frame is None:
                    frames += 1
                    if frames % 100 == 0:
                        self.diag.log(f"采集 {frames} 帧均为空帧（source.read 返回 None）")
                    time.sleep(0.02)
                    continue
                frames += 1

                batch = list(decode_qrs(
                    frame,
                    try_rotate=cfg["rotate"],
                    try_invert=cfg["invert"],
                ))
                if batch:
                    self.diag.log(f"第 {frames} 帧解出 {len(batch)} 个码")
                elif frames in (1, 10, 50, 100, 200) or frames % 200 == 0:
                    # 一直没有解出码是"不能解码"的直接证据
                    self.diag.log(
                        f"第 {frames} 帧未解出任何码 | 画面尺寸={frame.shape[1]}x{frame.shape[0]} "
                        f"亮度均值={float(frame.mean()):.1f} 旋转={cfg['rotate']} 反色={cfg['invert']}"
                    )

                for raw in batch:
                    decoded += 1
                    status = collector.feed(raw)
                    self.diag.log(
                        f"  码#{decoded} len={len(raw)} session={collector.session} status={status} "
                        f"accepted={collector.accepted} rejected={collector.rejected} "
                        f"blocks={len(collector.decoded)}/{collector.meta.nblocks if collector.meta else '?'} "
                        f"done_seen={collector.done_seen}"
                    )

                    # 第一个有效二维码（meta/数据/校验）到达 -> 开始计数与计时
                    if not first_seen and status in ("meta", "packet", "block-ready", "duplicate", "done"):
                        first_seen = True
                        started = time.time()
                        self.diag.log(f">>> 收到第一个二维码，开始计时")
                        self.events.put(("receiving",))

                    if status == "done" and not done_reported:
                        done_reported = True
                        self.diag.log(f">>> 收到结束信号 DONE: {collector.done_info}")
                        self.events.put(("sender-done",))

                # 收到结束信号后，尝试还原；成功则落盘并停止
                if done_reported:
                    result = collector.try_reconstruct()
                    self.diag.log(
                        f"DONE 后尝试还原: accepted={collector.accepted} "
                        f"blocks={len(collector.decoded)}/{collector.meta.nblocks if collector.meta else '?'} "
                        f"结果={'成功' if result is not None else '数据不齐'}"
                    )
                    if result is not None:
                        outdir = cfg.get("outdir") or default_output_dir()
                        if not _writable(outdir):
                            fallback = default_output_dir()
                            self.events.put(("notice", f"指定目录不可写，已回退到：{fallback}"))
                            outdir = fallback
                        if cfg["out"]:
                            path = cfg["out"]
                            parent = os.path.dirname(os.path.abspath(path)) or outdir
                            if not _writable(parent):
                                parent = outdir
                                path = os.path.join(parent, os.path.basename(cfg["out"]))
                        else:
                            path = os.path.join(outdir, collector.meta.name)

                        if os.path.exists(path):
                            stem, ext = os.path.splitext(path)
                            i = 1
                            while os.path.exists(f"{stem}.received-{i}{ext}"):
                                i += 1
                            path = f"{stem}.received-{i}{ext}"

                        try:
                            with open(path, "wb") as fh:
                                fh.write(result)
                            self.diag.log(f">>> 落盘成功: {path} ({len(result)} B)")
                            self.events.put(("done", path, len(result), collector.meta.sha256,
                                             frames, decoded, collector.accepted,
                                             (time.time() - started) if started else 0.0))
                        except OSError as exc:
                            self.diag.log(f">>> 落盘失败: {exc} 目标={path}")
                            self.events.put(("save-error", str(exc), path))
                        break

                    # 收到结束信号但数据不齐：提示并继续收下一轮（发送端循环播放）
                    if now - last_done_hint >= 2.0:
                        got, total = collector.progress
                        self.events.put(("notice", f"收到结束信号，正在补齐数据 {got}/{total} 块…"))
                        last_done_hint = now

                # 状态报告
                if now - last_report >= 0.25:
                    got, total = collector.progress
                    self.events.put(("progress", frames, decoded, collector.accepted,
                                     collector.rejected, got, total,
                                     (now - started) if started else 0.0,
                                     first_seen, done_reported))
                    last_report = now

                if cfg["preview"] and now - last_preview >= 0.5:
                    thumb = cv2.cvtColor(cv2.resize(frame, (384, 216)), cv2.COLOR_BGR2RGB)
                    self.events.put(("preview", thumb))
                    last_preview = now

                interval = cfg["interval"]
                if interval:
                    time.sleep(interval / 1000.0)
        finally:
            source.close()
            self.diag.log(f"=== 接收结束 === 采集 {frames} 帧 | 解码 {decoded} 码 | "
                          f"收包 {collector.accepted} | 坏包 {collector.rejected} | "
                          f"DONE={collector.done_seen} | 块 {len(collector.decoded)}/"
                          f"{collector.meta.nblocks if collector.meta else '?'}")
            self.diag.flush()
            self.events.put(("finished",))

    # ---------------- UI 刷新 ----------------
    def _poll_events(self) -> None:
        self._sync_cfg()  # 主线程持续同步实时参数给采集线程
        try:
            while True:
                ev = self.events.get_nowait()
                kind = ev[0]
                if kind == "receiving":
                    self.state_label.configure(text="● 接收中 — 已收到发送端数据", foreground="#0a8f3c")
                elif kind == "sender-done":
                    self.sender_done = True
                    self.state_label.configure(
                        text="● 已收到发送端完毕信号 — 正在校验并还原文件…",
                        foreground="#0a8f3c",
                    )
                elif kind == "progress":
                    # 兼容旧格式（8 字段）与新格式（10 字段：+ first_seen + done_reported）
                    if len(ev) >= 10:
                        _, frames, decoded, accepted, rejected, got, total, elapsed, first_seen, done_flag = ev
                    else:
                        _, frames, decoded, accepted, rejected, got, total, elapsed = ev
                        first_seen, done_flag = accepted > 0, self.sender_done
                    rate = decoded / max(elapsed, 1e-6)
                    self.progress.configure(value=(got / total * 100) if total else 0)
                    if not first_seen:
                        # 还没收到第一个二维码，不计时
                        self.state_label.configure(
                            text="● 等待发送端 — 收到第一个二维码后开始接收",
                            foreground="#e37400",
                        )
                    elif done_flag:
                        self.state_label.configure(
                            text=f"● 收到结束信号 — 正在补齐数据 {got}/{total} 块…",
                            foreground="#0a8f3c",
                        )
                    else:
                        self.state_label.configure(
                            text=f"● 接收中 — 收包 {accepted} | 恢复 {got}/{total} 块 | 用时 {elapsed:.0f}s",
                            foreground="#0a8f3c",
                        )
                    self.detail.configure(
                        text=(
                            f"采集 {frames} 帧 | 解码 {decoded} 码 ({rate:.1f} 码/s) | "
                            f"收包 {accepted} | 坏包 {rejected} | 恢复块 {got}/{total} | "
                            f"用时 {elapsed:.1f}s" + ("  [参数已改，待重启]" if self.restart_needed else "")
                        )
                    )
                elif kind == "preview":
                    im = Image.fromarray(ev[1]).resize((384, 216))
                    self.photo = ImageTk.PhotoImage(im)
                    self.preview.configure(image=self.photo, text="")
                elif kind == "done":
                    _, path, size, digest, frames, decoded, accepted, elapsed = ev
                    self.progress.configure(value=100)
                    self.state_label.configure(text="● 完成 — 文件已自动还原到默认目录", foreground="#0a8f3c")
                    self.detail.configure(text=f"成功：{path} | {size:,} B | SHA256 {digest}")
                    self.save_hint.configure(text=f"已保存：{path}")
                    self.stop_worker()
                    self.state_label.configure(text="● 完成 — 文件已自动还原到默认目录", foreground="#0a8f3c")
                    signal_text = "已收到发送端完毕信号\n" if self.sender_done else ""
                    messagebox.showinfo(
                        "传输完成",
                        f"{signal_text}文件已自动还原并保存到：\n{path}\n\n"
                        f"{size:,} 字节 | 耗时 {elapsed:.1f}s\n\nSHA256: {digest}\n\n"
                        f"点确定后将自动打开所在文件夹。",
                    )
                    if self.cfg.get("open_after", True):
                        self._open_folder(os.path.dirname(os.path.abspath(path)))
                elif kind == "notice":
                    self.detail.configure(text=ev[1])
                elif kind == "save-error":
                    self.state_label.configure(text="● 保存失败 — 文件已还原但未能写入磁盘", foreground="#c62828")
                    self.detail.configure(text=f"保存失败：{ev[1]}（目标 {ev[2]}）")
                    self.stop_worker()
                    messagebox.showerror(
                        "保存失败",
                        f"文件已成功接收并校验，但写入磁盘失败：\n{ev[1]}\n\n"
                        f"目标路径：{ev[2]}\n\n请在界面上换一个可写的保存目录后重新接收。",
                    )
                elif kind == "error":
                    self.detail.configure(text=f"错误：{ev[1]}")
                    self.stop_worker()
                    messagebox.showerror("错误", ev[1])
                elif kind == "timeout":
                    self.detail.configure(text=ev[1])
                    self.stop_worker()
                    messagebox.showwarning("超时", ev[1])
                elif kind == "finished":
                    if self.running:
                        self.stop_worker()
        except queue.Empty:
            pass
        self.root.after(120, self._poll_events)


def main(argv: list[str] | None = None) -> int:
    if sys.platform == "win32":
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
            sys.stderr.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    p = argparse.ArgumentParser(description="AirGap 接收端 GUI")
    p.add_argument("--auto", action="store_true", help="启动后自动开始接收（用于测试/脚本化）")
    p.add_argument("--source", help="自动模式下的采集源：screen / camera:N / 视频文件或流地址")
    p.add_argument("--region", help="自动模式下的采集区域 x,y,w,h")
    p.add_argument("--out", help="自动模式下的输出路径")
    p.add_argument("--timeout", type=float, default=0, help="自动模式下的超时秒数")
    args = p.parse_args(argv)

    enable_dpi_awareness()  # 必须在创建 Tk() 之前，统一 tkinter 与 mss 坐标
    root = tk.Tk()
    app = ReceiverGUI(root)
    if args.auto:
        if args.source:
            app.var_source.set(args.source)
        if args.region:
            app.var_region.set(args.region)
        if args.out:
            app.var_out.set(args.out)
        if args.timeout:
            app.var_timeout.set(args.timeout)
        # 自动模式放到左上角，避免遮挡屏幕中央的二维码（人工使用时窗口位置随意）
        # 必须先降低 minsize，否则 geometry 会被最小尺寸约束放大回去
        root.minsize(320, 200)
        root.geometry("460x260+0+0")
        root.after(200, app.start)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
