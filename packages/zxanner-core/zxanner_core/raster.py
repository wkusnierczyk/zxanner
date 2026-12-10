"""A page as pixels."""

from __future__ import annotations

import io
import warnings
from dataclasses import dataclass, replace
from typing import Any, Final, Literal, cast

import cv2
import numpy as np
import pikepdf
from numpy.typing import NDArray
from PIL import Image
from zxanner_device.imageinfo import read_info

# OpenCV's answers do not depend on its thread count, but pinning it and leaving the GPU out removes
# two things that could ever make them.
cv2.setNumThreads(4)
cv2.ocl.setUseOpenCL(False)
#: More than A3 at 1200 dpi. A small file can claim any size, and the pixels take three bytes each.
MOST_PIXELS: Final = 400_000_000
Image.MAX_IMAGE_PIXELS = MOST_PIXELS // 2  # Pillow warns from here, and refuses twice as much
warnings.filterwarnings("ignore", category=Image.DecompressionBombWarning)

type Pixels = NDArray[Any]
type ColorSpace = Literal["device", "srgb", "display-p3"]

MM_PER_INCH: Final = 25.4


class Undecodable(Exception):
    """A master that cannot be turned into pixels."""

    code: Final = "page_undecodable"


@dataclass(frozen=True, eq=False)
class Raster:
    """Rows of pixels, grey (2 dimensions) or RGB (3), in 8 or 16 bits.

    `bilevel` marks a grey image that holds nothing but black and white, to be written with 1 bit.
    """

    pixels: Pixels
    dpi: tuple[float, float]
    bilevel: bool = False
    space: ColorSpace = "device"

    @property
    def height(self) -> int:
        return int(self.pixels.shape[0])

    @property
    def width(self) -> int:
        return int(self.pixels.shape[1])

    @property
    def is_color(self) -> bool:
        return self.pixels.ndim == 3

    @property
    def maximum(self) -> int:
        """The value of white."""
        return int(np.iinfo(self.pixels.dtype).max)

    @property
    def size_mm(self) -> tuple[float, float]:
        return self.width / self.dpi[0] * MM_PER_INCH, self.height / self.dpi[1] * MM_PER_INCH

    def with_pixels(self, pixels: Pixels, *, bilevel: bool | None = None) -> Raster:
        """New pixels. They are taken for grey or colour, not bilevel, unless it is said."""
        return replace(self, pixels=pixels, bilevel=bool(bilevel))

    def grey(self) -> Pixels:
        """The luma in 8 bits, for looking at; not for output."""
        pixels = self.pixels
        if pixels.dtype != np.uint8:
            pixels = (pixels >> 8).astype(np.uint8)
        return cv2.cvtColor(pixels, cv2.COLOR_RGB2GRAY) if self.is_color else pixels

    def px(self, mm: float, axis: Literal["x", "y"] = "x") -> float:
        return mm / MM_PER_INCH * self.dpi[0 if axis == "x" else 1]

    def scaled(self, longest: int) -> Raster:
        """Made smaller so that neither side is over `longest`; never larger."""
        factor = longest / max(self.width, self.height)
        if factor >= 1:
            return self
        size = max(round(self.width * factor), 1), max(round(self.height * factor), 1)
        pixels = cv2.resize(self.pixels, size, interpolation=cv2.INTER_AREA)
        dpi = self.dpi[0] * size[0] / self.width, self.dpi[1] * size[1] / self.height
        return Raster(pixels, dpi, space=self.space)


def decode(data: bytes, mime: str, dpi: tuple[float, float]) -> Raster:
    """`dpi` is what the page was scanned at; a file's own word for it is often wrong."""
    if not data:
        raise Undecodable("nothing was delivered")
    if mime == "application/pdf":
        return _decode_pdf(data, dpi)
    info = read_info(data)
    if info:
        _check_size(info.width or 0, info.height or 0)
    pixels = _decode_image(data)
    if pixels is None:
        raise Undecodable(f"{mime} data that cannot be read")
    return _raster(pixels, dpi)


