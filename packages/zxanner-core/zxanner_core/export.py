"""Turns documents into files."""

from __future__ import annotations

import io
import json
import re
import secrets
import struct
import threading
import zlib
from collections import deque
from collections.abc import Callable, Iterable, Iterator, Mapping
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Final, Literal, cast

from PIL import TiffImagePlugin
from pydantic import Field
from zxanner_device.capabilities import Model

from zxanner_core import __version__, ocr, xmp
from zxanner_core.pdf import Packed, PdfPage, jpeg_bytes, pack, write_pdf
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
#: Pages worked on at once, and how many pixels they may have together: cleaning a page takes some twenty
#: bytes for each of its pixels while it lasts.
WORKERS: Final = 4
AT_ONCE: Final = 80_000_000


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
class _Planned:
    """A page before it is rendered, which is all that the file has to say about it."""

    number: int
    entry: DocumentPage
    record: PageRecord
    recipe: Recipe


@dataclass(frozen=True)
class _Made[T]:
    part: T
    notes: tuple[Note, ...]


class Exporter:
    def __init__(self, storage: Storage, recipes: RecipeBook) -> None:
        self.storage = storage
        self.recipes = recipes
        self.renderer = Renderer(storage)

    def export(self, document: Document, settings: OutputSettings) -> Export:
        """Pages are rendered and packed a few at a time, so that a long document needs little more
        memory than the file it becomes."""
        if not document.pages:
            raise EmptyDocument(document.id)
        pages = [self._plan(document, n, entry) for n, entry in enumerate(document.pages, 1)]
        packet = xmp.packet(
            title=document.name,
            created=max(p.record.received for p in pages),
            tool=TOOL,
            own=_provenance(document, pages),
            archival=settings.format == "pdfa",
        )
        notes: list[Note] = []
        if settings.format in ("pdf", "pdfa"):
            data = self._pdf(document, settings, pages, packet, notes)
            files = [self._file(document, settings, data)]
        elif settings.format == "tiff":
            images = _in_order(self._image, pages, notes)
            files = [self._file(document, settings, _tiff(images, packet, notes))]
        else:
            total = len(pages)
            made = _in_order(lambda p: self._picture(p, settings, packet), pages, notes)
            files = [
                self._file(document, settings, data, n, total) for n, data in enumerate(made, 1)
            ]
        if settings.ocr and settings.format not in ("pdf", "pdfa"):
            notes.append(Note(code="ocr_needs_pdf", detail=f"{settings.format} holds no text"))
        return Export(tuple(files), tuple(notes))

    def _plan(self, document: Document, number: int, entry: DocumentPage) -> _Planned:
        recipe = self.recipes.get(entry.recipe if entry.recipe is not None else document.recipe)
        return _Planned(number, entry, self.storage.page(entry.page), recipe)

    def _render(self, page: _Planned) -> tuple[Rendered, bytes | None]:
        """The page, and its master if that is a JPEG which nothing has changed."""
        rendered = self.renderer.render(page.record, page.recipe, rotate=page.entry.rotate)
        keep = rendered.untouched and page.record.mime == "image/jpeg"
        return rendered, self.storage.master(page.record) if keep else None

    def _image(self, page: _Planned) -> _Made[Raster]:
        rendered, _ = self._render(page)
        return _Made(rendered.raster, _page_notes(page, rendered))

    def _picture(self, page: _Planned, settings: OutputSettings, packet: bytes) -> _Made[bytes]:
        rendered, master = self._render(page)
        if settings.format == "png":
            data = _with_xmp_png(encode_png(rendered.raster), packet)
        else:
            data = _with_xmp_jpeg(master or jpeg_bytes(rendered.raster, settings.quality), packet)
        return _Made(data, _page_notes(page, rendered))

    def _pdf(
        self,
        document: Document,
        settings: OutputSettings,
        pages: list[_Planned],
        packet: bytes,
        notes: list[Note],
    ) -> bytes:
        languages, about_text = _languages(settings.ocr)
        quality = None if settings.compression == "lossless" else settings.quality
        cache = self.storage.root / "derived"
        compressed = set[int]()

        def pack_page(page: _Planned) -> _Made[Packed]:
            rendered, master = self._render(page)
            found = _page_notes(page, rendered)
            text = None
            if languages:
                try:
                    text = ocr.text_layer(rendered.raster, languages, cache)
                except TesseractError as error:
                    detail = str(error)[:200]
                    found += (Note(code="ocr_failed", detail=detail, page=page.number),)
            # A JPEG that nothing changed goes in as it came: compressing it twice loses twice.
            packed = pack(PdfPage(rendered.raster, jpeg=master, quality=quality, text=text))
            if packed.filter == "jpeg" and master is None:
                compressed.add(page.number)
            return _Made(packed, found)

        data = write_pdf(
            _in_order(pack_page, pages, notes),
            xmp=packet,
            title=document.name,
            created=max(p.record.received for p in pages),
            archival=settings.format == "pdfa",
        )
        notes += about_text
        if compressed:
            notes.append(
                Note(code="jpeg_compressed", detail=f"pages compressed as JPEG at {quality}")
            )
        return data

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


