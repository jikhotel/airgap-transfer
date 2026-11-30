"""GF(256) 上的 Cauchy Reed-Solomon 纠删码（包级）。

信道是单向的，A 无法向 B 请求重传，所以用纠删码代替 ARQ：
把每 k 个数据分包编成 k+r 个分包，接收端只要收到其中任意 k 个
就能完整还原，最多容忍 r 个分包丢失/损坏。

实现要点：
- 有限域 GF(2^8)，本原多项式 x^8+x^4+x^3+x^2+1 (0x11D)
- Cauchy 矩阵保证任意 k 行子矩阵可逆（MDS 性质）
- 每个字节位置独立编码，用 numpy 查表做异或，速度足够实时
"""

from __future__ import annotations

import numpy as np

# ---- GF(256) 基础表 ----
EXP = [0] * 512
LOG = [0] * 256

_x = 1
for _i in range(255):
    EXP[_i] = _x
    LOG[_x] = _i
    _x <<= 1
    if _x & 0x100:
        _x ^= 0x11D
for _i in range(255, 512):
    EXP[_i] = EXP[_i - 255]


def gf_mul(a: int, b: int) -> int:
    if a == 0 or b == 0:
        return 0
    return EXP[LOG[a] + LOG[b]]


def gf_inv(a: int) -> int:
    if a == 0:
        raise ZeroDivisionError("GF(256): 0 没有逆元")
    return EXP[255 - LOG[a]]


# 预生成 256 张乘法表，编码/解码时用查表 + 异或替代逐字节乘法
MUL_TABLES = [np.array([gf_mul(c, i) for i in range(256)], dtype=np.uint8) for c in range(256)]


def cauchy_matrix(k: int, r: int) -> list[list[int]]:
    """生成 r x k 的 Cauchy 系数矩阵。

    取 x = 0..r-1, y = r..r+k-1，所有元素互不相同，
    因此 x[j] ^ y[i] != 0，逆元存在；且任意子矩阵可逆。
    """
    if k + r > 255:
        raise ValueError("GF(256) 下 k+r 必须 <= 255")
    xs = list(range(r))
    ys = list(range(r, r + k))
    return [[gf_inv(xs[j] ^ ys[i]) for i in range(k)] for j in range(r)]


def encode(data_packets: list[bytes], r: int) -> list[bytes]:
    """对 k 个等长数据分包生成 r 个校验分包。"""
    k = len(data_packets)
    if k == 0 or r == 0:
        return []
    length = len(data_packets[0])
    if any(len(p) != length for p in data_packets):
        raise ValueError("所有数据分包必须等长")

    coeff = cauchy_matrix(k, r)
    arr = np.frombuffer(b"".join(data_packets), dtype=np.uint8).reshape(k, length)
    parity = np.zeros((r, length), dtype=np.uint8)
    for j in range(r):
        row = parity[j]
        for i in range(k):
            c = coeff[j][i]
            if c:
                row ^= MUL_TABLES[c][arr[i]]
    return [row.tobytes() for row in parity]


def _mat_inv(mat: list[list[int]]) -> list[list[int]]:
    """GF(256) 高斯-约当求逆。"""
    n = len(mat)
    aug = [list(mat[i]) + [1 if i == j else 0 for j in range(n)] for i in range(n)]
    for col in range(n):
        pivot = next((row for row in range(col, n) if aug[row][col] != 0), None)
        if pivot is None:
            raise ValueError("矩阵奇异，无法解码")
        aug[col], aug[pivot] = aug[pivot], aug[col]
        inv = gf_inv(aug[col][col])
        aug[col] = [gf_mul(v, inv) for v in aug[col]]
        for row in range(n):
            if row != col and aug[row][col]:
                factor = aug[row][col]
                aug[row] = [aug[row][j] ^ gf_mul(factor, aug[col][j]) for j in range(2 * n)]
    return [row[n:] for row in aug]


def decode(packets: dict[int, bytes], k: int, r: int, length: int) -> list[bytes]:
    """从任意 k 个分包还原 k 个原始数据分包。

    packets: {分包索引: 分包内容}，索引 0..k-1 为数据，k..k+r-1 为校验。
    """
    if len(packets) < k:
        raise ValueError(f"分包不足：需要 {k} 个，只有 {len(packets)} 个")
    idx = sorted(packets)[:k]
    if any(i < 0 or i >= k + r for i in idx):
        raise ValueError("分包索引越界")

    coeff = cauchy_matrix(k, r)
    gen = []
    for i in idx:
        if i < k:
            gen.append([1 if j == i else 0 for j in range(k)])
        else:
            gen.append(coeff[i - k])

    inv = _mat_inv(gen)
    received = np.frombuffer(b"".join(packets[i] for i in idx), dtype=np.uint8).reshape(k, length)
    result = np.zeros((k, length), dtype=np.uint8)
    for i in range(k):
        row = result[i]
        for j in range(k):
            c = inv[i][j]
            if c:
                row ^= MUL_TABLES[c][received[j]]
    return [row.tobytes() for row in result]
