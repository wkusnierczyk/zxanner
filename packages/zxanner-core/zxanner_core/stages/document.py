"""Stages for pages of text."""

from __future__ import annotations

from typing import ClassVar, Final, Literal

import cv2
import numpy as np
from pydantic import Field

from zxanner_core.raster import Pixels, Raster
from zxanner_core.stages.base import Context, Result, Stage, stage, unchanged


def _odd(value: float, least: int = 3) -> int:
    return max(round(value) // 2 * 2 + 1, least)


@stage
class Whiten(Stage):
    """Even out the background: shadows, folds and tinted paper become white."""

    group: ClassVar[str] = "document"
    stage: Literal["whiten"] = "whiten"
    window: float = Field(
        default=8, gt=0, le=100, description="Larger than the thickest letters, in mm"
    )
    strength: float = Field(default=1, ge=0, le=1, description="0 leaves the page as it is")

    def apply(self, raster: Raster, context: Context) -> Result:
        if raster.bilevel:
            return unchanged(raster, "bilevel")
        if self.strength == 0:
            return unchanged(raster)
        channels = cv2.split(raster.pixels) if raster.is_color else [raster.pixels]
        even = [self._even(channel, raster) for channel in channels]
        pixels = cv2.merge(even) if raster.is_color else even[0]
        return Result(raster.with_pixels(pixels))

    def _even(self, channel: Pixels, raster: Raster) -> Pixels:
        # The background changes slowly, so it is found on a small copy: closing removes the ink from
        # it, and the blur its steps.
        factor = min(1.0, 1000 / max(channel.shape))
        size = max(round(raster.width * factor), 1), max(round(raster.height * factor), 1)
        small = cv2.resize(channel, size, interpolation=cv2.INTER_AREA)
        reach = _odd(raster.px(self.window) * factor)
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (reach, reach))
        paper = cv2.morphologyEx(small, cv2.MORPH_CLOSE, kernel)
        paper = cv2.GaussianBlur(paper, (reach, reach), 0)
        paper = cv2.resize(paper, (raster.width, raster.height), interpolation=cv2.INTER_LINEAR)
        divisor = np.maximum(paper.astype(np.float32), 1)
        evened = np.minimum(channel.astype(np.float32) * raster.maximum / divisor, raster.maximum)
        mixed = channel + (evened - channel) * self.strength
        return np.rint(mixed).astype(channel.dtype)


@stage
class Binarise(Stage):
    """Turn the page into pure black and white, judging each spot by its surroundings."""

    group: ClassVar[str] = "document"
    stage: Literal["binarise"] = "binarise"
    window: float = Field(default=3, gt=0, le=50, description="The surroundings' size, in mm")
    k: float = Field(default=0.2, ge=0, le=1, description="Higher keeps less: thinner, cleaner")

    def apply(self, raster: Raster, context: Context) -> Result:
        if raster.bilevel:
            return unchanged(raster, "bilevel")
        grey = raster.grey().astype(np.float64)
        size = (_odd(raster.px(self.window)), _odd(raster.px(self.window, "y")))
        # Sauvola: the threshold lies below the local mean, the lower the flatter the surroundings.
        mean = cv2.blur(grey, size, borderType=cv2.BORDER_REFLECT)
        square = cv2.blur(grey * grey, size, borderType=cv2.BORDER_REFLECT)
        deviation = np.sqrt(np.maximum(square - mean * mean, 0))
        threshold = mean * (1 + self.k * (deviation / 128 - 1))
        pixels = np.where(grey > threshold, 255, 0).astype(np.uint8)
        return Result(Raster(pixels, raster.dpi, bilevel=True, space=raster.space))


@stage
class Despeckle(Stage):
    """Remove dust and stray dots."""

    group: ClassVar[str] = "document"
    stage: Literal["despeckle"] = "despeckle"
    size: float = Field(default=0.2, gt=0, le=5, description="Marks up to this size go, in mm")

    def apply(self, raster: Raster, context: Context) -> Result:
        grey = raster.grey()
        dark = cv2.threshold(grey, 0, 1, cv2.THRESH_BINARY_INV | cv2.THRESH_OTSU)[1]
        if not 0 < int(dark.sum()) < dark.size // 2:
            return unchanged(raster)
        _count, labels, stats, _ = cv2.connectedComponentsWithStats(dark, connectivity=8)
        extent = np.maximum(stats[:, cv2.CC_STAT_WIDTH], stats[:, cv2.CC_STAT_HEIGHT])
        small = extent <= raster.px(self.size)
        small[0] = False  # the background
        removed = int(np.count_nonzero(small))
        if not removed:
            return unchanged(raster)
        # The soft rim of a speck lies outside the threshold, so its surroundings go with it.
        spots = small[labels].astype(np.uint8)
        kept = (dark & (1 - spots)).astype(np.uint8)
        near = np.ones((3, 3), np.uint8)
        spots = cv2.subtract(cv2.dilate(spots, near), cv2.dilate(kept, near))
        around = cv2.dilate(raster.pixels, np.ones((7, 7), np.uint8))
        pixels = np.where(spots[..., None] if raster.is_color else spots, around, raster.pixels)
        result = raster.with_pixels(pixels.astype(raster.pixels.dtype), bilevel=raster.bilevel)
        return Result(result, details={"removed": removed})


#: Marks up to this size are dust. The smallest print has letters of 1.2 mm and more.
DUST_MM: Final = 0.8


def ink(raster: Raster) -> float:
    """The share of the page covered by marks, in percent. Paper tint, shadows and dust do not count.

    A hair on the glass does: rather keep an empty page than call a written one blank.
    """
    small = raster.scaled(1200)
    grey = small.grey()
    edge = max(round(small.px(4)), 1)  # the scanner's edge and the paper's
    if min(grey.shape) > 4 * edge:
        grey = grey[edge:-edge, edge:-edge]
    reach = _odd(small.px(8))
    paper = cv2.medianBlur(cv2.dilate(grey, np.ones((3, 3), np.uint8)), min(reach, 255))
    marks = (cv2.subtract(paper, grey) > 25).astype(np.uint8)
    count, _, stats, _ = cv2.connectedComponentsWithStats(marks)
    extent = np.maximum(stats[1:count, cv2.CC_STAT_WIDTH], stats[1:count, cv2.CC_STAT_HEIGHT])
    areas = stats[1:count, cv2.CC_STAT_AREA][extent > small.px(DUST_MM)]
    return float(areas.sum()) / grey.size * 100


@stage
class BlankPage(Stage):
    """Flag a page with nothing on it. It is never removed."""

    version: ClassVar[int] = 2
    group: ClassVar[str] = "pages"
    stage: Literal["blank_page"] = "blank_page"
    threshold: float = Field(
        default=0.003,
        ge=0,
        le=100,
        description="Less ink than this is blank, in percent of the page",
    )

    def apply(self, raster: Raster, context: Context) -> Result:
        found = ink(raster)
        blank = found < self.threshold
        details = {"ink": round(found, 4), "threshold": self.threshold, "blank": blank}
        return unchanged(raster, "blank_page" if blank else "", **details)
