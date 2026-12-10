"""Reads an image's dimensions from its header, with nothing but the standard library.

The device layer checks what was delivered but does no image processing, so it decodes no pixels and
has no imaging dependency.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ImageInfo:
    mime: str
    width: int | None = None
    height: int | None = None
    channels: int | None = None
    bits: int | None = None
    dpi: tuple[float, float] | None = None


def read_info(data: bytes) -> ImageInfo | None:
    """What the header says, or `None` for data in no known format or cut short."""
    try:
        if data.startswith(b"\xff\xd8"):
            return _jpeg(data)
        if data.startswith(b"\x89PNG\r\n\x1a\n"):
            return _png(data)
        if data[:4] in (b"II*\0", b"MM\0*"):
            return _tiff(data)
        if data.startswith(b"BM"):
            return _bmp(data)
    except (struct.error, IndexError, ZeroDivisionError):
        return None
    if data.startswith(b"%PDF-"):
        return ImageInfo(mime="application/pdf")
    return None


def _jpeg(data: bytes) -> ImageInfo | None:
    position = 2
    dpi: tuple[float, float] | None = None
    while position < len(data):
        if data[position] != 0xFF:
            return None
        marker = data[position + 1]
        if marker == 0xFF:  # fill byte
            position += 1
            continue
        if marker == 0x01 or 0xD0 <= marker <= 0xD7:  # markers with no length
            position += 2
            continue
        (length,) = struct.unpack_from(">H", data, position + 2)
        body = position + 4
        if marker == 0xE0 and data[body : body + 5] == b"JFIF\0":
            unit, x, y = struct.unpack_from(">BHH", data, body + 7)
            if unit in (1, 2) and x and y:
                scale = 1.0 if unit == 1 else 2.54
                dpi = (x * scale, y * scale)
        if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
            bits, height, width, channels = struct.unpack_from(">BHHB", data, body)
            # Some devices send a height of 0 and state it after the scan data (the DNL marker).
            return ImageInfo("image/jpeg", width, height or None, channels, bits, dpi)
        if marker == 0xDA:
            return None
        position += 2 + length
    return None


def _png(data: bytes) -> ImageInfo | None:
    width, height, bits, kind = struct.unpack_from(">IIBB", data, 16)
    channels = {0: 1, 2: 3, 3: 3, 4: 2, 6: 4}.get(kind)
    dpi: tuple[float, float] | None = None
    position = 8
    while position + 8 <= len(data):
        (length,) = struct.unpack_from(">I", data, position)
        name = data[position + 4 : position + 8]
        if name == b"pHYs":
            x, y, unit = struct.unpack_from(">IIB", data, position + 8)
            if unit == 1 and x and y:
                dpi = (x * 0.0254, y * 0.0254)
        if name == b"IDAT":
            break
        position += 12 + length
    return ImageInfo("image/png", width, height, channels, bits, dpi)


def _tiff(data: bytes) -> ImageInfo | None:
    order = "<" if data[:2] == b"II" else ">"
    (offset,) = struct.unpack_from(f"{order}I", data, 4)
    (count,) = struct.unpack_from(f"{order}H", data, offset)
    tags: dict[int, int] = {}
    for index in range(count):
        entry = offset + 2 + 12 * index
        tag, kind, number = struct.unpack_from(f"{order}HHI", data, entry)
        if kind == 3:
            where = entry + 8
            if number > 2:
                (where,) = struct.unpack_from(f"{order}I", data, entry + 8)
            (tags[tag],) = struct.unpack_from(f"{order}H", data, where)
        elif kind in (4, 5):
            (tags[tag],) = struct.unpack_from(f"{order}I", data, entry + 8)
    dpi: tuple[float, float] | None = None
    if 282 in tags and 283 in tags and tags.get(296, 2) in (2, 3):
        scale = 1.0 if tags.get(296, 2) == 2 else 2.54
        x, y = (_rational(data, order, tags[t]) * scale for t in (282, 283))
        dpi = (x, y)
    return ImageInfo(
        "image/tiff", tags.get(256), tags.get(257), tags.get(277, 1), tags.get(258, 1), dpi
    )


def _rational(data: bytes, order: str, offset: int) -> float:
    top, bottom = struct.unpack_from(f"{order}II", data, offset)
    return float(top / bottom)


def _bmp(data: bytes) -> ImageInfo | None:
    width, height, _, depth = struct.unpack_from("<iiHH", data, 18)
    x, y = struct.unpack_from("<ii", data, 38)
    channels, bits = (3, 8) if depth >= 24 else (1, depth)
    dpi = (x * 0.0254, y * 0.0254) if x > 0 and y > 0 else None
    return ImageInfo("image/bmp", width, abs(height), channels, bits, dpi)
