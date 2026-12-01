"""空气间隙传输的线格式：分包、校验、会话与重组。

每个二维码里放一个完整的二进制分包：
    [18 字节包头][payload][4 字节 CRC32]
包头固定长度，便于解析；CRC32 拦住解码错误，避免脏数据进入纠删码。
"""

from __future__ import annotations

import hashlib
import json
import os
import struct
import zlib
from dataclasses import dataclass, field

from . import fec

MAGIC = b"CFT1"
VERSION = 1
HEADER = struct.Struct("<4sBIBIHH")  # magic, version, session, flags, seq, block, idx
CRC = struct.Struct("<I")
OVERHEAD = HEADER.size + CRC.size  # 22 字节

KIND_META = 0
KIND_DATA = 1
KIND_PARITY = 2
KIND_DONE = 3  # 发送端播完一轮后发出的"完毕"信号
KIND_NAMES = {KIND_META: "meta", KIND_DATA: "data", KIND_PARITY: "parity", KIND_DONE: "done"}


@dataclass
class Meta:
    name: str
    size: int
    sha256: str
    chunk: int
    k: int
    r: int
    nblocks: int
    total: int

    def to_json(self) -> bytes:
        return json.dumps(self.__dict__, ensure_ascii=False, separators=(",", ":")).encode("utf-8")

    @classmethod
    def from_json(cls, raw: bytes) -> "Meta":
        return cls(**json.loads(raw.decode("utf-8")))


@dataclass
class Packet:
    kind: int
    session: int
    seq: int
    block: int
    idx: int
    payload: bytes

    @property
    def key(self) -> tuple[int, int]:
        return (self.block, self.idx)


def new_session() -> int:
    return int.from_bytes(os.urandom(4), "little")


def pack_packet(session: int, kind: int, seq: int, block: int, idx: int, payload: bytes) -> bytes:
    body = HEADER.pack(MAGIC, VERSION, session, kind, seq, block, idx) + payload
    return body + CRC.pack(zlib.crc32(body) & 0xFFFFFFFF)


def unpack_packet(raw: bytes) -> Packet | None:
    if len(raw) < OVERHEAD + 1:
        return None
    body, checksum = raw[:-CRC.size], raw[-CRC.size:]
    if (zlib.crc32(body) & 0xFFFFFFFF) != CRC.unpack(checksum)[0]:
        return None
    magic, ver, session, kind, seq, block, idx = HEADER.unpack(body[: HEADER.size])
    if magic != MAGIC or ver != VERSION or kind not in KIND_NAMES:
        return None
    return Packet(kind, session, seq, block, idx, body[HEADER.size :])


def build_done_packet(session: int, meta: Meta, seq: int) -> Packet:
    """构造"发送完毕"信号包：携带文件哈希与包数，供接收端确认。"""
    payload = json.dumps(
        {"sha256": meta.sha256, "total": meta.total, "name": meta.name, "size": meta.size},
        ensure_ascii=False, separators=(",", ":"),
    ).encode("utf-8")
    return Packet(KIND_DONE, session, seq, 0xFFFF, 0xFFFF, payload)


def build_packets(data: bytes, name: str, chunk: int, k: int, r: int, session: int | None = None) -> tuple[Packet, list[Packet], Meta]:
    """把文件切成 k/r 编码的分包序列，返回 (meta包, 分包列表, 元信息)。"""
    if chunk <= 0 or k <= 0 or r < 0:
        raise ValueError("chunk/k/r 必须为正数（r 可为 0）")
    if k + r > 255:
        raise ValueError("k+r 不能超过 255")

    session = new_session() if session is None else session
    digest = hashlib.sha256(data).hexdigest()
    padded = data + b"\x00" * ((-len(data)) % (chunk * k))
    chunks = [padded[i : i + chunk] for i in range(0, len(padded), chunk)]
    nblocks = len(chunks) // k

    packets: list[Packet] = []
    seq = 1
    for b in range(nblocks):
        block = chunks[b * k : (b + 1) * k]
        parity = fec.encode(block, r) if r else []
        for i, payload in enumerate(block):
            packets.append(Packet(KIND_DATA, session, seq, b, i, payload))
            seq += 1
        for i, payload in enumerate(parity):
            packets.append(Packet(KIND_PARITY, session, seq, b, k + i, payload))
            seq += 1

    meta = Meta(os.path.basename(name), len(data), digest, chunk, k, r, nblocks, seq - 1)
    meta_packet = Packet(KIND_META, session, 0, 0, 0, meta.to_json())
    return meta_packet, packets, meta


class Collector:
    """接收端状态机：收集分包，凑够任意 k 个就恢复对应块。"""

    def __init__(self) -> None:
        self.session: int | None = None
        self.meta: Meta | None = None
        self.packets: dict[tuple[int, int], bytes] = {}
        self.decoded: dict[int, list[bytes]] = {}
        self.rejected = 0
        self.accepted = 0
        self.done_seen = False
        self.done_info: dict | None = None

    def feed(self, raw: bytes) -> str | None:
        """喂入一个二维码的原始字节，返回状态描述或 None。"""
        pkt = unpack_packet(raw)
        if pkt is None:
            self.rejected += 1
            return None

        if pkt.kind == KIND_META:
            try:
                meta = Meta.from_json(pkt.payload)
            except Exception:
                self.rejected += 1
                return None
            if self.session is None:
                self.session = pkt.session
            if self.session != pkt.session:
                return "foreign-session"
            if self.meta != meta:
                self.meta = meta
                # 会话相同但元信息变化 => 视为新一轮传输
                self.packets.clear()
                self.decoded.clear()
            return "meta"

        if pkt.kind == KIND_DONE:
            if self.session is not None and pkt.session != self.session:
                return "foreign-session"
            try:
                self.done_info = json.loads(pkt.payload.decode("utf-8"))
            except Exception:
                return None
            self.done_seen = True
            return "done"

        if self.session is None:
            self.session = pkt.session
        if pkt.session != self.session or self.meta is None:
            return "wait-meta"

        if pkt.block >= self.meta.nblocks:
            return None
        limit = self.meta.k if pkt.kind == KIND_DATA else self.meta.k + self.meta.r
        if pkt.idx >= limit:
            return None

        key = pkt.key
        if key in self.packets:
            return "duplicate"
        self.packets[key] = pkt.payload
        self.accepted += 1
        if len([1 for (b, _), _ in self.packets.items() if b == pkt.block]) == self.meta.k:
            return "block-ready"
        return "packet"

    def try_reconstruct(self) -> bytes | None:
        """若所有块都可恢复，返回拼接后的原始文件字节；否则 None。"""
        if self.meta is None:
            return None
        m = self.meta
        for b in range(m.nblocks):
            if b in self.decoded:
                continue
            available = {idx: payload for (blk, idx), payload in self.packets.items() if blk == b}
            if len(available) < m.k:
                return None
            try:
                self.decoded[b] = fec.decode(available, m.k, m.r, m.chunk)
            except Exception:
                return None

        buf = bytearray()
        for b in range(m.nblocks):
            for chunk in self.decoded[b]:
                buf.extend(chunk)
        data = bytes(buf[: m.size])
        return data if hashlib.sha256(data).hexdigest() == m.sha256 else None

    @property
    def progress(self) -> tuple[int, int]:
        """返回 (已恢复块数, 总块数)。"""
        if self.meta is None:
            return (0, 0)
        return (len(self.decoded), self.meta.nblocks)
