"""Draws a labelled reference set: pages whose flaws are known because they were put there.

The same seed gives the same pages. Real labelled scans can be measured in the same way; see
`bench/README.md`.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Final

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont
from zxanner_core.raster import Pixels, Raster
from zxanner_core.stages.geometry import turn

FONTS: Final = Path(__file__).parent / "fonts"
SEED: Final = 20261210

PASSAGES: Final = {
    "en": (
        "The tenant shall pay the rent on the first working day of each month. Payment is made by "
        "transfer to the account named in this agreement. If the rent is more than fourteen days "
        "late, the landlord may ask for interest at the statutory rate. The deposit equals two "
        "months of rent and is returned within thirty days after the tenant has moved out, less "
        "the cost of any repair beyond ordinary wear. Either party may end this agreement in "
        "writing with three months of notice. Changes to it are valid only in writing."
    ),
    "de": (
        "Der Mieter zahlt die Miete am ersten Werktag eines jeden Monats. Die Zahlung erfolgt durch "
        "Überweisung auf das in diesem Vertrag genannte Konto. Ist die Miete länger als vierzehn "
        "Tage überfällig, kann der Vermieter Zinsen in gesetzlicher Höhe verlangen. Die Kaution "
        "beträgt zwei Monatsmieten und wird binnen dreißig Tagen nach dem Auszug zurückgezahlt, "
        "abzüglich der Kosten für Reparaturen, die über die übliche Abnutzung hinausgehen. "
        "Änderungen bedürfen der Schriftform. Grüße aus Köln."
    ),
    "pl": (
        "Najemca płaci czynsz pierwszego dnia roboczego każdego miesiąca. Zapłata następuje "
        "przelewem na rachunek wskazany w niniejszej umowie. Jeżeli czynsz jest opóźniony o więcej "
        "niż czternaście dni, wynajmujący może żądać odsetek w wysokości ustawowej. Kaucja wynosi "
        "równowartość dwóch miesięcznych czynszów i podlega zwrotowi w ciągu trzydziestu dni po "
        "wyprowadzce, po potrąceniu kosztów napraw wykraczających poza zwykłe zużycie. Każda ze "
        "stron może wypowiedzieć umowę. Zażółć gęślą jaźń."
    ),
}


@dataclass(frozen=True)
class Page:
    """A page and what is true of it. Only what is being measured is set."""

    name: str
    raster: Raster
    angle: float | None = None
    blank: bool | None = None
    language: str | None = None
    text: str | None = None
    #: Clockwise, in quarter turns: how the page lies.
    turned: int | None = None


@lru_cache(maxsize=32)
def font(name: str, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(FONTS / f"{name}.ttf"), size)


def sheet(dpi: int, paper: tuple[int, int, int] = (250, 250, 247)) -> Image.Image:
    return Image.new("RGB", (round(210 / 25.4 * dpi), round(297 / 25.4 * dpi)), paper)


def write(
    page: Image.Image, text: str, dpi: int, *, points: float = 11, face: str = "DejaVuSerif",
    top: float = 30, ink: tuple[int, int, int] = (25, 25, 30),
) -> None:  # fmt: skip
    """Sets text between margins of 25 mm, starting `top` mm down."""
    draw = ImageDraw.Draw(page)
    letters = font(face, round(points / 72 * dpi))
    left, right = 25 / 25.4 * dpi, page.width - 25 / 25.4 * dpi
    y, line = top / 25.4 * dpi, ""
    for word in text.split():
        if line and draw.textlength(f"{line} {word}", letters) > right - left:
            draw.text((left, y), line, fill=ink, font=letters)
            y, line = y + points * 1.5 / 72 * dpi, word
        else:
            line = f"{line} {word}".strip()
    draw.text((left, y), line, fill=ink, font=letters)


def turned(page: Image.Image, degrees: float) -> Image.Image:
    """Clockwise, as a page lies crooked in the feeder."""
    corner = page.getpixel((2, 2))
    return page.rotate(-degrees, resample=Image.Resampling.BICUBIC, fillcolor=corner)


def sensed(
    page: Image.Image,
    dpi: int,
    generator: np.random.Generator,
    *,
    noise: float = 3,
    shade: float = 0,
) -> Raster:
    """With a sensor's noise, and light that falls off across the page by the share `shade`."""
    pixels: Pixels = np.asarray(page).astype(np.float32)
    if shade:
        pixels = (
            pixels * np.linspace(1, 1 - shade, pixels.shape[1], dtype=np.float32)[None, :, None]
        )
    if noise:
        pixels = pixels + generator.normal(0, noise, pixels.shape).astype(np.float32)
        pixels = cv2.GaussianBlur(pixels, (3, 3), 0.6)
    return Raster(np.clip(pixels, 0, 255).astype(np.uint8), (dpi, dpi))


