"""Stages that move pixels."""

from __future__ import annotations

import math
from typing import Any, ClassVar, Final, Literal

import cv2
import numpy as np
from pydantic import Field

from zxanner_core import tesseract
from zxanner_core.raster import Pixels, Raster, encode_png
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


def _border_level(grey: Pixels) -> int:
    """The level of what lies at the page's edges: the paper, or the lid behind it."""
    edge = max(min(grey.shape) // 100, 1)
    strips = (grey[:edge], grey[-edge:], grey[:, :edge], grey[:, -edge:])
    return int(np.median(np.concatenate([s.ravel() for s in strips])))


def border_color(raster: Raster) -> tuple[float, ...]:
    """The colour at the page's edges, for what a turn uncovers."""
    edge = max(min(raster.height, raster.width) // 100, 1)
    pixels = raster.pixels
    strips = (pixels[:edge], pixels[-edge:], pixels[:, :edge], pixels[:, -edge:])
    flat = np.concatenate([s.reshape(-1, 3 if raster.is_color else 1) for s in strips])
    return tuple(float(v) for v in np.median(flat, axis=0))


def rotate_by(raster: Raster, degrees: float) -> Raster:
    """Turns clockwise by any angle about the centre, keeping the page's size."""
    centre = ((raster.width - 1) / 2, (raster.height - 1) / 2)
    matrix = cv2.getRotationMatrix2D(centre, -degrees, 1.0)
    pixels = cv2.warpAffine(
        raster.pixels,
        matrix,
        (raster.width, raster.height),
        flags=cv2.INTER_NEAREST if raster.bilevel else cv2.INTER_CUBIC,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=border_color(raster),
    )
    return raster.with_pixels(pixels, bilevel=raster.bilevel)


@stage
class AutoCrop(Stage):
    """Cut the empty margins around the content."""

    group: ClassVar[str] = "geometry"
    stage: Literal["auto_crop"] = "auto_crop"
    margin: float = Field(default=5, ge=0, le=50, description="Left around the content, in mm")
    contrast: int = Field(
        default=40, ge=1, le=254, description="How much content differs from the background"
    )
    speck: float = Field(default=1, ge=0, le=10, description="Smaller marks are ignored, in mm")

    def apply(self, raster: Raster, context: Context) -> Result:
        small = raster.scaled(1600)
        grey = small.grey()
        mask = (cv2.absdiff(grey, np.full_like(grey, _border_level(grey))) > self.contrast).astype(
            np.uint8
        )
        # Marks close to each other count as one, so that a line of small print is no row of specks.
        reach = max(round(small.px(1)), 1)
        joined = cv2.dilate(mask, np.ones((2 * reach + 1, 2 * reach + 1), np.uint8))
        count, _, stats, _ = cv2.connectedComponentsWithStats(joined)
        least = small.px(self.speck) + 2 * reach
        boxes = [(x, y, x + w, y + h) for x, y, w, h, _ in stats[1:count] if max(w, h) > least]
        if not boxes:
            return unchanged(raster, "no_content")
        left, top = (min(b[i] for b in boxes) + reach for i in (0, 1))
        right, bottom = (max(b[i] for b in boxes) - reach for i in (2, 3))
        across, down = raster.width / small.width, raster.height / small.height
        margin = raster.px(self.margin), raster.px(self.margin, "y")
        x0 = max(int(left * across - margin[0]), 0)
        y0 = max(int(top * down - margin[1]), 0)
        x1 = min(int(np.ceil(right * across + margin[0])), raster.width)
        y1 = min(int(np.ceil(bottom * down + margin[1])), raster.height)
        if (x0, y0, x1, y1) == (0, 0, raster.width, raster.height):
            return unchanged(raster)
        cut = raster.with_pixels(
            np.ascontiguousarray(raster.pixels[y0:y1, x0:x1]), bilevel=raster.bilevel
        )
        per_mm = raster.px(1), raster.px(1, "y")
        return Result(
            cut,
            details={
                "x_mm": round(x0 / per_mm[0], 1),
                "y_mm": round(y0 / per_mm[1], 1),
                "width_mm": round((x1 - x0) / per_mm[0], 1),
                "height_mm": round((y1 - y0) / per_mm[1], 1),
            },
        )


def skew(raster: Raster, limit: float) -> tuple[float, float]:
    """The angle by which lines of text fall off to the right, in degrees, and how sure that is.

    Seen along the lines, rows of text and the gaps between them alternate sharply; at any other angle
    they blur into each other. The angle is where the alternation is strongest. The second value
    compares that with the typical angle: at 1 or 2 there are no lines.
    """
    grey = raster.scaled(1200).grey()
    _, ink = cv2.threshold(grey, 0, 1, cv2.THRESH_BINARY_INV | cv2.THRESH_OTSU)
    if not 0 < int(ink.sum()) < ink.size // 2:
        return 0.0, 0.0
    # What the scanner's edge leaves along the border would outweigh the text.
    edge = min(ink.shape) // 50
    ink = ink[edge:-edge, edge:-edge].astype(np.float32)
    # A turn interpolates, which softens every angle but zero; softened beforehand, all are alike.
    ink = cv2.GaussianBlur(ink, (5, 5), 0)
    height, width = ink.shape
    centre = (width / 2, height / 2)

    def sharpness(angle: float) -> float:
        matrix = cv2.getRotationMatrix2D(centre, angle, 1.0)
        rows = cv2.warpAffine(ink, matrix, (width, height), flags=cv2.INTER_LINEAR).sum(axis=1)
        return float(np.square(np.diff(rows)).sum())

    def best(angles: Pixels) -> tuple[float, float, float]:
        scores = [sharpness(float(a)) for a in angles]
        top = int(np.argmax(scores))
        return float(angles[top]), scores[top], float(np.median(scores))

    angle, score, typical = best(np.arange(-limit, limit + 0.25, 0.5))
    if score <= 0:
        return 0.0, 0.0
    for reach, step in ((0.5, 0.1), (0.1, 0.02)):
        angle, score, _ = best(np.arange(angle - reach, angle + reach + step / 2, step))
    return angle, score / typical if typical else float("inf")


@stage
class Deskew(Stage):
    """Straighten a page that was scanned at a slight angle."""

    group: ClassVar[str] = "geometry"
    stage: Literal["deskew"] = "deskew"
    max_angle: float = Field(
        default=7, gt=0, le=30, description="Larger angles are left, in degrees"
    )
    min_angle: float = Field(default=0.1, ge=0, le=5, description="Smaller angles are left")
    certainty: float = Field(
        default=5, ge=0, description="How clearly lines must show: text gives 25 or more, noise 2"
    )

    def apply(self, raster: Raster, context: Context) -> Result:
        angle, certainty = skew(raster, self.max_angle)
        found = {"angle": round(angle, 2), "certainty": round(min(certainty, 1000.0), 2)}
        if certainty < self.certainty:
            return unchanged(raster, "no_lines", **found)
        if abs(angle) < self.min_angle:
            return unchanged(raster, **found)
        if abs(angle) >= self.max_angle:
            return unchanged(raster, "angle_out_of_range", **found)
        return Result(rotate_by(raster, -angle), details=found)


#: Below this Tesseract is more often wrong than right about upright text, and sure of it: at 100 dpi it
#: turned straight pages over with a confidence of 10. Measured in `bench/`, figure `orientation_wrong`.
ORIENT_DPI: Final = 150


@stage
class AutoOrient(Stage):
    """Turn a page that lies on its side or upside down, by its text."""

    version: ClassVar[int] = 2
    group: ClassVar[str] = "geometry"
    needs_detail: ClassVar[bool] = True
    stage: Literal["auto_orient"] = "auto_orient"
    confidence: float = Field(default=3, ge=0, description="Below it the page is left as it is")

    def fingerprint(self, context: Context) -> dict[str, Any]:
        # Installing Tesseract must not leave pages as they were cached without it.
        return super().fingerprint(context) | {"#tesseract": tesseract.version()}

    def apply(self, raster: Raster, context: Context) -> Result:
        if tesseract.version() is None or "osd" not in tesseract.languages():
            return passed_through(raster, "ocr_unavailable")
        if min(raster.dpi) < ORIENT_DPI:
            return unchanged(raster, "resolution_too_low", least=ORIENT_DPI)
        small = raster.scaled(3508)  # A4 at 300 dpi; more does not help it
        grey = Raster(small.grey(), small.dpi)
        dpi = str(round(small.dpi[0]))
        try:
            answer = tesseract.run(encode_png(grey), "--psm", "0", "--dpi", dpi).decode()
        except tesseract.TesseractError:
            return unchanged(raster, "no_text")  # which it reports as a failure
        facts = dict(line.split(": ", 1) for line in answer.splitlines() if ": " in line)
        degrees = int(facts.get("Rotate", 0))
        confidence = float(facts.get("Orientation confidence", 0))
        found = {"degrees": degrees, "confidence": confidence}
        if confidence < self.confidence:
            return unchanged(raster, "uncertain", **found)
        if degrees == 0:
            return unchanged(raster, **found)
        return Result(turn(raster, degrees), details=found)


@stage
class Extract(Stage):
    """Cut out a rectangle that may lie at an angle, and straighten it."""

    group: ClassVar[str] = "geometry"
    stage: Literal["extract"] = "extract"
    x: float = Field(default=50, description="The centre, from the left edge, in mm")
    y: float = Field(default=50, description="The centre, from the top edge, in mm")
    width: float = Field(default=50, gt=0, description="In mm")
    height: float = Field(default=50, gt=0, description="In mm")
    angle: float = Field(default=0, ge=-45, le=45, description="Clockwise, in degrees")

    def apply(self, raster: Raster, context: Context) -> Result:
        centre = raster.px(self.x), raster.px(self.y, "y")
        if not (0 <= centre[0] <= raster.width and 0 <= centre[1] <= raster.height):
            return passed_through(raster, "outside_page")
        width = max(round(raster.px(self.width)), 1)
        height = max(round(raster.px(self.height, "y")), 1)
        if max(width, height) > math.hypot(raster.width, raster.height):
            return passed_through(raster, "larger_than_page")
        matrix = cv2.getRotationMatrix2D(centre, self.angle, 1.0)
        matrix[0, 2] += (width - 1) / 2 - centre[0]
        matrix[1, 2] += (height - 1) / 2 - centre[1]
        pixels = cv2.warpAffine(
            raster.pixels,
            matrix,
            (width, height),
            flags=cv2.INTER_NEAREST if raster.bilevel else cv2.INTER_CUBIC,
            borderMode=cv2.BORDER_CONSTANT,
            borderValue=border_color(raster),
        )
        return Result(raster.with_pixels(pixels, bilevel=raster.bilevel))
