"""Turns documents into files."""

from __future__ import annotations

import io
import json
import re
import struct
import zlib
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Literal

from PIL import Image
from pydantic import Field
from zxanner_device.capabilities import Model

from zxanner_core import __version__, ocr, xmp
from zxanner_core.pdf import PdfPage, jpeg_bytes, write_pdf
from zxanner_core.raster import Raster, embedded_profile, encode_png, to_pil
from zxanner_core.recipe import Recipe, RecipeBook
from zxanner_core.records import Document, DocumentPage, PageRecord
from zxanner_core.render import Rendered, Renderer
from zxanner_core.stages import Outcome
from zxanner_core.storage import Storage, StorageError
from zxanner_core.tesseract import TesseractError

TOOL: Final = f"zxanner {__version__}"
MIMES: Final = {
    "pdf": "application/pdf",
    "pdfa": "application/pdf",
    "tiff": "image/tiff",
    "png": "image/png",
    "jpeg": "image/jpeg",
}
SUFFIXES: Final = {"pdf": ".pdf", "pdfa": ".pdf", "tiff": ".tif", "png": ".png", "jpeg": ".jpg"}
WORKERS: Final = 4


class OutputSettings(Model):
    format: Literal["pdf", "pdfa", "tiff", "png", "jpeg"] = "pdf"
    ocr: tuple[str, ...] = Field(
        default=(), description="Languages to read, as pl or pol; PDF only"
    )
    compression: Literal["auto", "lossless", "jpeg"] = Field(
        default="auto",
        description="In a PDF. auto keeps black and white lossless and the rest as JPEG",
    )
    quality: int = Field(default=88, ge=1, le=100, description="Of JPEG")


class Note(Model):
    """Something about an export that the reader of the file should know. `code` is stable."""

    code: str
    detail: str
    #: Counted from 1; `None` when it is about the whole document.
    page: int | None = None


@dataclass(frozen=True)
class ExportFile:
    name: str
    mime: str
    data: bytes


@dataclass(frozen=True)
class Export:
    files: tuple[ExportFile, ...]
    notes: tuple[Note, ...]


class EmptyDocument(StorageError):
    def __init__(self, document: str) -> None:
        super().__init__("document_empty", f"{document} has no pages")


@dataclass(frozen=True)
class _Page:
    record: PageRecord
    recipe: Recipe
    rendered: Rendered
    master: bytes | None


class Exporter:
    def __init__(self, storage: Storage, recipes: RecipeBook) -> None:
        self.storage = storage
        self.recipes = recipes
        self.renderer = Renderer(storage)

    def export(self, document: Document, settings: OutputSettings) -> Export:
        if not document.pages:
            raise EmptyDocument(document.id)
        with ThreadPoolExecutor(WORKERS) as pool:
            pages = list(pool.map(lambda entry: self._page(document, entry), document.pages))
        notes: list[Note] = []
        for number, page in enumerate(pages, 1):
            notes += _page_notes(number, page)
        packet = xmp.packet(
            title=document.name,
            created=max(p.record.received for p in pages),
            tool=TOOL,
            own=_provenance(document, pages),
            archival=settings.format == "pdfa",
        )
        if settings.format in ("pdf", "pdfa"):
            data = self._pdf(document, settings, pages, packet, notes)
            return Export((self._file(document, settings, data),), tuple(notes))
        if settings.ocr:
            notes.append(Note(code="ocr_needs_pdf", detail=f"{settings.format} holds no text"))
        if settings.format == "tiff":
            data = _tiff([p.rendered.raster for p in pages], packet, notes)
            return Export((self._file(document, settings, data),), tuple(notes))
        files = []
        for number, page in enumerate(pages, 1):
            if settings.format == "png":
                data = _with_xmp_png(encode_png(page.rendered.raster), packet)
            else:
                jpeg = page.master or jpeg_bytes(page.rendered.raster, settings.quality)
                data = _with_xmp_jpeg(jpeg, packet)
            files.append(self._file(document, settings, data, number, len(pages)))
        return Export(tuple(files), tuple(notes))

    def _page(self, document: Document, entry: DocumentPage) -> _Page:
        record = self.storage.page(entry.page)
        recipe = self.recipes.get(entry.recipe if entry.recipe is not None else document.recipe)
        rendered = self.renderer.render(record, recipe, rotate=entry.rotate)
        keep = rendered.untouched and record.mime == "image/jpeg"
        return _Page(record, recipe, rendered, self.storage.master(record) if keep else None)

    def _pdf(
        self,
        document: Document,
        settings: OutputSettings,
        pages: list[_Page],
        packet: bytes,
        notes: list[Note],
    ) -> bytes:
        texts: list[bytes | None] = [None] * len(pages)
        if settings.ocr:
            texts = self._read(settings.ocr, pages, notes)
        quality = None if settings.compression == "lossless" else settings.quality
        built = [
            PdfPage(
                raster=page.rendered.raster,
                # A JPEG that nothing changed goes in as it came: compressing it twice loses twice.
                jpeg=page.master,
                quality=quality,
                text=text,
            )
            for page, text in zip(pages, texts, strict=True)
        ]
        if any(p.jpeg is None and p.quality and not p.raster.bilevel for p in built):
            notes.append(
                Note(code="jpeg_compressed", detail=f"pages compressed as JPEG at {quality}")
            )
        return write_pdf(
            built,
            xmp=packet,
            title=document.name,
            created=max(p.record.received for p in pages),
            archival=settings.format == "pdfa",
        )

    def _read(
        self, wanted: tuple[str, ...], pages: list[_Page], notes: list[Note]
    ) -> list[bytes | None]:
        found = ocr.check_languages(wanted)
        if found.reason:
            detail = (
                "Tesseract is not installed"
                if found.reason == "ocr_unavailable"
                else f"no language data for {', '.join(found.missing)}"
            )
            notes.append(Note(code=found.reason, detail=detail))
        if not found.usable:
            return [None] * len(pages)
        cache = self.storage.root / "derived"

        def read(numbered: tuple[int, _Page]) -> bytes | None:
            number, page = numbered
            try:
                return ocr.text_layer(page.rendered.raster, found.usable, cache)
            except TesseractError as error:
                notes.append(Note(code="ocr_failed", detail=str(error)[:200], page=number))
                return None

        with ThreadPoolExecutor(WORKERS) as pool:
            return list(pool.map(read, enumerate(pages, 1)))

    def _file(
        self,
        document: Document,
        settings: OutputSettings,
        data: bytes,
        number: int = 1,
        total: int = 1,
    ) -> ExportFile:
        stem = file_stem(document)
        if total > 1:
            stem += f"-{number:0{max(len(str(total)), 2)}}"
        return ExportFile(stem + SUFFIXES[settings.format], MIMES[settings.format], data)