def _in_order[T](
    make: Callable[[_Planned], _Made[T]], pages: list[_Planned], notes: list[Note]
) -> Iterator[T]:
    """Makes the pages in threads, never more ahead of whoever takes them than there are threads."""
    workers = _workers(pages)
    with ThreadPoolExecutor(workers) as pool:
        ahead: deque[Future[_Made[T]]] = deque()
        try:
            for page in pages:
                ahead.append(pool.submit(make, page))
                if len(ahead) >= workers:
                    yield _take(ahead, notes)
            while ahead:
                yield _take(ahead, notes)
        finally:
            for future in ahead:
                future.cancel()


def _workers(pages: list[_Planned]) -> int:
    largest = max((p.record.width or 0) * (p.record.height or 0) for p in pages)
    return min(max(AT_ONCE // max(largest, 1), 1), WORKERS)


def _take[T](ahead: deque[Future[_Made[T]]], notes: list[Note]) -> T:
    made = ahead.popleft().result()
    notes += made.notes
    return made.part


def _languages(wanted: tuple[str, ...]) -> tuple[tuple[str, ...], list[Note]]:
    if not wanted:
        return (), []
    found = ocr.check_languages(wanted)
    if not found.reason:
        return found.usable, []
    detail = (
        "Tesseract is not installed"
        if found.reason == "ocr_unavailable"
        else f"no language data for {', '.join(found.missing)}"
    )
    return found.usable, [Note(code=found.reason, detail=detail)]


def file_stem(document: Document) -> str:
    """The document's name as a file name, or the time it was made when it has none."""
    name = re.sub(r'[\x00-\x1f<>:"/\\|?*]+', " ", document.name)
    name = re.sub(r"\s+", " ", name).strip(" .")
    return name[:120].rstrip() or f"scan-{document.created:%Y%m%d-%H%M%S}"


#: Held while a file is put into a folder that cannot do it in one step.
_placing = threading.Lock()


def write_export(export: Export, folder: Path) -> list[Path]:
    """Writes the files, never over another. Each appears complete, since a destination may be a
    folder that another program watches."""
    folder.mkdir(parents=True, exist_ok=True)
    written = []
    for file in export.files:
        temporary = folder / f".{secrets.token_hex(4)}.part"
        try:
            temporary.write_bytes(file.data)
            target, attempt = folder / file.name, 1
            while not _place(temporary, target):
                attempt += 1
                target = folder / f"{Path(file.name).stem} ({attempt}){Path(file.name).suffix}"
        finally:
            temporary.unlink(missing_ok=True)
        written.append(target)
    return written


def _place(temporary: Path, target: Path) -> bool:
    """Gives a finished file its name, or says that the name is taken."""
    try:
        target.hardlink_to(temporary)  # fails, in one step, when there is such a file
    except FileExistsError:
        return False
    except OSError:
        # No hard links here, as on exFAT and some network shares. Looking first and renaming then is
        # two steps, between which only another program could take the name.
        with _placing:
            if target.exists():
                return False
            temporary.rename(target)
    return True


def _page_notes(page: _Planned, rendered: Rendered) -> tuple[Note, ...]:
    notes = []
    number = page.number
    if page.record.lossless is False:
        detail = f"the scanner delivered {page.record.mime}, which had already lost detail"
        notes.append(Note(code="lossy_master", detail=detail, page=number))
    for report in rendered.reports:
        if report.outcome is Outcome.PASSED_THROUGH:
            notes.append(Note(code=report.code, detail=f"{report.stage} did nothing", page=number))
        elif report.code == "blank_page":
            notes.append(Note(code=report.code, detail="the page looks blank", page=number))
    return tuple(notes)


def _provenance(document: Document, pages: list[_Planned]) -> Mapping[str, str]:
    def each(values: list[str]) -> str:
        """Once when every page has the same, else in the order of the pages."""
        return values[0] if len(set(values)) == 1 else "; ".join(values)

    def settings(page: _Planned) -> str:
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


def _tiff(rasters: Iterable[Raster], packet: bytes, notes: list[Note]) -> bytes:
    out = io.BytesIO()
    reduced = False
    # One page after the other, each with a compression and a profile of its own.
    with TiffImagePlugin.AppendingTiffWriter(out) as file:
        for number, raster in enumerate(rasters):
            reduced = reduced or raster.maximum > 255
            image = to_pil(raster)
            image.info.clear()
            image.save(
                cast(IO[bytes], file),
                "TIFF",
                compression="group4" if raster.bilevel else "tiff_adobe_deflate",
                dpi=raster.dpi,
                tiffinfo={} if number else {700: packet},
                icc_profile=embedded_profile(raster),
            )
            file.newFrame()
    if reduced:
        notes.append(Note(code="reduced_to_8_bits", detail="TIFF is written with 8 bits a channel"))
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
