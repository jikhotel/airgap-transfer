"""A 端接收器：从屏幕/摄像头/视频流里解码二维码并还原文件。

采集源支持三种：
  screen          本机屏幕（默认，配合 A 对 B 的屏幕监控使用）
  camera:0        摄像头编号
  /path/video.mp4 或 rtsp://...  由 OpenCV VideoCapture 打开的流
"""

from __future__ import annotations

import argparse
import os
import sys
import time

import cv2
import numpy as np

from .protocol import Collector
from .qr import decode_qrs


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
        self.region = {
            "left": region[0],
            "top": region[1],
            "width": region[2],
            "height": region[3],
        }
        self.frame_count = 0

    def read(self) -> np.ndarray | None:
        shot = self.sct.grab(self.region)
        self.frame_count += 1
        return cv2.cvtColor(np.asarray(shot), cv2.COLOR_BGRA2BGR)

    def close(self) -> None:
        self.sct.close()


class VideoSource:
    def __init__(self, spec: str) -> None:
        index = int(spec.split(":", 1)[1]) if spec.startswith("camera:") else spec
        self.cap = cv2.VideoCapture(index)
        if not self.cap.isOpened():
            raise ValueError(f"无法打开采集源：{spec}")
        self.frame_count = 0

    def read(self) -> np.ndarray | None:
        ok, frame = self.cap.read()
        if not ok:
            return None
        self.frame_count += 1
        return frame

    def close(self) -> None:
        self.cap.release()


def _parse_region(text: str | None) -> tuple[int, int, int, int] | None:
    if not text:
        return None
    parts = [int(v) for v in text.replace("x", ",").split(",")]
    if len(parts) != 4:
        raise ValueError("--region 格式应为 x,y,w,h")
    return parts[0], parts[1], parts[2], parts[3]


def _output_path(out: str | None, name: str, force: bool) -> str:
    path = out or os.path.join(os.getcwd(), name)
    if force or not os.path.exists(path):
        return path
    stem, ext = os.path.splitext(path)
    i = 1
    while os.path.exists(f"{stem}.received-{i}{ext}"):
        i += 1
    return f"{stem}.received-{i}{ext}"


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="A 端：从屏幕/摄像头解码二维码还原文件")
    p.add_argument("--source", default="screen", help="screen | camera:N | 视频文件路径/URL")
    p.add_argument("--region", help="采集区域 x,y,w,h（仅 screen 模式；默认整屏）")
    p.add_argument("--monitor", type=int, default=0, help="显示器编号，0=所有显示器拼图，1=主屏，默认 0")
    p.add_argument("--out", help="输出文件路径（默认当前目录下的原文件名）")
    p.add_argument("--force", action="store_true", help="允许覆盖已存在文件")
    p.add_argument("--interval", type=int, default=0, help="两次采集间隔毫秒，默认 0=尽快")
    p.add_argument("--timeout", type=float, default=0, help="最长等待秒数，0=不限")
    p.add_argument("--rotate", action="store_true", help="尝试旋转 90/270 度解码")
    p.add_argument("--invert-scan", action="store_true", help="尝试反色解码")
    p.add_argument("--quiet", action="store_true", help="只输出最终结果")
    args = p.parse_args(argv)

    try:
        region = _parse_region(args.region)
        source = ScreenSource(region, args.monitor) if args.source == "screen" else VideoSource(args.source)
    except Exception as exc:
        print(f"采集源初始化失败：{exc}", file=sys.stderr)
        return 2

    collector = Collector()
    started = time.time()
    last_report = started
    frames = 0
    decoded_qrs = 0

    if not args.quiet:
        print(f"监听中：{args.source}，区域={region or '整屏'}，Ctrl+C 退出", flush=True)

    try:
        while True:
            if args.timeout and time.time() - started > args.timeout:
                if not args.quiet:
                    print("超时退出", file=sys.stderr)
                return 1
            frame = source.read()
            if frame is None:
                time.sleep(0.02)
                continue
            frames += 1
            for raw in decode_qrs(frame, try_rotate=args.rotate, try_invert=args.invert_scan):
                decoded_qrs += 1
                collector.feed(raw)

            result = collector.try_reconstruct()
            if result is not None:
                path = _output_path(args.out, collector.meta.name, args.force)
                with open(path, "wb") as fh:
                    fh.write(result)
                elapsed = time.time() - started
                print(
                    f"成功：{path} | {len(result)} 字节 | "
                    f"sha256={collector.meta.sha256} | "
                    f"采集 {frames} 帧 / 解出 {decoded_qrs} 码 / 使用 {collector.accepted} 包 / "
                    f"未用包 {collector.meta.total - collector.accepted} / 耗时 {elapsed:.1f}s",
                    flush=True,
                )
                return 0

            now = time.time()
            if not args.quiet and now - last_report >= 2.0:
                got, total = collector.progress
                rate = decoded_qrs / max(now - started, 1e-6)
                print(
                    f"  采集 {frames} 帧, 解码 {decoded_qrs} 码 ({rate:.1f} 码/s), "
                    f"收包 {collector.accepted}, 恢复块 {got}/{total}",
                    flush=True,
                )
                last_report = now

            if args.interval:
                time.sleep(args.interval / 1000.0)
    except KeyboardInterrupt:
        if not args.quiet:
            print("\n已中断", file=sys.stderr)
        return 130
    finally:
        source.close()


if __name__ == "__main__":
    raise SystemExit(main())
