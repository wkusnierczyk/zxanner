"""Stages that know what the device's colours mean."""

from __future__ import annotations

import io
from dataclasses import replace
from pathlib import Path
from typing import ClassVar, Literal

import numpy as np
from PIL import Image, ImageCms
from pydantic import Field

from zxanner_core.raster import Raster
from zxanner_core.stages.base import Context, Result, Stage, passed_through, stage, unchanged


@stage
class ColorProfile(Stage):
    """Correct the colours by the scanner's own profile."""

    group: ClassVar[str] = "colour"
    stage: Literal["color_profile"] = "color_profile"
    to: Literal["srgb", "display-p3"] = Field(
        default="srgb", description="display-p3 keeps stronger colours, on screens that have them"
    )

    def device_data(self, context: Context) -> list[Path]:
        if context.device_folder is None:
            return []
        return [context.device_folder / "icc" / f"{context.source}.icc"]

    def apply(self, raster: Raster, context: Context) -> Result:
        if not raster.is_color:
            return unchanged(raster, "not_color")
        if raster.space != "device":
            return unchanged(raster, "already_converted")
        path = next(iter(self.device_data(context)), None)
        if path is None or not path.is_file():
            # Never another device's: its colours would be wrong in another way.
            return passed_through(raster, "no_device_profile")
        # LittleCMS takes 8 bits here. What a 16-bit scan holds beyond that is lost, and it is said.
        deep = raster.pixels.dtype != np.uint8
        pixels = (raster.pixels >> 8).astype(np.uint8) if deep else raster.pixels
        image = ImageCms.applyTransform(
            Image.fromarray(pixels), _transform(path.read_bytes(), self.to)
        )
        assert image is not None
        result = replace(raster, pixels=np.asarray(image).copy(), space=self.to)
        return Result(result, details={"reduced_to_8_bits": True} if deep else {})


def _transform(profile: bytes, to: Literal["srgb", "display-p3"]) -> ImageCms.ImageCmsTransform:
    return ImageCms.buildTransform(
        ImageCms.ImageCmsProfile(io.BytesIO(profile)),
        ImageCms.ImageCmsProfile(io.BytesIO(space_profile(to))),
        "RGB",
        "RGB",
        renderingIntent=ImageCms.Intent.RELATIVE_COLORIMETRIC,
        # Exactly the table rather than a faster copy of it with fewer nodes.
        flags=ImageCms.Flags.NOOPTIMIZE,
    )


def space_profile(space: str) -> bytes:
    """The profile to put into a file whose colours are in this space."""
    from zxanner_core.color.icc import display_p3
    from zxanner_core.pdf import srgb_profile

    return display_p3() if space == "display-p3" else srgb_profile()
