"""Reads the reference file that comes with a target: a CGATS table of what each patch measures."""

from __future__ import annotations

import re
import shlex
from typing import Final

import numpy as np

from zxanner_core.color.science import xyz_to_lab
from zxanner_core.storage import StorageError

ROWS: Final = "ABCDEFGHIJKL"
COLUMNS: Final = 22


class BadReference(StorageError):
    def __init__(self, message: str) -> None:
        super().__init__("reference_invalid", message)


def read_reference(text: str) -> dict[str, tuple[float, float, float]]:
    """L*a*b* under D50 by patch name, `A1` to `L22` and whatever else the file has, as `GS0`."""
    fields: list[str] = []
    rows: list[list[str]] = []
    place = ""
    for line in text.replace("\r", "\n").splitlines():
        line = line.strip()
        word = line.split()[0].upper() if line else ""
        if word in ("BEGIN_DATA_FORMAT", "BEGIN_DATA"):
            place = word
        elif word in ("END_DATA_FORMAT", "END_DATA"):
            place = ""
        elif line.startswith("#") or not line:
            continue
        elif place == "BEGIN_DATA_FORMAT":
            fields += line.upper().split()
        elif place == "BEGIN_DATA":
            rows.append(shlex.split(line, posix=True) if '"' in line else line.split())
    if not fields or not rows:
        raise BadReference("no table of measurements in it; is it the target's CGATS file?")
    name = next((f for f in ("SAMPLE_ID", "SAMPLE_NAME", "SAMPLEID") if f in fields), None)
    if name is None:
        raise BadReference("its table does not name the patches")
    lab = all(f in fields for f in ("LAB_L", "LAB_A", "LAB_B"))
    wanted = ("LAB_L", "LAB_A", "LAB_B") if lab else ("XYZ_X", "XYZ_Y", "XYZ_Z")
    if any(f not in fields for f in wanted):
        raise BadReference("its table has neither LAB nor XYZ values")
    at = [fields.index(f) for f in wanted]
    found: dict[str, tuple[float, float, float]] = {}
    for row in rows:
        try:
            values = np.array([float(row[i].replace(",", ".")) for i in at])
            patch = _patch(row[fields.index(name)])
        except (IndexError, ValueError):
            raise BadReference(f"a row that cannot be read: {' '.join(row)[:80]}") from None
        one, two, three = values if lab else xyz_to_lab(values / 100)
        found[patch] = (float(one), float(two), float(three))
    missing = [p for p in patch_names() if p not in found]
    if missing:
        listed = ", ".join(missing[:5])
        raise BadReference(
            f"{len(missing)} of the 264 patches of an IT8.7/2 are missing: {listed}…"
        )
    return found


def patch_names() -> list[str]:
    """The colour patches of an IT8.7/2 target, row by row."""
    return [f"{row}{column}" for row in ROWS for column in range(1, COLUMNS + 1)]


def _patch(text: str) -> str:
    """`A01` and `A1` are the same patch."""
    match = re.fullmatch(r"([A-Za-z]+)0*(\d+)", text.strip())
    return f"{match[1].upper()}{match[2]}" if match else text.strip().upper()