def encode_png(raster: Raster) -> bytes:
    """Lossless, with the resolution, and nothing that changes from one time to the next."""
    if raster.pixels.dtype == np.uint16:
        return _encode_png_16(raster)
    out = io.BytesIO()
    to_pil(raster).save(
        out, "PNG", dpi=raster.dpi, compress_level=4, icc_profile=embedded_profile(raster)
    )
    return out.getvalue()


def embedded_profile(raster: Raster) -> bytes | None:
    """What a file has to say about its colours. Those straight from a device have no known meaning."""
    if raster.space == "device" or not raster.is_color:
        return None
    from zxanner_core.stages.color import space_profile

    return space_profile(raster.space)


def to_pil(raster: Raster) -> Image.Image:
    pixels = raster.pixels
    if pixels.dtype == np.uint16:
        pixels = (pixels >> 8).astype(np.uint8)
    image = Image.fromarray(pixels)
    return image.convert("1", dither=Image.Dither.NONE) if raster.bilevel else image


def _check_size(width: int, height: int) -> None:
    if width * height > MOST_PIXELS:
        raise Undecodable(f"{width} x {height} pixels are more than any page has")


def _raster(pixels: Pixels, dpi: tuple[float, float]) -> Raster:
    if pixels.ndim == 3 and pixels.shape[2] == 4:
        pixels = pixels[:, :, :3]
    if pixels.ndim == 3 and pixels.shape[2] == 1:
        pixels = pixels[:, :, 0]
    pixels = np.ascontiguousarray(pixels)
    bilevel = False
    if pixels.ndim == 2 and pixels.dtype == np.uint8:
        counts = np.bincount(pixels.ravel(), minlength=256)
        bilevel = bool(counts[0] and counts[0] + counts[255] == pixels.size)
    return Raster(pixels, dpi, bilevel=bilevel)


def _decode_image(data: bytes) -> Pixels | None:
    try:
        pixels = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_UNCHANGED)
    except cv2.error:
        return None
    if pixels is not None and pixels.dtype in (np.uint8, np.uint16):
        if pixels.ndim == 3 and pixels.shape[2] >= 3:
            return pixels[:, :, 2::-1]  # OpenCV keeps blue first
        return pixels
    try:  # what OpenCV does not read, 1-bit TIFF for one
        with Image.open(io.BytesIO(data)) as image:
            return np.asarray(image.convert("L" if image.mode in ("1", "L") else "RGB"))
    except (OSError, ValueError, Image.DecompressionBombError):
        return None


def _decode_pdf(data: bytes, dpi: tuple[float, float]) -> Raster:
    try:
        with pikepdf.open(io.BytesIO(data)) as pdf:
            images = [i for page in pdf.pages for i in page.get_images().values()]
            if len(images) != 1:
                raise Undecodable(f"a PDF with {len(images)} images, not the one a scan has")
            found = pikepdf.PdfImage(cast(pikepdf.Stream, images[0]))
            _check_size(found.width, found.height)
            image = found.as_pil_image()
            pixels = np.asarray(image.convert("L" if image.mode in ("1", "L") else "RGB"))
    except (
        pikepdf.PdfError,
        pikepdf.UnsupportedImageTypeError,
        OSError,
        ValueError,
        Image.DecompressionBombError,
    ) as error:
        raise Undecodable(f"a PDF that cannot be read: {error}") from error
    return _raster(pixels, dpi)


def _encode_png_16(raster: Raster) -> bytes:
    pixels = raster.pixels[:, :, ::-1] if raster.is_color else raster.pixels
    done, data = cv2.imencode(".png", pixels, [cv2.IMWRITE_PNG_COMPRESSION, 4])
    if not done:
        raise ValueError("the page could not be written as PNG")
    return bytes(data)
