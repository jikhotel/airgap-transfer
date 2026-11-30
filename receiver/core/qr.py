"""二维码编解码封装：zxing-cpp 直接搬运原始二进制，不做文本转码。"""

from __future__ import annotations

import numpy as np
import zxingcpp

QR_FORMAT = zxingcpp.BarcodeFormat.QRCode


def encode_qr(raw: bytes, ec_level: int = 2, scale: int = 4) -> np.ndarray:
    """把原始字节编码成灰度二维码图（0=黑, 255=白）。"""
    barcode = zxingcpp.create_barcode(raw, QR_FORMAT, ec_level=ec_level)
    return np.asarray(zxingcpp.write_barcode_to_image(barcode, scale=scale, add_quiet_zones=True))


def decode_qrs(image: np.ndarray, try_rotate: bool = False, try_invert: bool = False, is_pure: bool = False) -> list[bytes]:
    """从 BGR 或灰度图中解出所有二维码的原始字节。"""
    results = zxingcpp.read_barcodes(
        image,
        formats=QR_FORMAT,
        try_rotate=try_rotate,
        try_downscale=True,
        try_invert=try_invert,
        is_pure=is_pure,
    )
    return [r.bytes for r in results]
