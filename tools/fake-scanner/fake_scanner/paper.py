"""What lies on the glass or in the feeder, and what a sensor makes of it."""

from __future__ import annotations

import io
import random
import time
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache

from PIL import Image, ImageDraw, ImageFont

#: Sheets are drawn once at this resolution and scaled to what is asked for.
SHEET_DPI = 150
A4_MM = (210.0, 297.0)


@dataclass(frozen=True, eq=False)
class Sheet:
    """One sheet of paper: a colour image of its front and, if printed on, its back."""

    front: Image.Image
    back: Image.Image | None = None
    dpi: int = SHEET_DPI

    @classmethod
    def from_image(cls, image: Image.Image, dpi: int, back: Image.Image | None = None) -> Sheet:
        return cls(image.convert("RGB"), back.convert("RGB") if back else None, dpi)

    @property
    def size_mm(self) -> tuple[float, float]:
        return self.front.width / self.dpi * 25.4, self.front.height / self.dpi * 25.4


def blank_sheet(size_mm: tuple[float, float] = A4_MM) -> Sheet:
    return Sheet(_paper(size_mm))


def text_sheet(
    title: str, *, back: str | None = None, size_mm: tuple[float, float] = A4_MM
) -> Sheet:
    """A page of text with a title large enough to tell the pages of a batch apart."""
    return Sheet(_text(title, size_mm), _text(back, size_mm) if back else None)


def photo_sheet(count: int = 3, *, size_mm: tuple[float, float] = A4_MM, seed: int = 7) -> Sheet:
    """Several photos lying a little crooked on the glass, as for the photo split workflow."""
    sheet = _paper(size_mm)
    generator = random.Random(seed)
    height = sheet.height // count
    for index in range(count):
        width = int(sheet.width * 0.55)
        photo = _photo((width, int(height * 0.7)), generator)
        turned = photo.convert("RGBA").rotate(
            generator.uniform(-4, 4), expand=True, resample=Image.Resampling.BICUBIC
        )
        left = int(sheet.width * 0.1 + (index % 2) * sheet.width * 0.2)
        sheet.paste(turned, (left, int(height * index + height * 0.12)), turned)
    return Sheet(sheet)


def scan(
    image: Image.Image,
    image_dpi: int,
    region: tuple[int, int, int, int],
    resolution: tuple[int, int],
    mode: str,
    *,
    crop_to_sheet: bool,
    background: int = 255,
) -> Image.Image:
    """What a sensor reads of `region` (x, y, width, height in 1/300 inch).

    The flatbed reads its lid where there is no paper; a feeder stops at the end of the sheet.
    """
    x, y, width, height = region
    if crop_to_sheet:
        height = min(height, max(round(image.height / image_dpi * 300) - y, 1))
    size = max(round(width * resolution[0] / 300), 1), max(round(height * resolution[1] / 300), 1)
    scale = image_dpi / 300
    box = (x * scale, y * scale, (x + width) * scale, (y + height) * scale)
    # `transform` fills what lies outside the sheet, which `resize` cannot.
    horizontal, vertical = (box[2] - box[0]) / size[0], (box[3] - box[1]) / size[1]
    read = image.transform(
        size,
        Image.Transform.AFFINE,
        (horizontal, 0, box[0], 0, vertical, box[1]),
        resample=Image.Resampling.BILINEAR,
        fillcolor=(background,) * 3,
    )
    if mode == "bw":
        return read.convert("L").convert("1", dither=Image.Dither.NONE)
    return read.convert("RGB" if mode == "color" else "L")


def encode(image: Image.Image, mime: str, resolution: tuple[int, int]) -> bytes:
    """Pillow's own defaults would stamp the time into a PDF; everything here is repeatable."""
    out = io.BytesIO()
    if mime == "image/jpeg":
        (image.convert("L") if image.mode == "1" else image).save(
            out, "JPEG", quality=90, dpi=resolution
        )
    elif mime == "image/png":
        image.save(out, "PNG", dpi=resolution, compress_level=1)
    elif mime == "image/tiff":
        image.save(out, "TIFF", dpi=resolution)
    elif mime == "application/pdf":
        epoch = time.gmtime(0)
        image.save(out, "PDF", resolution=resolution[0], creationDate=epoch, modDate=epoch)
    else:
        raise ValueError(f"the fake scanner does not write {mime}")
    return out.getvalue()


def _paper(size_mm: tuple[float, float]) -> Image.Image:
    size = tuple(round(side / 25.4 * SHEET_DPI) for side in size_mm)
    return Image.new("RGB", (size[0], size[1]), (252, 252, 250))


@lru_cache(maxsize=64)
def _text(title: str, size_mm: tuple[float, float]) -> Image.Image:
    sheet = _paper(size_mm)
    draw = ImageDraw.Draw(sheet)
    margin = SHEET_DPI // 2
    draw.text((margin, margin), title, fill=(20, 20, 20), font=ImageFont.load_default(48))
    body = ImageFont.load_default(20)
    words = [
        "the",
        "quick",
        "brown",
        "fox",
        "jumps",
        "over",
        "a",
        "lazy",
        "dog",
        "while",
        "seven",
        "wizards",
        "box",
        "quietly",
    ]
    generator = random.Random(title)
    for top in range(margin + 90, sheet.height - margin, 34):
        line = " ".join(generator.choice(words) for _ in range(12))
        draw.text((margin, top), line, fill=(30, 30, 30), font=body)
    draw.rectangle(
        (margin, sheet.height - margin, margin + 60, sheet.height - margin + 20), (180, 40, 40)
    )
    return sheet


def _photo(size: tuple[int, int], generator: random.Random) -> Image.Image:
    first, second = (tuple(generator.randrange(30, 190) for _ in range(3)) for _ in range(2))
    fade = Image.linear_gradient("L").resize(size)
    photo = Image.composite(Image.new("RGB", size, first), Image.new("RGB", size, second), fade)
    draw = ImageDraw.Draw(photo)
    for _ in range(6):
        x, y = generator.randrange(size[0]), generator.randrange(size[1])
        radius = generator.randrange(8, max(size[1] // 4, 9))
        color = tuple(generator.randrange(30, 200) for _ in range(3))
        draw.ellipse((x - radius, y - radius, x + radius, y + radius), fill=color)
    return photo


#: Draws sheet number `n`, counted from 1.
type SheetMaker = Callable[[int], Sheet]


def numbered(number: int) -> Sheet:
    return text_sheet(f"Page {number}", back=f"Page {number}, back")
