"""Finds an IT8.7/2 target in a scan, and reads its patches."""

from __future__ import annotations

from typing import Final

import cv2
import numpy as np
from pydantic import Field
from zxanner_device.capabilities import Model

from zxanner_core.color.cgats import COLUMNS, ROWS, patch_names
from zxanner_core.color.science import lab_to_srgb
from zxanner_core.raster import Pixels, Raster
from zxanner_core.storage import StorageError
from zxanner_core.workflows.photos import find_photos

#: The share of each patch that is read, about its middle: edges blur into the neighbours.
CORE: Final = 0.5
#: How well the patches must agree with the reference, 1 being perfectly.
LEAST_LIKENESS: Final = 0.9


class TargetNotFound(StorageError):
    def __init__(self, likeness: float) -> None:
        message = (
            f"no IT8.7/2 target that looks like the reference (likeness {likeness:.2f}, at least "
            f"{LEAST_LIKENESS} is needed); is it the right reference file, and the whole target on the glass?"
        )
        super().__init__("target_not_found", message)


class Corners(Model):
    """The outer corners of the colour patches, in mm: of A1, A22, L22 and L1, in that order."""

    points: tuple[
        tuple[float, float], tuple[float, float], tuple[float, float], tuple[float, float]
    ] = Field(description="x and y of the corners at A1, A22, L22 and L1")


def read_patches(raster: Raster, corners: Corners, core: float = CORE) -> tuple[Pixels, Pixels]:
    """The mean of each patch from 0 to 1, in the order of `patch_names`, and how uneven each is."""
    pixels = raster.pixels if raster.is_color else cv2.cvtColor(raster.pixels, cv2.COLOR_GRAY2RGB)
    size = 24
    # Each patch becomes a square of its own size, whatever the target's angle.
    target = (
        np.array([[0, 0], [COLUMNS, 0], [COLUMNS, len(ROWS)], [0, len(ROWS)]], np.float32) * size
    )
    matrix = cv2.getPerspectiveTransform(_pixels(corners, raster), target)
    shrink = max(round(_patch_width(corners, raster) / size), 1)
    if shrink > 1:  # so that no pixel of a patch is skipped
        pixels = cv2.blur(pixels, (shrink, shrink))
    flat = cv2.warpPerspective(
        pixels, matrix, (COLUMNS * size, len(ROWS) * size), flags=cv2.INTER_LINEAR
    )
    edge = round(size * (1 - core) / 2)
    cells = flat.reshape(len(ROWS), size, COLUMNS, size, 3).astype(float) / raster.maximum
    cores = cells[:, edge : size - edge, :, edge : size - edge].transpose(0, 2, 1, 3, 4)
    flat_cores = cores.reshape(len(ROWS) * COLUMNS, -1, 3)
    return flat_cores.mean(axis=1), flat_cores.std(axis=1).mean(axis=1)


def locate(
    raster: Raster, reference: dict[str, tuple[float, float, float]]
) -> tuple[Corners, float]:
    """The corners of the colour patches, and how alike they look to the reference.

    The target is the largest thing on the glass. Where the patches lie on it differs between makers, so the
    corners are moved about until what is read there looks most like the reference.
    """
    small = raster.scaled(1400)
    if not small.is_color:
        raise TargetNotFound(0)
    expected = lab_to_srgb(np.array([reference[name] for name in patch_names()]))
    best: tuple[float, Pixels] = (-1.0, np.zeros((4, 2)))
    for outline in _outlines(small):
        for turned in range(4):
            whole = np.roll(outline, -turned, axis=0)
            for inset in ((0.04, 0.06, 0.96, 0.74), (0.06, 0.12, 0.94, 0.8), (0.0, 0.0, 1.0, 1.0)):
                start = _inside(whole, inset)
                found = _climb(small, expected, start, rounds=1)
                best = max(best, found, key=lambda pair: pair[0])
    _, points = _climb(small, expected, best[1], rounds=12)
    # So far only the middle of each patch counted, which looks as well a third of a patch away. Counting
    # nearly all of it, only the right place is even.
    _, points = _climb(small, expected, points, rounds=12, core=0.92)
    likeness = _likeness(small, _corners(points), expected)
    if likeness < LEAST_LIKENESS:
        raise TargetNotFound(max(likeness, 0))
    return _corners(points), likeness


