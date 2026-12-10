"""Stages that take out what the scan or the print put in: noise, and the dots of a halftone."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, ClassVar, Final, Literal

import cv2
import numpy as np
from pydantic import Field

from zxanner_core.raster import Pixels, Raster
from zxanner_core.stages.base import Context, Result, Stage, passed_through, stage, unchanged

# Averaging

#: Passes are compared at no more than this many pixels a side. Averaging pixels loses nothing that tells
#: where things lie, and a hundredth of a pixel there is still a fraction of one at full size.
COMPARED: Final = 2000


@dataclass(frozen=True)
class Alignment:
    """How one pass lies against the first: where each pixel of the first is found in it."""

    matrix: Pixels
    #: The largest shift anywhere, and how far parts of the page still disagree afterwards, in pixels.
    shift: float
    residual: float


class CannotAlign(Exception):
    """Two scans that are not of the same thing, or not as far as can be told."""


def align(first: Pixels, other: Pixels) -> Alignment:
    """Fits one movement, shift and slight stretch, that lays `other` over `first` as a whole.

    Both are grey, as `float32`. The fit takes every edge on the page into account at once, so it works on
    soft pictures and under noise.
    """
    height, width = first.shape
    still = np.array([[1, 0, 0], [0, 1, 0]], dtype=np.float32)
    factor = min(1.0, COMPARED / max(height, width))
    size = max(round(width * factor), 1), max(round(height * factor), 1)
    one, two = (cv2.resize(v, size, interpolation=cv2.INTER_AREA) for v in (first, other))
    one, two = (cv2.GaussianBlur(v, (0, 0), 1.5) for v in (one, two))
    if one.std() < 1 or min(size) < 32:  # nothing on it that could lie wrong
        return Alignment(still.astype(float), 0.0, 0.0)
    matrix = still.copy()
    stop = (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 60, 1e-7)
    try:
        for motion in (cv2.MOTION_TRANSLATION, cv2.MOTION_AFFINE):
            likeness, found = cv2.findTransformECC(one, two, matrix, motion, stop)
            matrix = np.asarray(found, dtype=np.float32)
    except cv2.error as error:
        raise CannotAlign("the scans do not match") from error
    if likeness < 0.5:
        raise CannotAlign("the scans show different things")
    flags = cv2.INTER_CUBIC | cv2.WARP_INVERSE_MAP
    laid = cv2.warpAffine(two, matrix, size, flags=flags, borderMode=cv2.BORDER_REPLICATE)
    residual = _disagreement(one, laid) / factor
    full = matrix.astype(float)
    full[:, 2] /= factor
    corners = np.array([[0, 0, 1], [width, 0, 1], [0, height, 1], [width, height, 1]], dtype=float)
    moved = corners @ full.T - corners[:, :2]
    return Alignment(full, float(np.linalg.norm(moved, axis=1).max()), residual)


def _disagreement(one: Pixels, two: Pixels) -> float:
    """How far parts of two images still lie apart, where there is enough on them to tell.

    A carriage that stutters shifts some rows and not others, which no one movement can undo.
    """
    across = cv2.Sobel(one, cv2.CV_32F, 1, 0, scale=1 / 8)
    down = cv2.Sobel(one, cv2.CV_32F, 0, 1, scale=1 / 8)
    apart = two - one
    size = max(min(one.shape) // 8, 24)
    shifts = []
    noise = float(np.median(np.abs(apart))) * 1.4826
    for top in range(0, one.shape[0] - size + 1, size):
        for left in range(0, one.shape[1] - size + 1, size):
            part = slice(top, top + size), slice(left, left + size)
            x, y, t = across[part].ravel(), down[part].ravel(), apart[part].ravel()
            square = np.array([[x @ x, x @ y], [x @ y, y @ y]], dtype=float)
            least = float(np.linalg.eigvalsh(square)[0])
            # How surely the shift of this part can be told at all; the blur makes neighbours alike.
            if least <= 0 or 4 * noise / np.sqrt(least) > 0.1:
                continue
            shifts.append(np.linalg.solve(square, np.array([x @ t, y @ t], dtype=float)))
    if not shifts:
        return 0.0
    return float(np.sqrt(np.mean(np.sum(np.square(shifts), axis=1))))


def move(pixels: Pixels, alignment: Alignment) -> Pixels:
    """Brings a pass over the first. One that lies right already is not touched: moving it would blur."""
    result = pixels.astype(np.float32)
    if alignment.shift < 0.03:
        return result
    height, width = pixels.shape[:2]
    return cv2.warpAffine(
        result,
        alignment.matrix.astype(np.float64),
        (width, height),
        flags=cv2.INTER_CUBIC | cv2.WARP_INVERSE_MAP,
        borderMode=cv2.BORDER_REPLICATE,
    )


def noise_between(one: Pixels, two: Pixels) -> float:
    """The noise of each of two equal images, in levels, from what differs between them.

    By the median, so that edges which do not quite meet do not pass for noise.
    """
    difference = (one - two).astype(np.float32).ravel()[::7]
    return float(np.median(np.abs(difference - np.median(difference))) * 1.4826 / np.sqrt(2))


@stage
class Average(Stage):
    """Average several scans of the same thing, which takes the noise out and nothing else."""

    group: ClassVar[str] = "noise"
    needs_detail: ClassVar[bool] = True
    stage: Literal["average"] = "average"
    pages: tuple[str, ...] = Field(
        default=(), max_length=31, description="The other scans, by their page ids"
    )
    tolerance: float = Field(
        default=0.5,
        gt=0,
        le=5,
        description="Scans that cannot be laid closer are left out, in pixels",
    )
    deep: bool = Field(
        default=False, description="Keep the finer levels that averaging makes, in 16 bits"
    )

    def apply(self, raster: Raster, context: Context) -> Result:
        if not self.pages:
            return unchanged(raster, "single_scan")
        if raster.bilevel:
            return unchanged(raster, "bilevel")
        if context.load is None:
            return passed_through(raster, "scans_unavailable")
        first = _grey(raster.pixels)
        # In two halves, whose difference tells what noise is left in their sum.
        halves = [raster.pixels.astype(np.float32), np.zeros(raster.pixels.shape, np.float32)]
        counts, shift, residual = [1, 0], 0.0, 0.0
        left_out: list[str] = []
        single = 0.0
        for page in self.pages:
            other = context.load(page)
            if (
                other.pixels.shape != raster.pixels.shape
                or other.pixels.dtype != raster.pixels.dtype
            ):
                left_out.append(page)
                continue
            try:
                alignment = align(first, _grey(other.pixels))
            except CannotAlign:
                left_out.append(page)
                continue
            if alignment.residual > self.tolerance:
                left_out.append(page)
                continue
            moved = move(other.pixels, alignment)
            single = single or noise_between(raster.pixels.astype(np.float32), moved)
            half = 1 if counts[1] < counts[0] else 0
            halves[half] += moved
            counts[half] += 1
            shift, residual = max(shift, alignment.shift), max(residual, alignment.residual)
        details: dict[str, Any] = {"scans": sum(counts), "left_out": len(left_out)}
        if counts[1] == 0:
            return passed_through(raster, "not_repeatable", **details)
        mean = (halves[0] + halves[1]) / sum(counts)
        rest = noise_between(halves[0] / counts[0], halves[1] / counts[1])
        # Of two halves of n/2 scans each; their mean has that over the square root of two.
        left = rest / np.sqrt(2)
        details |= {
            "shift_px": round(shift, 2),
            "residual_px": round(residual, 3),
            "noise_before": round(single, 3),
            "noise_after": round(float(left), 3),
            "expected": round(single / float(np.sqrt(sum(counts))), 3),
        }
        return Result(raster.with_pixels(self._levels(mean, raster)), details=details)

    def _levels(self, mean: Pixels, raster: Raster) -> Pixels:
        levels: Pixels
        if self.deep and raster.pixels.dtype == np.uint8:
            levels = np.rint(np.clip(mean * 257, 0, 65535)).astype(np.uint16)
            return levels
        levels = np.rint(np.clip(mean, 0, raster.maximum)).astype(raster.pixels.dtype)
        return levels


def _grey(pixels: Pixels) -> Pixels:
    plain: Pixels = pixels.astype(np.float32) / (257 if pixels.dtype == np.uint16 else 1)
    return cv2.cvtColor(plain, cv2.COLOR_RGB2GRAY) if plain.ndim == 3 else plain


# Descreening

#: Screens are printed from coarse newspaper to fine art; below and above nothing is looked for.
SCREEN_LPI: Final = (40, 260)


@dataclass(frozen=True)
class Screen:
    """A halftone: lines to the inch, and the angles it was found at, in degrees from 0 to 180."""

    lpi: float
    angles: tuple[float, ...]


def find_screen(raster: Raster, clarity: float = 8) -> Screen | None:
    """Looks for the regular dots of a halftone in the page's spectrum.

    Dots repeat, so they stand out as narrow peaks; pictures and text spread over it smoothly. `clarity` is
    how far a peak must rise over its surroundings.
    """
    grey = _grey(raster.pixels)
    size = 512
    if min(grey.shape) < size or raster.bilevel:
        return None
    window = np.outer(np.hanning(size), np.hanning(size)).astype(np.float32)
    total = np.zeros((size, size))
    rows = np.linspace(0, grey.shape[0] - size, min(6, grey.shape[0] // size)).astype(int)
    columns = np.linspace(0, grey.shape[1] - size, min(6, grey.shape[1] // size)).astype(int)
    for top in rows:
        for left in columns:
            tile = grey[top : top + size, left : left + size]
            spread = float(tile.std())
            if spread > 1:
                total += np.abs(np.fft.fft2((tile - tile.mean()) * window / spread))
    if not total.any():
        return None
    spectrum = np.fft.fftshift(total).astype(np.float32)
    surroundings = cv2.medianBlur(np.log(spectrum + 1e-3), 5)
    for _ in range(3):  # a median over a wider part than one call can take
        surroundings = cv2.medianBlur(surroundings, 5)
    surroundings = cv2.GaussianBlur(surroundings, (31, 31), 0)
    rise = np.exp(np.log(spectrum + 1e-3) - surroundings)
    frequency = np.fft.fftshift(np.fft.fftfreq(size))
    across, down = np.meshgrid(frequency, frequency)
    lpi = np.hypot(across, down) * np.mean(raster.dpi)
    # The rim of the spectrum folds over; half of it says everything, the other half mirrors it.
    inside = (
        (lpi >= SCREEN_LPI[0])
        & (lpi <= SCREEN_LPI[1])
        & (np.maximum(abs(across), abs(down)) < 0.47)
    )
    half = (down > 0) | ((down == 0) & (across > 0))
    # Lines of print and the edges of a page show along the axes.
    off_axis = (np.abs(across) > 2.5 / size) & (np.abs(down) > 2.5 / size)
    highest = cv2.dilate(rise, np.ones((9, 9), np.uint8)) == rise
    found = np.argwhere(inside & half & off_axis & highest & (rise > clarity))
    if len(found) < 2:  # a screen is a grid, so it has two directions at least
        return None
    strength = spectrum[found[:, 0], found[:, 1]]
    places = found[np.argsort(-strength)][:24]
    lines = lpi[places[:, 0], places[:, 1]]
    # The dots of the strongest ink. Where inks overlap, their differences make coarser patterns and their
    # sums finer ones, which are not what the print was made with.
    ground = np.abs(lines / lines[0] - 1) < 0.08
    angles = np.degrees(np.arctan2(down, across))[places[:, 0], places[:, 1]] % 180
    return Screen(
        lpi=round(float(np.mean(lines[ground])), 1),
        angles=tuple(sorted(round(float(a), 1) for a in angles[ground])),
    )


@stage
class Descreen(Stage):
    """Remove the dots of printed pictures, and the moiré they make."""

    group: ClassVar[str] = "print"
    needs_detail: ClassVar[bool] = True
    stage: Literal["descreen"] = "descreen"
    strength: float = Field(
        default=1, ge=0.3, le=2, description="Higher is smoother and keeps less detail"
    )
    clarity: float = Field(
        default=8, ge=2, le=100, description="How plainly a halftone must show to be treated"
    )

    def apply(self, raster: Raster, context: Context) -> Result:
        screen = find_screen(raster, self.clarity)
        if screen is None:
            return unchanged(raster, "no_screen")
        gain = self._filter(raster, screen)
        channels = cv2.split(raster.pixels) if raster.is_color else [raster.pixels]
        cleaned = [_through(channel, gain, raster.maximum) for channel in channels]
        pixels = cv2.merge(cleaned) if raster.is_color else cleaned[0]
        found = {"lpi": screen.lpi, "angles": list(screen.angles)}
        return Result(raster.with_pixels(pixels), details=found)

    def _filter(self, raster: Raster, screen: Screen) -> Pixels:
        """How much of each frequency stays: less and less from well below the screen's own.

        Below it lie the patterns that the inks make together, down to half of it and less. Taking out each
        of those and keeping what is between was tried, and did worse: see `bench/`, `descreen.csv`.
        """
        height, width = (
            cv2.getOptimalDFTSize(side + 2 * MARGIN) for side in raster.pixels.shape[:2]
        )
        across = np.fft.rfftfreq(width + width % 2)[None, :]
        down = np.fft.fftfreq(height)[:, None]
        half = HALF_GAIN * screen.lpi / float(np.mean(raster.dpi)) / self.strength
        gain: Pixels = np.exp(-np.log(2) * (np.hypot(across, down) / half) ** 4).astype(np.float32)
        return gain


#: Where half of a detail is left, as a share of the screen's frequency. The best of those measured.
HALF_GAIN: Final = 0.35
#: Mirrored around the page, so that what lies at one edge does not ring at the other.
MARGIN: Final = 64


def _through(channel: Pixels, gain: Pixels, maximum: int) -> Pixels:
    height, width = channel.shape
    full_height, full_width = gain.shape[0], (gain.shape[1] - 1) * 2
    padded = cv2.copyMakeBorder(
        channel.astype(np.float32),
        MARGIN,
        full_height - height - MARGIN,
        MARGIN,
        full_width - width - MARGIN,
        cv2.BORDER_REFLECT,
    )
    cleaned = np.fft.irfft2(np.fft.rfft2(padded) * gain, s=padded.shape)
    inner = cleaned[MARGIN : MARGIN + height, MARGIN : MARGIN + width]
    return np.rint(np.clip(inner, 0, maximum)).astype(channel.dtype)
