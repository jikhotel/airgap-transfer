"""自测：协议回环、丢帧纠错、真实二维码图像回环、带宽评估。"""

from __future__ import annotations

import argparse
import io
import os
import random
import time

import numpy as np
from PIL import Image

from . import fec
from .protocol import Collector, build_packets, pack_packet, unpack_packet
from .qr import decode_qrs, encode_qr


def _run_protocol(size: int, k: int, r: int, loss: float, chunk: int = 2200) -> tuple[bool, str, float]:
    data = os.urandom(size)
    meta_pkt, packets, meta = build_packets(data, "test.bin", chunk, k, r, session=12345)
    collector = Collector()

    def feed(pkt):
        return collector.feed(pack_packet(pkt.session, pkt.kind, pkt.seq, pkt.block, pkt.idx, pkt.payload))

    feed(meta_pkt)
    rng = random.Random(42)
    dropped = 0
    for pkt in packets:
        if rng.random() < loss:
            dropped += 1
            continue
        feed(pkt)

    t = time.time()
    out = collector.try_reconstruct()
    decode_time = time.time() - t
    ok = out == data
    return ok, f"包 {len(packets)}, 丢弃 {dropped}, 收 {collector.accepted}, 块 {collector.progress}, 解码 {decode_time:.2f}s", decode_time


def _run_qr_roundtrip(chunk: int = 2200, ec_level: int = 2) -> tuple[bool, str]:
    payload = os.urandom(chunk + 22)
    t = time.time()
    img = encode_qr(payload, ec_level=ec_level, scale=4)
    gen_ms = (time.time() - t) * 1000

    checks = []
    decoded = decode_qrs(cv2_bgr(img), is_pure=True)
    checks.append(("原图", bool(decoded) and decoded[0] == payload))

    # JPEG 有损压缩 + 缩放，模拟摄像头/视频压缩后的退化
    pil = Image.fromarray(img, mode="L")
    buf = io.BytesIO()
    pil.save(buf, format="JPEG", quality=55)
    buf.seek(0)
    degraded = np.asarray(Image.open(buf).resize((img.shape[1] // 2, img.shape[0] // 2), Image.Resampling.BILINEAR))
    degraded_bgr = cv2_bgr(degraded)
    decoded2 = decode_qrs(degraded_bgr, is_pure=False)
    checks.append(("JPEG55+half", bool(decoded2) and decoded2[0] == payload))

    ok = all(v for _, v in checks)
    detail = f"生成 {gen_ms:.1f}ms, 图 {img.shape}, " + ", ".join(f"{n}={'OK' if v else 'FAIL'}" for n, v in checks)
    return ok, detail


def cv2_bgr(gray: np.ndarray) -> np.ndarray:
    import cv2

    return cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="airgap 自测")
    p.add_argument("--size", type=int, default=256 * 1024, help="测试文件大小，默认 256 KiB")
    p.add_argument("--chunk", type=int, default=2200)
    p.add_argument("--k", type=int, default=32)
    p.add_argument("--r", type=int, default=8)
    p.add_argument("--loss", type=float, default=0.10, help="丢包测试用的丢包率，默认 0.10")
    args = p.parse_args(argv)

    print("=== airgap 自测 ===")
    all_ok = True

    # 1) FEC 基础正确性
    try:
        k, r, length = 6, 3, 40
        blocks = [os.urandom(length) for _ in range(k)]
        parity = fec.encode(blocks, r)
        for drop in ([], [0], [2, 4], [1, 5, 7]):
            avail = {i: b for i, b in enumerate(blocks + parity) if i not in drop}
            out = fec.decode(avail, k, r, length)
            assert out == blocks, f"丢失 {drop} 时恢复失败"
        print("[OK] GF(256) Cauchy RS 纠删码：任意 k 个分包可恢复")
    except Exception as exc:
        all_ok = False
        print(f"[FAIL] 纠删码：{exc}")

    # 2) 协议无丢包
    ok, detail, _ = _run_protocol(args.size, args.k, args.r, 0.0, args.chunk)
    all_ok &= ok
    print(f"[{'OK' if ok else 'FAIL'}] 协议无丢包回环：{detail}")

    # 3) 协议随机丢包（冗余需大于实际丢包率才有余量）
    ok, detail, _ = _run_protocol(args.size, args.k, args.r, args.loss, args.chunk)
    all_ok &= ok
    print(f"[{'OK' if ok else 'FAIL'}] 协议 {args.loss:.0%} 丢包 (r={args.r})：{detail}")

    # 4) 高丢包场景：提高 r 后应能恢复
    hi_r = max(24, args.r)
    ok2, detail2, _ = _run_protocol(args.size, args.k, hi_r, 0.25, args.chunk)
    all_ok &= ok2
    print(f"[{'OK' if ok2 else 'FAIL'}] 协议 25% 丢包 (r={hi_r})：{detail2}")

    # 4) 真实二维码图像回环（含退化）
    ok, detail = _run_qr_roundtrip(args.chunk)
    all_ok &= ok
    print(f"[{'OK' if ok else 'FAIL'}] 二维码图像回环：{detail}")

    # 5) 包格式校验：篡改任一字节必须被 CRC 拒绝
    good = pack_packet(1, 1, 1, 0, 0, b"hello airgap")
    bad = bytearray(good)
    bad[30] ^= 0xFF
    ok = unpack_packet(bytes(bad)) is None and unpack_packet(good) is not None
    all_ok &= ok
    print(f"[{'OK' if ok else 'FAIL'}] CRC 损坏检测")

    useful = args.chunk * args.k / (args.k + args.r)
    print(f"\n理论带宽：{args.chunk} B/帧 × 15 fps × {args.k}/{args.k + args.r} 有效率 ≈ {useful * 15 / 1024:.1f} KiB/s")
    print("结论：" + ("全部通过" if all_ok else "存在失败项"))
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