def geometry_pages() -> Iterator[Page]:
    generator = np.random.default_rng(SEED)
    texts = list(PASSAGES.values())
    for number in range(24):
        angle = round(float(generator.uniform(-5, 5)), 2)
        page = sheet(200)
        for block in range(int(generator.integers(1, 4))):
            write(
                page,
                texts[(number + block) % 3],
                200,
                points=float(generator.uniform(8, 13)),
                top=30 + 75 * block,
            )
        raster = sensed(
            turned(page, angle), 200, generator, shade=float(generator.uniform(0, 0.15))
        )
        yield Page(f"skew-{number:02}", raster, angle=angle)


def blank_pages() -> Iterator[Page]:
    generator = np.random.default_rng(SEED + 1)
    dpi = 150
    for number in range(24):
        tint = tuple(int(v) for v in generator.integers(215, 254, 3))
        page = sheet(dpi, tint)  # type: ignore[arg-type]
        kind = ("plain", "dust", "shade", "holes", "bleed", "noisy")[number % 6]
        draw = ImageDraw.Draw(page)
        if kind == "dust":
            for x, y in generator.integers(10, 1200, (25, 2)):
                draw.ellipse((x, y, x + 1, y + 1), fill=(60, 60, 60))
        if kind == "holes":  # punched, dark through the paper's edge shadow, near the left edge
            for y in (0.365, 0.635):
                x0, y0 = 5 / 25.4 * dpi, y * page.height
                draw.ellipse((x0, y0, x0 + 5, y0 + 5), outline=tuple(v - 18 for v in tint), width=2)
        if kind == "bleed":  # the other side shining through
            other = sheet(dpi, tint)  # type: ignore[arg-type]
            write(other, PASSAGES["en"] * 3, dpi)
            other = other.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
            page = Image.blend(page, other, 0.05)
        raster = sensed(
            page, dpi, generator, noise=6 if kind == "noisy" else 3, shade=0.25 if kind == "shade" else 0
        )  # fmt: skip
        yield Page(f"blank-{number:02}-{kind}", raster, blank=True)
    for number in range(24):
        page = sheet(dpi)
        kind = ("full", "line", "number", "signature", "faint", "stamp")[number % 6]
        if kind == "full":
            write(page, PASSAGES["de"], dpi)
        elif kind == "line":
            write(page, "Continued on the next page.", dpi, top=float(generator.uniform(30, 250)))
        elif kind == "number":
            ImageDraw.Draw(page).text(
                (page.width / 2, 280 / 25.4 * dpi),
                str(number + 1),
                (25, 25, 30),
                font("DejaVuSerif", 23),
            )
        elif kind == "signature":
            t = np.linspace(0, 9, 90)
            points = np.column_stack([600 + 35 * t, 1300 + 30 * np.sin(2.3 * t) * np.cos(t)])
            ImageDraw.Draw(page).line([tuple(p) for p in points], fill=(30, 40, 120), width=3)
        elif kind == "faint":
            write(page, PASSAGES["pl"], dpi, ink=(185, 185, 185))
        else:
            ImageDraw.Draw(page).ellipse((850, 1400, 1000, 1550), outline=(170, 60, 60), width=4)
        yield Page(f"used-{number:02}-{kind}", sensed(page, dpi, generator), blank=False)


def text_pages() -> Iterator[Page]:
    generator = np.random.default_rng(SEED + 2)
    for language, text in PASSAGES.items():
        for kind in ("clean", "small", "worn"):
            worn = kind == "worn"
            page = sheet(300, (236, 228, 205) if worn else (250, 250, 247))
            write(
                page,
                text,
                300,
                points=8 if kind == "small" else 11,
                ink=(70, 65, 60) if worn else (25, 25, 30),
                face="DejaVuSans" if kind == "small" else "DejaVuSerif",
            )
            if worn:
                page = turned(page, 1.8)
            raster = sensed(page, 300, generator, noise=7 if worn else 3, shade=0.3 if worn else 0)
            yield Page(f"{language}-{kind}", raster, language=language, text=text)


def turned_pages() -> Iterator[Page]:
    """Each text lying all four ways, at the resolutions documents are scanned at."""
    generator = np.random.default_rng(SEED + 3)
    for language, text in PASSAGES.items():
        for dpi in (150, 200, 300):
            for points in (8, 11):
                page = sheet(dpi)
                write(page, text, dpi, points=points)
                upright = sensed(page, dpi, generator)
                for degrees in (0, 90, 180, 270):
                    name = f"{language}-{dpi}-{points}pt-{degrees}"
                    yield Page(name, turn(upright, degrees), turned=degrees)