def file_stem(document: Document) -> str:
    """The document's name as a file name, or the time it was made when it has none."""
    name = re.sub(r'[\x00-\x1f<>:"/\\|?*]+', " ", document.name)
    name = re.sub(r"\s+", " ", name).strip(" .")
    return name[:120].rstrip() or f"scan-{document.created:%Y%m%d-%H%M%S}"


def write_export(export: Export, folder: Path) -> list[Path]:
    """Writes the files, never over another. Each appears complete, since a destination may be a
    folder that another program watches."""
    folder.mkdir(parents=True, exist_ok=True)
    written = []
    for file in export.files:
        target = folder / file.name
        temporary = folder / f".{file.name}.part"
        temporary.write_bytes(file.data)
        attempt = 1
        while True:
            try:
                target.hardlink_to(temporary)  # fails, atomically, when the name is taken
                break
            except FileExistsError:
                attempt += 1
                target = folder / f"{Path(file.name).stem} ({attempt}){Path(file.name).suffix}"
        temporary.unlink()
        written.append(target)
    return written


def _page_notes(number: int, page: _Page) -> list[Note]:
    notes = []
    if page.record.lossless is False:
        detail = f"the scanner delivered {page.record.mime}, which had already lost detail"
        notes.append(Note(code="lossy_master", detail=detail, page=number))
    for report in page.rendered.reports:
        if report.outcome is Outcome.PASSED_THROUGH:
            notes.append(Note(code=report.code, detail=f"{report.stage} did nothing", page=number))
        elif report.code == "blank_page":
            notes.append(Note(code=report.code, detail="the page looks blank", page=number))
    return notes


def _provenance(document: Document, pages: list[_Page]) -> Mapping[str, str]:
    def each(values: list[str]) -> str:
        """Once when every page has the same, else in the order of the pages."""
        return values[0] if len(set(values)) == 1 else "; ".join(values)

    def settings(page: _Page) -> str:
        fields = page.record.request.model_dump(mode="json", exclude_defaults=True)
        return json.dumps(fields, sort_keys=True, separators=(",", ":"))

    return {
        "Preset": document.preset or "",
        "Recipe": each([p.recipe.reference for p in pages]),
        "RecipeHash": each([p.recipe.digest() for p in pages]),
        "Device": each([p.record.device.id for p in pages]),
        "Settings": each([settings(p) for p in pages]),
        "Master": each([p.record.sha256 for p in pages]),
    }


def _tiff(rasters: list[Raster], packet: bytes, notes: list[Note]) -> bytes:
    if any(r.maximum > 255 for r in rasters):
        notes.append(Note(code="reduced_to_8_bits", detail="TIFF is written with 8 bits a channel"))
    images: list[Image.Image] = []
    for raster in rasters:
        image = to_pil(raster)
        image.info.clear()
        images.append(image)
    bilevel = all(r.bilevel for r in rasters)
    out = io.BytesIO()
    for image, raster in zip(images, rasters, strict=True):
        profile = embedded_profile(raster)
        image.encoderinfo = {"dpi": raster.dpi} | ({"icc_profile": profile} if profile else {})
    images[0].save(
        out,
        "TIFF",
        save_all=True,
        append_images=images[1:],
        compression="group4" if bilevel else "tiff_adobe_deflate",
        dpi=rasters[0].dpi,
        tiffinfo={700: packet},
        icc_profile=embedded_profile(rasters[0]),
    )
    return out.getvalue()


def _with_xmp_png(data: bytes, packet: bytes) -> bytes:
    """Put in by hand, right after the header, so that 16-bit files get it too."""
    body = b"iTXt" + b"XML:com.adobe.xmp\0\0\0\0\0" + packet
    chunk = struct.pack(">I", len(body) - 4) + body + struct.pack(">I", zlib.crc32(body))
    end = 8 + 25  # the signature and the header chunk
    return data[:end] + chunk + data[end:]


def _with_xmp_jpeg(data: bytes, packet: bytes) -> bytes:
    """Added to the file as it is: its pixels are not compressed again."""
    body = b"http://ns.adobe.com/xap/1.0/\0" + packet
    if len(body) + 2 > 0xFFFF:
        return data
    segment = b"\xff\xe1" + struct.pack(">H", len(body) + 2) + body
    position = 2
    if data[2:4] == b"\xff\xe0":  # JFIF's own segment has to stay first
        position = 4 + struct.unpack_from(">H", data, 4)[0]
    return data[:position] + segment + data[position:]
