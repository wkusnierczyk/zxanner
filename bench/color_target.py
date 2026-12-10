"""Draws an IT8.7/2 target as a made-up scanner sees it, with a reference file that says what is there.

The scanner mixes its channels, bends its tones and adds noise, in ways that no simple correction undoes.
"""

from __future__ import annotations

from typing import Final

import numpy as np
from PIL import Image, ImageDraw
from zxanner_core.color.cgats import COLUMNS, ROWS, patch_names
from zxanner_core.color.science import lab_to_xyz
from zxanner_core.raster import Pixels, Raster

#: What each channel of the sensor makes of X, Y and Z. No real eye sees like this, nor does a real sensor.
SENSOR: Final = np.array([[2.35, -0.82, -0.28], [-0.74, 1.62, 0.14], [0.12, -0.28, 1.36]])
#: Where the patches lie on the sheet, as shares of its width and height.
INSET: Final = (0.05, 0.10, 0.95, 0.76)
SHEET_MM: Final = (178.0, 127.0)


def reference_lab() -> Pixels:
    """Twelve hues in three depths and four strengths, then seven scales, as on the real target, and three
    columns of skin and earth that makers fill as they like."""
    colors: list[tuple[float, float, float]] = []
    for row in range(len(ROWS)):
        hue = np.radians(row * 30 + 15)
        for depth, strongest in ((28, 34), (52, 52), (76, 34)):
            for strength in range(1, 5):
                chroma = strongest * strength / 4
                colors.append((depth, chroma * np.cos(hue), chroma * np.sin(hue)))
        light = 93 - 76 * row / 11
        fade = 1 - abs(light - 52) / 60
        for angle in (230, 350, 95, None, 35, 145, 285):
            chroma = 0 if angle is None else 48 * fade
            turn = np.radians(angle or 0)
            colors.append((light, chroma * np.cos(turn), chroma * np.sin(turn)))
        for extra in range(3):
            colors.append((85 - 5 * row, 8 + 3 * extra + row, 12 + 5 * extra))
    return np.array(colors)


def reference_file(lab: Pixels) -> str:
    rows = "\n".join(
        f"{name[0]}{int(name[1:]):02}\t{value[0]:.3f}\t{value[1]:.3f}\t{value[2]:.3f}"
        for name, value in zip(patch_names(), lab, strict=True)
    )
    return (
        'IT8.7/2\nORIGINATOR "zxanner bench"\nDESCRIPTOR "Made up; no real target"\n'
        "NUMBER_OF_FIELDS 4\nBEGIN_DATA_FORMAT\nSAMPLE_ID LAB_L LAB_A LAB_B\nEND_DATA_FORMAT\n"
        f"NUMBER_OF_SETS {len(lab)}\nBEGIN_DATA\n{rows}\nEND_DATA\n"
    )


def sensed_color(lab: Pixels) -> Pixels:
    """What the sensor gives for a colour, from 0 to 1."""
    light = np.clip(lab_to_xyz(lab) @ SENSOR.T, 0, None)
    bent = np.clip(light * 0.95 + 0.004, 0, 1) ** (1 / 1.9)
    seen: Pixels = np.clip(bent + 0.03 * np.sin(np.pi * bent), 0, 1)
    return seen


def scan_of_target(
    lab: Pixels, *, dpi: int = 200, angle: float = 1.2, noise: float = 1.5, seed: int = 4
) -> tuple[Raster, Pixels]:
    """The glass with the target on it, turned clockwise by `angle`, and where its corners lie in mm."""

    def value(color: Pixels) -> tuple[int, int, int]:
        red, green, blue = np.rint(sensed_color(np.asarray(color, dtype=float)) * 255).astype(int)
        return int(red), int(green), int(blue)

    scale = dpi / 25.4
    width, height = (round(side * scale) for side in SHEET_MM)
    sheet = Image.new("RGB", (width, height), value(np.array([70, 0, 0])))
    draw = ImageDraw.Draw(sheet)
    left, top, right, bottom = (
        share * side for share, side in zip(INSET, (width, height) * 2, strict=True)
    )
    across, down = (right - left) / COLUMNS, (bottom - top) / len(ROWS)
    for index, color in enumerate(lab):
        row, column = divmod(index, COLUMNS)
        corner = left + column * across, top + row * down
        draw.rectangle((*corner, corner[0] + across, corner[1] + down), fill=value(color))
    for step in range(24):
        x = left + step * (right - left) / 24
        box = (x, height * 0.82, x + (right - left) / 24, height * 0.94)
        draw.rectangle(box, fill=value(np.array([95 - 4 * step, 0, 0])))

    glass = Image.new("RGB", (round(216 * scale), round(297 * scale)), value(np.array([98, 0, 1])))
    turned = sheet.convert("RGBA").rotate(-angle, expand=True, resample=Image.Resampling.BICUBIC)
    place = round(15 * scale), round(22 * scale)
    glass.paste(turned, place, turned)
    pixels = np.asarray(glass).astype(float)
    pixels += np.random.default_rng(seed).normal(0, noise, pixels.shape)
    raster = Raster(np.clip(np.rint(pixels), 0, 255).astype(np.uint8), (dpi, dpi))

    turn = np.radians(angle)
    matrix = np.array([[np.cos(turn), -np.sin(turn)], [np.sin(turn), np.cos(turn)]])
    flat = np.array([[left, top], [right, top], [right, bottom], [left, bottom]]) - (
        width / 2,
        height / 2,
    )
    centre = np.array(place) + np.array(turned.size) / 2
    return raster, (flat @ matrix.T + centre) / scale
