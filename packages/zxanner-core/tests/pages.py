"""Pages drawn with known flaws."""

import numpy as np
from PIL import Image, ImageDraw, ImageFont
from zxanner_core.raster import Raster

TEXT = (
    "This agreement is made between the two parties named below. "
    "Each party keeps one signed copy of it. The terms take effect on the day of the last "
    "signature and stay in force until either party ends them in writing. "
)
DPI = 150


def text_page(
    *, dpi: int = DPI, paper: tuple[int, int, int] = (250, 250, 248), lines: int = 40
) -> Image.Image:
    """An A4 page of text."""
    scale = dpi / DPI
    page = Image.new("RGB", (round(210 / 25.4 * dpi), round(297 / 25.4 * dpi)), paper)
    draw = ImageDraw.Draw(page)
    font = ImageFont.load_default(round(22 * scale))
    words = (TEXT * 30).split()
    for line in range(lines):
        text = " ".join(words[line * 11 : line * 11 + 11])
        draw.text((110 * scale, (130 + line * 36) * scale), text, fill=(25, 25, 30), font=font)
    return page


def raster(image: Image.Image, dpi: int = DPI) -> Raster:
    return Raster(np.asarray(image).copy(), (dpi, dpi))


def skewed(degrees: float, **more: int) -> Image.Image:
    """Turned clockwise."""
    page = text_page(**more)  # type: ignore[arg-type]
    return page.rotate(-degrees, resample=Image.Resampling.BICUBIC, fillcolor=(250, 250, 248))
