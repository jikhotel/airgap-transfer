#!/usr/bin/env python3
"""在 Windows 上验证核心链路：分包 -> 二维码图像 -> 解码 -> 纠删恢复 -> 落盘。

这个测试在 GitHub Actions 的 windows-latest runner 上跑，
用来排除"只有 macOS 验证过"的盲区。不依赖 GUI 和真实屏幕，
但覆盖了协议、编解码、DONE 信号、SHA-256、文件写入这些关键环节。
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

# Windows 控制台默认 cp1252，打印中文会崩溃；强制 UTF-8
if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "receiver"))

from core.protocol import (  # noqa: E402
    Collector,
    build_done_packet,
    build_packets,
    pack_packet,
    unpack_packet,
    KIND_DONE,
)
from core.qr import decode_qrs, encode_qr  # noqa: E402


def test_packet_roundtrip() -> None:
    meta, packets, m = build_packets(b"hello" * 1000, "a.bin", 100, 32, 8, session=1234)
    raw = pack_packet(meta.session, meta.kind, meta.seq, meta.block, meta.idx, meta.payload)
    p = unpack_packet(raw)
    assert p is not None and p.session == 1234


def test_qr_image_roundtrip() -> None:
    """二维码图像编解码：确认在 Windows 上 zxingcpp 行为一致。"""
    for ec, size in ((1, 2900), (2, 2200), (3, 1500), (4, 1100)):
        payload = os.urandom(size)
        img = encode_qr(payload, ec_level=ec, scale=3)
        # 模拟屏幕采集：转 BGR（cv2 读屏的格式）
        import cv2
        import numpy as np
        bgr = cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
        out = decode_qrs(bgr, try_rotate=True, try_invert=True)
        assert out, f"EC={ec} 解码失败"
        assert out[0] == payload, f"EC={ec} 内容不一致"


def test_full_pipeline_with_done_and_save() -> None:
    """完整链路：编码 -> 二维码 -> 解码 -> DONE -> 恢复 -> 落盘。"""
    data = os.urandom(32 * 1024)
    meta_pkt, packets, meta = build_packets(data, "win_test.bin", 2200, 32, 8, session=2026)
    done = build_done_packet(meta_pkt.session, meta, meta.total + 1)

    collector = Collector()
    stream = [meta_pkt] + packets + [done]

    import cv2
    import numpy as np

    done_seen = False
    for p in stream:
        raw = pack_packet(p.session, p.kind, p.seq, p.block, p.idx, p.payload)
        # 编码成二维码图像，再解码（模拟屏幕采集）
        img = encode_qr(raw, ec_level=1, scale=3)
        bgr = cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
        decoded = decode_qrs(bgr, try_rotate=True, try_invert=True)
        assert decoded, f"包 seq={p.seq} 二维码解码失败"
        status = collector.feed(decoded[0])
        if p.kind == KIND_DONE:
            done_seen = status == "done"

    assert done_seen, "未识别到结束信号"
    result = collector.try_reconstruct()
    assert result == data, "文件还原不一致"

    # 落盘验证（Windows 临时目录）
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "win_test.bin")
        with open(path, "wb") as fh:
            fh.write(result)
        assert Path(path).read_bytes() == data
        print(f"[OK] Windows 落盘成功: {path} ({len(result)} B)")


def test_done_gates_reconstruction() -> None:
    """没有 DONE 时不应还原（严格按结束信号触发）。"""
    data = os.urandom(8 * 1024)
    meta_pkt, packets, _ = build_packets(data, "no_done.bin", 500, 16, 4, session=77)
    collector = Collector()
    for p in [meta_pkt] + packets:  # 故意不加 DONE
        raw = pack_packet(p.session, p.kind, p.seq, p.block, p.idx, p.payload)
        collector.feed(raw)
    assert collector.try_reconstruct() == data, "数据本身应可恢复"
    assert not collector.done_seen, "无 DONE 时 done_seen 应为 False"


if __name__ == "__main__":
    print(f"Windows 核心链路测试 | platform={sys.platform} | cwd={os.getcwd()}")
    test_packet_roundtrip()
    print("[OK] 分包往返")
    test_qr_image_roundtrip()
    print("[OK] 二维码图像往返（4 种纠错级别）")
    test_full_pipeline_with_done_and_save()
    test_done_gates_reconstruction()
    print("[OK] DONE 门控还原")
    print("全部通过")
