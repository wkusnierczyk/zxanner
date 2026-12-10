"""Stages that change levels and colours, one pixel at a time.

Each is a lookup table over the levels, so a page in 16 bits loses nothing to rounding in between.
"""

from __future__ import annotations

import itertools
from collections.abc import Callable
from typing import ClassVar, Literal

import cv2
import numpy as np
from pydantic import Field, field_validator

from zxanner_core.raster import Pixels, Raster
from zxanner_core.stages.base import Context, Result, Stage, stage, unchanged


def to_linear(values: Pixels) -> Pixels:
    """From sRGB's curve to amounts of light, both from 0 to 1."""
    return np.where(values <= 0.04045, values / 12.92, ((values + 0.055) / 1.055) ** 2.4)


def from_linear(values: Pixels) -> Pixels:
    return np.where(values <= 0.0031308, values * 12.92, 1.055 * values ** (1 / 2.4) - 0.055)


def remap(raster: Raster, *curves: Callable[[Pixels], Pixels]) -> Raster:
    """Puts every level through a curve over 0 to 1: one for all channels, or one for each."""
    levels = np.linspace(0, 1, raster.maximum + 1)
    # Rounded twice: a flat curve that wavers by 1e-17 around a half must not flip between levels.
    tables = [
        np.rint(np.round(np.clip(curve(levels), 0, 1) * raster.maximum, 6)).astype(
            raster.pixels.dtype
        )
        for curve in curves
    ]
    if len(tables) == 1:
        return raster.with_pixels(tables[0][raster.pixels])
    channels = [table[raster.pixels[:, :, i]] for i, table in enumerate(tables)]
    return raster.with_pixels(np.dstack(channels))


@stage
class Levels(Stage):
    """Set which levels become black and white, and the brightness in between."""

    group: ClassVar[str] = "tone"
    stage: Literal["levels"] = "levels"
    black: float = Field(default=0, ge=0, lt=1, description="This level and below become black")
    white: float = Field(default=1, gt=0, le=1, description="This level and above become white")
    gamma: float = Field(default=1, ge=0.1, le=10, description="Above 1 brightens the middle")

    def apply(self, raster: Raster, context: Context) -> Result:
        if raster.bilevel:
            return unchanged(raster, "bilevel")
        if (self.black, self.white, self.gamma) == (0, 1, 1):
            return unchanged(raster)
        span = max(self.white - self.black, 1e-6)
        return Result(
            remap(raster, lambda v: np.clip((v - self.black) / span, 0, 1) ** (1 / self.gamma))
        )


@stage
class Gamma(Stage):
    """Brighten or darken the middle tones."""

    group: ClassVar[str] = "tone"
    stage: Literal["gamma"] = "gamma"
    gamma: float = Field(default=1, ge=0.1, le=10, description="Above 1 brightens")

    def apply(self, raster: Raster, context: Context) -> Result:
        if raster.bilevel:
            return unchanged(raster, "bilevel")
        if self.gamma == 1:
            return unchanged(raster)
        return Result(remap(raster, lambda v: v ** (1 / self.gamma)))


def smooth_curve(points: tuple[tuple[float, float], ...]) -> Callable[[Pixels], Pixels]:
    """A smooth curve through the points that never overshoots them (Fritsch and Carlson)."""
    x = np.array([p[0] for p in points])
    y = np.array([p[1] for p in points])
    steps = np.diff(x)
    slopes = np.diff(y) / steps
    tangents = np.concatenate([slopes[:1], (slopes[:-1] + slopes[1:]) / 2, slopes[-1:]])
    for i, slope in enumerate(slopes):
        if slope == 0:
            tangents[i] = tangents[i + 1] = 0
            continue
        a, b = tangents[i] / slope, tangents[i + 1] / slope
        a, b = max(a, 0.0), max(b, 0.0)
        if (size := float(np.hypot(a, b))) > 3:
            a, b = 3 * a / size, 3 * b / size
        tangents[i], tangents[i + 1] = a * slope, b * slope

    def curve(values: Pixels) -> Pixels:
        i = np.clip(np.searchsorted(x, values, side="right") - 1, 0, len(steps) - 1)
        t = np.clip((values - x[i]) / steps[i], 0, 1)
        result: Pixels = (
            (1 + 2 * t) * (1 - t) ** 2 * y[i]
            + t * (1 - t) ** 2 * steps[i] * tangents[i]
            + t**2 * (3 - 2 * t) * y[i + 1]
            + t**2 * (t - 1) * steps[i] * tangents[i + 1]
        )
        return result

    return curve


