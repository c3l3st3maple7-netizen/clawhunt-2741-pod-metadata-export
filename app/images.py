"""Cover image helpers: write seed covers and read dimensions without an image library."""

from __future__ import annotations

import struct
import zlib
from pathlib import Path

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def write_png(
    path: Path, width: int, height: int, rgb: tuple[int, int, int] = (32, 96, 160)
) -> bytes:
    raw = b"".join(b"\x00" + bytes(rgb) * width for _ in range(height))

    def chunk(kind: bytes, payload: bytes) -> bytes:
        return (
            struct.pack(">I", len(payload))
            + kind
            + payload
            + struct.pack(">I", zlib.crc32(kind + payload) & 0xFFFFFFFF)
        )

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    data = PNG_SIGNATURE + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw, 6))
    data += chunk(b"IEND", b"")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return data


def _png_size(blob: bytes) -> tuple[int, int]:
    if not blob.startswith(PNG_SIGNATURE):
        raise ValueError("not a PNG")
    width, height = struct.unpack(">II", blob[16:24])
    return width, height


def _jpeg_size(blob: bytes) -> tuple[int, int]:
    if not blob.startswith(b"\xff\xd8"):
        raise ValueError("not a JPEG")
    index = 2
    while index < len(blob) - 9:
        if blob[index] != 0xFF:
            index += 1
            continue
        marker = blob[index + 1]
        if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
            height, width = struct.unpack(">HH", blob[index + 5 : index + 9])
            return width, height
        if marker in (0xD8, 0xD9):
            index += 2
            continue
        length = struct.unpack(">H", blob[index + 2 : index + 4])[0]
        index += 2 + length
    raise ValueError("no SOF marker")


def image_size(blob: bytes) -> tuple[int, int]:
    if blob.startswith(PNG_SIGNATURE):
        return _png_size(blob)
    return _jpeg_size(blob)


def image_format(blob: bytes) -> str:
    return "PNG" if blob.startswith(PNG_SIGNATURE) else "JPEG"
