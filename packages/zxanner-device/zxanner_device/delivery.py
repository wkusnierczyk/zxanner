"""Compares what a device delivered with what was asked of it.

A difference is a typed warning on the page: never an error, since the page is still the best there
is, and never silent.
"""

from __future__ import annotations

import re
from enum import StrEnum
from typing import Final

from zxanner_device.backend import DeliveredPage, PageWarning
from zxanner_device.capabilities import ColorMode, Region, Resolution
from zxanner_device.imageinfo import ImageInfo, read_info
from zxanner_device.validate import ValidatedRequest

#: A side may differ from the request by this share, or by this many pixels, whichever is more:
#: devices round to their own grid, and JPEG encoders to whole blocks.
SIZE_TOLERANCE: Final = 0.01
SIZE_TOLERANCE_PX: Final = 16


class DeliveryWarning(StrEnum):
    RESOLUTION_MISMATCH = "delivered_resolution_mismatch"
    SIZE_MISMATCH = "delivered_size_mismatch"
    COLOR_MODE_MISMATCH = "delivered_color_mode_mismatch"
    FORMAT_MISMATCH = "delivered_format_mismatch"
    UNREADABLE = "delivered_unreadable"
    SEVERAL_PAGES = "delivered_several_pages"


def deliver(
    validated: ValidatedRequest, number: int, data: bytes, mime: str = "", *, region: int = 0
) -> DeliveredPage:
    """The page as a backend hands it on: the device's bytes, untouched, with the check's result.

    `mime` is what the device called it; what the data itself says is used when they differ.
    """
    info = read_info(data)
    actual = info.mime if info else (mime or "application/octet-stream")
    return DeliveredPage(
        number=number,
        mime=actual,
        data=data,
        width=info.width if info else None,
        height=info.height if info else None,
        channels=info.channels if info else None,
        bits=info.bits if info else None,
        warnings=check(validated, info, region=region) + _check_pages(info, data),
    )


def expected_pixels(region: Region, resolution: Resolution) -> tuple[int, int]:
    return round(region.width / 25.4 * resolution.x), round(region.height / 25.4 * resolution.y)


def check(
    validated: ValidatedRequest, info: ImageInfo | None, *, region: int = 0
) -> tuple[PageWarning, ...]:
    request = validated.request
    if info is None:
        return (
            PageWarning(
                code=DeliveryWarning.UNREADABLE,
                detail="the delivered data is in no format whose header can be read",
                requested=request.format,
            ),
        )
    warnings: list[PageWarning] = []
    if info.mime != request.format:
        warnings.append(
            PageWarning(
                code=DeliveryWarning.FORMAT_MISMATCH,
                detail=f"asked for {request.format}, got {info.mime}",
                requested=request.format,
                delivered=info.mime,
            )
        )
    size = _check_size(validated, info, request.regions[region])
    if size:
        warnings.append(size)
    color = _check_color(validated, info)
    if color:
        warnings.append(color)
    return tuple(warnings)


def _check_pages(info: ImageInfo | None, data: bytes) -> tuple[PageWarning, ...]:
    """Some devices put a whole stack into one PDF, though a page was asked for."""
    if info is None or info.mime != "application/pdf":
        return ()
    pages = len(re.findall(rb"/Type\s*/Page\b", data))
    if pages < 2:  # none, where the PDF packs its objects
        return ()
    return (
        PageWarning(
            code=DeliveryWarning.SEVERAL_PAGES,
            detail=f"{pages} pages came in one PDF, which cannot be taken apart; ask for an image format",
            requested=1,
            delivered=pages,
        ),
    )


def _check_size(validated: ValidatedRequest, info: ImageInfo, region: Region) -> PageWarning | None:
    if info.width is None:  # a container such as PDF
        return None
    resolution = validated.request.resolution
    width, height = expected_pixels(region, resolution)
    # A feeder stops at the end of the sheet, so a page may be shorter than the region asked for.
    shorter_is_fine = validated.source.multi_page
    height_fits = (
        info.height is None
        or _close(info.height, height)
        or (shorter_is_fine and info.height < height)
    )
    if _close(info.width, width) and height_fits:
        return None

    delivered = _delivered_resolution(info, region)
    stated = info.dpi and Resolution(x=max(round(info.dpi[0]), 1), y=max(round(info.dpi[1]), 1))
    if shorter_is_fine and stated and stated != resolution and _close(stated.x, delivered.x):
        delivered = stated  # the height of a sheet says nothing; its width and its own word agree
    same_scale = info.height is not None and _close_ratio(info.width / width, info.height / height)
    wrong_resolution = same_scale or (stated == delivered and stated != resolution)
    if wrong_resolution:
        return PageWarning(
            code=DeliveryWarning.RESOLUTION_MISMATCH,
            detail=f"asked for {resolution} dpi, got about {delivered} dpi",
            requested=resolution.model_dump(),
            delivered=delivered.model_dump(),
        )
    return PageWarning(
        code=DeliveryWarning.SIZE_MISMATCH,
        detail=f"expected {width} x {height} pixels, got {info.width} x {info.height}",
        requested=(width, height),
        delivered=(info.width, info.height),
    )


def _delivered_resolution(info: ImageInfo, region: Region) -> Resolution:
    x = round((info.width or 0) / region.width * 25.4)
    y = round(info.height / region.height * 25.4) if info.height else x
    return Resolution(x=max(x, 1), y=max(y, 1))


def _check_color(validated: ValidatedRequest, info: ImageInfo) -> PageWarning | None:
    request = validated.request
    if info.channels is None:
        return None
    # JPEG has no 1-bit form, so black and white in it arrives as 8-bit grey.
    bits_matter = info.bits is not None and not (
        request.color is ColorMode.BW and info.mime == "image/jpeg"
    )
    if info.channels == request.color.channels and (not bits_matter or info.bits == request.bits):
        return None
    return PageWarning(
        code=DeliveryWarning.COLOR_MODE_MISMATCH,
        detail=f"asked for {request.color.value} at {request.bits} bits, "
        f"got {info.channels} channel(s) at {info.bits} bits",
        requested={"channels": request.color.channels, "bits": request.bits},
        delivered={"channels": info.channels, "bits": info.bits},
    )


def _close(actual: int, expected: int) -> bool:
    return abs(actual - expected) <= max(SIZE_TOLERANCE_PX, expected * SIZE_TOLERANCE)


def _close_ratio(one: float, other: float) -> bool:
    return abs(one - other) <= SIZE_TOLERANCE * max(one, other)