@stage
class Curves(Stage):
    """Draw a tone curve through points."""

    group: ClassVar[str] = "tone"
    stage: Literal["curves"] = "curves"
    points: tuple[tuple[float, float], ...] = Field(
        default=((0, 0), (1, 1)),
        min_length=2,
        max_length=16,
        description="Pairs of a level and what it becomes, from 0 to 1, in order",
    )

    @field_validator("points")
    @classmethod
    def _in_order(cls, points: tuple[tuple[float, float], ...]) -> tuple[tuple[float, float], ...]:
        if any(not 0 <= v <= 1 for point in points for v in point):
            raise ValueError("levels run from 0 to 1")
        if any(b[0] - a[0] < 1e-6 for a, b in itertools.pairwise(points)):
            raise ValueError("each point lies to the right of the one before")
        return points

    def apply(self, raster: Raster, context: Context) -> Result:
        if raster.bilevel:
            return unchanged(raster, "bilevel")
        if all(x == y for x, y in self.points):
            return unchanged(raster)
        return Result(remap(raster, smooth_curve(self.points)))


@stage
class WhitePoint(Stage):
    """Make the paper white and take its tint out of the colours."""

    group: ClassVar[str] = "tone"
    stage: Literal["white_point"] = "white_point"
    strength: float = Field(default=1, ge=0, le=1, description="0 leaves the paper as it is")
    darkest: float = Field(
        default=0.5, ge=0, le=1, description="Paper darker than this level is taken for a picture"
    )

    def apply(self, raster: Raster, context: Context) -> Result:
        if raster.bilevel:
            return unchanged(raster, "bilevel")
        paper = _paper(raster)
        found = {"paper": [round(float(v), 3) for v in paper]}
        if paper.min() < self.darkest:
            return unchanged(raster, "no_paper", **found)
        if self.strength == 0 or paper.min() >= 1:
            return unchanged(raster, **found)
        # Light adds up in linear light only: scaled there, the tint goes and the ink keeps its hue.
        gains = 1 + self.strength * (1 / to_linear(paper) - 1)

        def curve(gain: float) -> Callable[[Pixels], Pixels]:
            return lambda v: from_linear(np.clip(to_linear(v) * gain, 0, 1))

        return Result(remap(raster, *(curve(float(g)) for g in gains)), details=found)


def _paper(raster: Raster) -> Pixels:
    """The commonest light colour: the median of the pixels around the brightest common level."""
    small = raster.scaled(600)
    grey = small.grey()
    counts = cv2.GaussianBlur(
        np.bincount(grey.ravel(), minlength=256).astype(np.float32)[None], (9, 1), 0
    )
    peak = int(np.argmax(counts[0, 128:])) + 128
    near = cv2.absdiff(grey, np.full_like(grey, peak)) <= 6
    pixels = small.pixels[near] if near.any() else small.pixels.reshape(-1, *small.pixels.shape[2:])
    return np.atleast_1d(np.median(pixels, axis=0)) / small.maximum


@stage
class Greyscale(Stage):
    """Drop the colours."""

    group: ClassVar[str] = "colour"
    stage: Literal["greyscale"] = "greyscale"

    def apply(self, raster: Raster, context: Context) -> Result:
        if not raster.is_color:
            return unchanged(raster)
        return Result(raster.with_pixels(cv2.cvtColor(raster.pixels, cv2.COLOR_RGB2GRAY)))
