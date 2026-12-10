"""Writes PDF, and PDF/A-2b, from pages of pixels.

The same pages give the same bytes: dates come from the document, the file's identifier from its
content. PDF/A is written directly rather than by converting, so it needs no Ghostscript; CI checks it
with veraPDF.
"""

from __future__ import annotations

import io
import zlib
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache
from typing import Any, Final, Literal, cast

import numpy as np
import pikepdf
from pikepdf import Array, Dictionary, Name, Operator, Pdf, Stream
from PIL import Image, ImageCms

from zxanner_core.color.icc import display_p3
from zxanner_core.raster import MM_PER_INCH, Raster, embedded_profile, to_pil

POINTS_PER_MM: Final = 72 / MM_PER_INCH


@dataclass(frozen=True)
class PdfPage:
    raster: Raster
    #: A finished JPEG to embed as it is, in place of the raster's pixels.
    jpeg: bytes | None = None
    #: The quality to compress with, or `None` to lose nothing.
    quality: int | None = None
    #: A page of invisible text to lay over the image.
    text: bytes | None = None


@lru_cache(maxsize=1)
def srgb_profile() -> bytes:
    data = bytearray(ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes())
    # The date it was made, which would change the file every second, and the checksum over it.
    data[24:36] = bytes((0x07, 0xE8, 0, 1, 0, 1, 0, 0, 0, 0, 0, 0))
    data[84:100] = bytes(16)
    return bytes(data)


@dataclass(frozen=True)
class Packed:
    """A page as it goes into the file: compressed, and without its pixels."""

    width: int
    height: int
    size_mm: tuple[float, float]
    is_color: bool
    wide: bool
    bits: int
    filter: Literal["jpeg", "fax", "flate"]
    data: bytes
    #: Of a fax: whether its black stands for white.
    inverted: bool = False
    text: bytes | None = None


def pack(page: PdfPage) -> Packed:
    raster = page.raster
    inverted = False
    bits = 8
    filter: Literal["jpeg", "fax", "flate"]
    if raster.bilevel:
        filter, bits = "fax", 1
        data, inverted = _group4(raster)
    elif page.jpeg is not None or page.quality is not None:
        filter = "jpeg"
        data = page.jpeg if page.jpeg is not None else jpeg_bytes(raster, page.quality or 0)
    else:
        filter, pixels = "flate", raster.pixels
        if pixels.dtype == np.uint16:
            bits, pixels = 16, pixels.astype(">u2")
        data = zlib.compress(pixels.tobytes(), 6)
    return Packed(
        width=raster.width,
        height=raster.height,
        size_mm=raster.size_mm,
        is_color=raster.is_color,
        wide=raster.space == "display-p3" and raster.is_color,
        bits=bits,
        filter=filter,
        data=data,
        inverted=inverted,
        text=page.text,
    )


def write_pdf(
    pages: Iterable[PdfPage | Packed], *, xmp: bytes, title: str, created: datetime, archival: bool
) -> bytes:
    with pikepdf.new() as pdf:
        for page in pages:
            _add_page(pdf, page if isinstance(page, Packed) else pack(page))
        root = pdf.Root
        root.Metadata = Stream(pdf, xmp, Type=Name.Metadata, Subtype=Name.XML)
        if archival:
            profile = Stream(pdf, srgb_profile(), N=3)
            intent = Dictionary(
                Type=Name.OutputIntent,
                S=Name.GTS_PDFA1,
                OutputConditionIdentifier=pikepdf.String("sRGB"),
                Info=pikepdf.String("sRGB IEC61966-2.1"),
                DestOutputProfile=pdf.make_indirect(profile),
            )
            root.OutputIntents = Array([intent])
        if title:
            pdf.docinfo[Name.Title] = pikepdf.String(title)
        pdf.docinfo[Name.CreationDate] = pikepdf.String(f"D:{created:%Y%m%d%H%M%S}+00'00'")
        out = io.BytesIO()
        pdf.save(out, deterministic_id=True, min_version="1.7")
        return out.getvalue()


def _add_page(pdf: Pdf, page: Packed) -> None:
    width, height = (side * POINTS_PER_MM for side in page.size_mm)
    box = Array([0, 0, round(width, 3), round(height, 3)])
    added = pdf.add_blank_page(page_size=(width, height))
    added.obj.MediaBox = box
    image = added.add_resource(pdf.make_indirect(_image(pdf, page)), Name.XObject, Name.Scan)
    content = f"q {width:.3f} 0 0 {height:.3f} 0 0 cm {image} Do Q"
    if page.text:
        with pikepdf.open(io.BytesIO(page.text)) as layer:
            form = cast(Stream, pdf.copy_foreign(layer.pages[0].as_form_xobject()))
            _drop_empty_operators(form)
            left, bottom, right, top = (float(v) for v in form.BBox)
            across, down = width / (right - left), height / (top - bottom)
        name = added.add_resource(form, Name.XObject, Name.Text)
        content += f"\nq {across:.6f} 0 0 {down:.6f} 0 0 cm {name} Do Q"
    added.obj.Contents = Stream(pdf, content.encode())


def _drop_empty_operators(form: Stream) -> None:
    """Tesseract ends its page by drawing an image that a text-only page does not have."""
    present = form.Resources.get(Name.XObject, Dictionary())
    kept = [
        instruction
        for instruction in pikepdf.parse_content_stream(form)
        if not (instruction.operator == Operator("Do") and instruction.operands[0] not in present)
    ]
    form.write(pikepdf.unparse_content_stream(kept))


def _image(pdf: Pdf, page: Packed) -> Stream:
    space: pikepdf.Object = Name.DeviceRGB if page.is_color else Name.DeviceGray
    if page.wide:
        space = Array([Name.ICCBased, pdf.make_indirect(Stream(pdf, display_p3(), N=3))])
    entries: dict[str, Any] = {
        "Type": Name.XObject,
        "Subtype": Name.Image,
        "Width": page.width,
        "Height": page.height,
        "ColorSpace": space,
        "BitsPerComponent": page.bits,
        "Filter": {
            "jpeg": Name.DCTDecode,
            "fax": Name.CCITTFaxDecode,
            "flate": Name.FlateDecode,
        }[page.filter],
    }
    if page.filter == "fax":
        entries["DecodeParms"] = Dictionary(
            K=-1, Columns=page.width, Rows=page.height, BlackIs1=page.inverted
        )
    return Stream(pdf, page.data, **entries)


def jpeg_bytes(raster: Raster, quality: int) -> bytes:
    out = io.BytesIO()
    # Full colour resolution from 90 up: below it, text in colour matters less than the size.
    sampling = 0 if quality >= 90 else 2
    to_pil(raster).save(
        out,
        "JPEG",
        quality=quality,
        subsampling=sampling,
        dpi=_whole(raster),
        optimize=True,
        icc_profile=embedded_profile(raster),
    )
    return out.getvalue()


def _whole(raster: Raster) -> tuple[int, int]:
    return round(raster.dpi[0]), round(raster.dpi[1])


def _group4(raster: Raster) -> tuple[bytes, bool]:
    """Fax compression, by far the smallest for black and white, taken out of a TIFF of one strip.

    Also says whether the fax's black stands for white, which depends on how Pillow wrote it.
    """
    out = io.BytesIO()
    to_pil(raster).save(out, "TIFF", compression="group4", tiffinfo={278: raster.height, 262: 0})
    with Image.open(out) as image:
        tags = image.tag_v2  # type: ignore[attr-defined]
        (offset,), (count,) = tags[273], tags[279]
        inverted = tags[262] == 1
    return out.getvalue()[offset : offset + count], inverted
