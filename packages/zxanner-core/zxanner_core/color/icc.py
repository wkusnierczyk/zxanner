"""Writes ICC profiles, version 2.4, which every program reads."""

from __future__ import annotations

import struct
from datetime import datetime
from functools import lru_cache
from typing import Final

import numpy as np

from zxanner_core.color.science import D50, P3_TO_XYZ
from zxanner_core.raster import Pixels
from zxanner_core.stages.tone import to_linear

COPYRIGHT: Final = "No copyright, use freely"


def scanner_profile(grid: Pixels, description: str, made: datetime) -> bytes:
    """An input profile from a table of L*a*b* colours at the nodes of an even grid over device RGB.

    `grid` has the shape (n, n, n, 3), red changing slowest, as the format wants it.
    """
    table = _lut16(grid)
    tags = {
        b"desc": _description(description),
        b"cprt": _text(COPYRIGHT),
        b"wtpt": _xyz(D50),
        b"A2B0": table,
    }
    return _profile(b"scnr", b"Lab ", tags, made)


@lru_cache(maxsize=1)
def display_p3() -> bytes:
    """Display P3, whose colours reach further than sRGB's."""
    samples = to_linear(np.linspace(0, 1, 1024))
    curve = _curve(samples)
    red, green, blue = P3_TO_XYZ.T
    tags = {
        b"desc": _description("Display P3"),
        b"cprt": _text(COPYRIGHT),
        b"wtpt": _xyz(D50),
        b"rXYZ": _xyz(red),
        b"gXYZ": _xyz(green),
        b"bXYZ": _xyz(blue),
        b"rTRC": curve,
        b"gTRC": curve,
        b"bTRC": curve,
    }
    return _profile(b"mntr", b"XYZ ", tags, datetime(2024, 1, 1))


def _profile(kind: bytes, connection: bytes, tags: dict[bytes, bytes], made: datetime) -> bytes:
    offset = 128 + 4 + 12 * len(tags)
    directory, body = struct.pack(">I", len(tags)), b""
    placed: dict[bytes, int] = {}
    for name, data in tags.items():
        if data not in placed:  # tags may share their data
            placed[data] = offset + len(body)
            body += data + b"\0" * (-len(data) % 4)
        directory += name + struct.pack(">II", placed[data], len(data))
    date = struct.pack(">6H", made.year, made.month, made.day, made.hour, made.minute, made.second)
    header = b"".join(
        [
            struct.pack(">I4sI", offset + len(body), b"\0" * 4, 0x02400000),
            kind, b"RGB ", connection, date, b"acsp", b"\0" * 4, b"\0" * 4,
            b"\0" * 4, b"\0" * 4, b"\0" * 8,
            struct.pack(">I", 1),  # relative colorimetric
            b"".join(_fixed(v) for v in D50),
            b"\0" * 4, b"\0" * 44,
        ]
    )  # fmt: skip
    assert len(header) == 128
    return header + directory + body


def _lut16(grid: Pixels) -> bytes:
    nodes = grid.shape[0]
    # The encoding of L*a*b* in this type, also in later versions of the format: 0xFF00 is L* 100.
    scaled = np.stack(
        [grid[..., 0] * 652.8, (grid[..., 1] + 128) * 256, (grid[..., 2] + 128) * 256], axis=-1
    )
    table: bytes = np.rint(np.clip(scaled, 0, 65535)).astype(">u2").tobytes()
    straight = struct.pack(">HH", 0, 65535) * 3
    identity = b"".join(_fixed(v) for v in (1, 0, 0, 0, 1, 0, 0, 0, 1))
    head = struct.pack(">4s4xBBBx", b"mft2", 3, 3, nodes) + identity + struct.pack(">HH", 2, 2)
    return head + straight + table + straight


def _curve(samples: Pixels) -> bytes:
    values = np.rint(samples * 65535).astype(">u2").tobytes()
    return struct.pack(">4s4xI", b"curv", len(samples)) + values


def _xyz(value: Pixels) -> bytes:
    return b"XYZ \0\0\0\0" + b"".join(_fixed(v) for v in value)


def _text(text: str) -> bytes:
    return b"text\0\0\0\0" + text.encode("ascii", "replace") + b"\0"


def _description(text: str) -> bytes:
    plain = text.encode("ascii", "replace") + b"\0"
    return (
        struct.pack(">4s4xI", b"desc", len(plain)) + plain + struct.pack(">II", 0, 0) + b"\0" * 70
    )


def _fixed(value: float) -> bytes:
    return struct.pack(">i", round(float(value) * 65536))
