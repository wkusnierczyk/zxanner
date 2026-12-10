"""Stages that move pixels."""

from __future__ import annotations

from typing import ClassVar, Literal

import numpy as np
from pydantic import Field

from zxanner_core.raster import Raster
from zxanner_core.stages.base import Context, Result, Stage, passed_through, stage, unchanged


def turn(raster: Raster, degrees: int) -> Raster:
    """Turns clockwise by a quarter, a half or three quarters. Nothing is lost."""
    if degrees % 360 == 0:
        return raster
    pixels = np.ascontiguousarray(np.rot90(raster.pixels, k=-degrees // 90))
    dpi = raster.dpi if degrees % 180 == 0 else (raster.dpi[1], raster.dpi[0])
    return Raster(pixels, dpi, bilevel=raster.bilevel, space=raster.space)


@stage
class Rotate(Stage):
    """Turn the page by quarter turns."""

    group: ClassVar[str] = "geometry"
    stage: Literal["rotate"] = "rotate"
    degrees: Literal[0, 90, 180, 270] = Field(default=90, description="Clockwise")

    def apply(self, raster: Raster, context: Context) -> Result:
        return Result(turn(raster, self.degrees)) if self.degrees else unchanged(raster)


@stage
class Crop(Stage):
    """Keep a rectangle of the page."""

    group: ClassVar[str] = "geometry"
    stage: Literal["crop"] = "crop"
    x: float = Field(default=0, ge=0, description="From the left edge, in mm")
    y: float = Field(default=0, ge=0, description="From the top edge, in mm")
    width: float = Field(default=100, gt=0, description="In mm")
    height: float = Field(default=100, gt=0, description="In mm")

    def apply(self, raster: Raster, context: Context) -> Result:
        left, top = round(raster.px(self.x)), round(raster.px(self.y, "y"))
        right = min(round(raster.px(self.x + self.width)), raster.width)
        bottom = min(round(raster.px(self.y + self.height, "y")), raster.height)
        if left >= right or top >= bottom:
            return passed_through(raster, "outside_page")
        if (left, top, right, bottom) == (0, 0, raster.width, raster.height):
            return unchanged(raster)
        pixels = np.ascontiguousarray(raster.pixels[top:bottom, left:right])
        return Result(raster.with_pixels(pixels, bilevel=raster.bilevel))