def likeness_of(
    raster: Raster, corners: Corners, reference: dict[str, tuple[float, float, float]]
) -> float:
    expected = lab_to_srgb(np.array([reference[name] for name in patch_names()]))
    return _likeness(raster, corners, expected)


def _outlines(raster: Raster) -> list[Pixels]:
    width, height = raster.size_mm
    whole = np.array([[0, 0], [width, 0], [width, height], [0, height]])
    photos = sorted(find_photos(raster, smallest=30, trim=0), key=lambda p: -p.width * p.height)
    found = []
    for photo in photos[:1]:
        angle = np.radians(photo.angle)
        across = np.array([np.cos(angle), np.sin(angle)]) * photo.width / 2
        down = np.array([-np.sin(angle), np.cos(angle)]) * photo.height / 2
        centre = np.array([photo.x, photo.y])
        found.append(np.array([centre - across - down, centre + across - down, centre + across + down, centre - across + down]))  # fmt: skip
    return found or [whole]


def _inside(corners: Pixels, inset: tuple[float, float, float, float]) -> Pixels:
    """A part of a quadrilateral, given as shares of its width and height."""
    left, top, right, bottom = inset
    a, b, c, d = corners

    def at(u: float, v: float) -> Pixels:
        point: Pixels = (1 - v) * ((1 - u) * a + u * b) + v * ((1 - u) * d + u * c)
        return point

    return np.array([at(left, top), at(right, top), at(right, bottom), at(left, bottom)])


def _climb(
    raster: Raster, expected: Pixels, start: Pixels, rounds: int, core: float = CORE
) -> tuple[float, Pixels]:
    """Moves the corners, together and one by one, for as long as it looks better."""
    points = start.copy()
    score = _likeness(raster, _corners(points), expected, core)
    reach = float(np.linalg.norm(points[1] - points[0])) / COLUMNS
    steps = [
        reach * s for s in ((2.0, 1.0, 0.5) if rounds == 1 else (1.0, 0.5, 0.25, 0.1, 0.05, 0.02))
    ]
    groups = [[0, 1, 2, 3], [0, 1], [1, 2], [2, 3], [3, 0]]
    if rounds > 1:
        groups += [[0], [1], [2], [3]]
    for step in steps:
        for _ in range(rounds):
            before = score
            for group in groups:
                for direction in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    trial = points.copy()
                    trial[group] += np.array(direction) * step
                    found = _likeness(raster, _corners(trial), expected, core)
                    if found > score:
                        score, points = found, trial
            if score - before < 1e-5:
                break
    return score, points


def _likeness(raster: Raster, corners: Corners, expected: Pixels, core: float = CORE) -> float:
    """The correlation over the patches and channels, less for patches that are not even inside."""
    read, uneven = read_patches(raster, corners, core)
    one, two = read - read.mean(axis=0), expected - expected.mean(axis=0)
    spread = np.sqrt((one**2).sum() * (two**2).sum())
    if spread == 0:
        return -1.0
    return float((one * two).sum() / spread) - 0.5 * float(uneven.mean())


def _corners(points: Pixels) -> Corners:
    a, b, c, d = ((round(float(x), 3), round(float(y), 3)) for x, y in points)
    return Corners(points=(a, b, c, d))


def _pixels(corners: Corners, raster: Raster) -> Pixels:
    scale = np.array([raster.px(1), raster.px(1, "y")])
    points: Pixels = (np.array(corners.points) * scale).astype(np.float32)
    return points


def _patch_width(corners: Corners, raster: Raster) -> float:
    points = _pixels(corners, raster)
    return float(np.linalg.norm(points[1] - points[0])) / COLUMNS
