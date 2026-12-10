"""Scans with known noise and known misplacement, and pictures printed with a known screen."""

from __future__ import annotations

from typing import Final

import cv2
import numpy as np
from zxanner_core.raster import Pixels, Raster

DPI: Final = 600
NOISE: Final = 4.0
#: How far each pass lies from the first in pixels, down more than across, as a carriage does it.
SHIFTS: Final = (
    (0.0, 0.0), (0.31, -0.84), (-0.22, 1.37), (0.45, 0.52),
    (-0.38, -1.71), (0.17, 2.06), (0.28, -0.43), (-0.41, 0.95),
)  # fmt: skip
#: The usual angles of cyan, magenta, yellow and black.
ANGLES: Final = (15.0, 75.0, 0.0, 45.0)


def picture(size: tuple[int, int] = (1200, 1600), seed: int = 11) -> Pixels:
    """Soft shapes with some edges, and an even patch in the lower right corner. RGB from 0 to 1."""
    height, width = size
    generator = np.random.default_rng(seed)
    down, across = np.mgrid[0:height, 0:width].astype(np.float32)
    image = np.stack(
        [0.35 + 0.4 * across / width, 0.45 + 0.3 * down / height, 0.6 - 0.3 * across / width], 2
    )
    for number in range(14):
        x, y = generator.uniform(0, width * 0.75), generator.uniform(0, height)
        radius = generator.uniform(40, 220)
        color = generator.uniform(0.1, 0.95, 3)
        softness = (0.8, 2.5, 8.0)[number % 3]  # some edges are sharp, as in any picture
        depth = np.clip((np.hypot(across - x, down - y) - radius) / softness, -50, 50)
        image += (color - image) * (1 / (1 + np.exp(depth)))[..., None] * 0.85
    for number in range(9):  # railings, hair, writing: lines from 4 to 12 pixels wide
        left, thick = 60 + 45 * number, 4 + number
        image[80:420, left : left + thick] = (0.15, 0.14, 0.2)
    image[-260:, -340:] = (0.55, 0.52, 0.48)
    result: Pixels = np.clip(cv2.GaussianBlur(image.astype(np.float32), (0, 0), 0.8), 0, 1)
    return result


def passes(count: int, seed: int = 5) -> list[Raster]:
    """The same picture scanned several times."""
    clean = picture() * 255
    generator = np.random.default_rng(seed)
    height, width = clean.shape[:2]
    found = []
    for dx, dy in SHIFTS[:count]:
        matrix = np.array([[1, 0, dx], [0, 1, dy]], dtype=np.float64)
        moved = cv2.warpAffine(
            clean, matrix, (width, height), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE
        )
        noisy = moved + generator.normal(0, NOISE, clean.shape)
        found.append(Raster(np.clip(np.rint(noisy), 0, 255).astype(np.uint8), (DPI, DPI)))
    return found


def printed(clean: Pixels, lpi: float, dpi: int = DPI, noise: float = 2.0) -> Raster:
    """A picture as four inks in dots of varying size, and as the sensor then sees it."""
    scale = 3  # drawn finer than it is scanned, as ink is
    height, width = clean.shape[:2]
    large = cv2.resize(clean, (width * scale, height * scale), interpolation=cv2.INTER_LINEAR)
    black = 1 - large.max(axis=2)
    inks = [
        *(
            np.moveaxis(
                (1 - large - black[..., None]) / np.maximum(1 - black[..., None], 1e-3), 2, 0
            )
        ),
        black,
    ]
    down, across = np.mgrid[0 : height * scale, 0 : width * scale].astype(np.float32)
    period = dpi * scale / lpi
    page = np.ones_like(large)
    for ink, angle, channel in zip(inks, ANGLES, (0, 1, 2, None), strict=True):
        turn = np.radians(angle)
        u = (across * np.cos(turn) + down * np.sin(turn)) * 2 * np.pi / period
        v = (-across * np.sin(turn) + down * np.cos(turn)) * 2 * np.pi / period
        # The share of the cell where this is below a tone is the tone, so the dots have the right size.
        threshold = _even((np.cos(u) + np.cos(v)) / 4 + 0.5)
        dots = (threshold < ink).astype(np.float32)
        if channel is None:
            page *= (1 - 0.92 * dots)[..., None]
        else:
            page[..., channel] *= 1 - 0.85 * dots
    page = cv2.GaussianBlur(page, (0, 0), 0.6 * scale)
    seen = cv2.resize(page, (width, height), interpolation=cv2.INTER_AREA) * 255
    seen = seen + np.random.default_rng(6).normal(0, noise, seen.shape)
    return Raster(np.clip(np.rint(seen), 0, 255).astype(np.uint8), (dpi, dpi))


def _even(values: Pixels) -> Pixels:
    """Bends values so that each share of them lies below that share."""
    levels = np.linspace(0, 1, 513)
    counts, _ = np.histogram(values, bins=levels)
    total = np.concatenate([[0], np.cumsum(counts)]) / values.size
    result: Pixels = np.interp(values, levels, total).astype(np.float32)
    return result


def inked(clean: Pixels) -> Pixels:
    """What a printed picture is without its dots: the tones that its inks give when seen from afar."""
    black = 1 - clean.max(axis=2)
    share = (1 - clean - black[..., None]) / np.maximum(1 - black[..., None], 1e-3)
    result: Pixels = (1 - 0.85 * share) * (1 - 0.92 * black)[..., None]
    return result
