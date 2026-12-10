import errno
import io
import subprocess
import sys
import weakref
from pathlib import Path
from typing import Any

import numpy as np
import pikepdf
import pytest
from core_samples import add_page
from pages import text_page
from PIL import Image
from zxanner_core import ocr, tesseract
from zxanner_core.export import (
    EmptyDocument,
    Export,
    Exporter,
    OutputSettings,
    file_stem,
    write_export,
)
from zxanner_core.maintenance import clear_derived
from zxanner_core.raster import Raster, Undecodable, decode
from zxanner_core.recipe import RecipeBook
from zxanner_core.records import Document, DocumentPage
from zxanner_core.render import Rendered
from zxanner_core.storage import Storage

needs_tesseract = pytest.mark.skipif(
    tesseract.version() is None, reason="Tesseract is not installed"
)


def jpeg(image: Image.Image) -> bytes:
    out = io.BytesIO()
    image.save(out, "JPEG", quality=80)
    return out.getvalue()


def make(
    storage: Storage, *pages: Image.Image, name: str = "Lease", recipe: str | None = None
) -> Document:
    entries = tuple(DocumentPage(page=add_page(storage, p, dpi=150).id) for p in pages)
    return storage.create_document(entries, name=name, recipe=recipe, preset="contract")


def export(storage: Storage, document: Document, **settings: object) -> Export:
    exporter = Exporter(storage, RecipeBook())
    return exporter.export(document, OutputSettings.model_validate(settings))


def codes(result: Export) -> list[str]:
    return [note.code for note in result.notes]


@pytest.mark.parametrize("format", ["pdf", "pdfa"])
def test_pdf_pages_have_the_size_of_the_paper(storage: Storage, format: str) -> None:
    document = make(storage, text_page(), text_page(lines=3))
    (file,) = export(storage, document, format=format).files
    assert (file.name, file.mime) == ("Lease.pdf", "application/pdf")
    with pikepdf.open(io.BytesIO(file.data)) as pdf:
        assert len(pdf.pages) == 2
        size = [float(v) for v in pdf.pages[0].obj.MediaBox]
        assert size[2:] == pytest.approx([595.3, 841.9], abs=0.5)
        assert str(pdf.docinfo.Title) == "Lease"
        metadata = pdf.Root.Metadata.read_raw_bytes()
        assert b"<zx:Preset>contract</zx:Preset>" in metadata
        assert b"<zx:Device>x-acme-one-" in metadata
        assert (b"<pdfaid:part>2" in metadata) == (format == "pdfa")
        assert ("/OutputIntents" in pdf.Root) == (format == "pdfa")


def test_lossless_pdf_gives_the_pixels_back(storage: Storage) -> None:
    page = text_page()
    result = export(storage, make(storage, page), compression="lossless")
    assert codes(result) == []
    again = decode(result.files[0].data, "application/pdf", (150, 150))
    assert np.array_equal(again.pixels, np.asarray(page))


def test_black_and_white_is_lossless_and_small(storage: Storage) -> None:
    document = make(storage, text_page(), recipe="document-bw")
    result = export(storage, document)
    assert "jpeg_compressed" not in codes(result)
    page = result.files[0].data
    raster = decode(page, "application/pdf", (150, 150))
    record = storage.page(document.pages[0].page)
    book = RecipeBook()
    recipe = book.get("document-bw")
    expected = Exporter(storage, book).renderer.render(record, recipe).raster
    assert np.array_equal(raster.pixels, expected.pixels)
    assert len(page) < 60_000


def test_an_untouched_jpeg_is_embedded_as_it_came(storage: Storage) -> None:
    data = jpeg(text_page())
    record = add_page(storage, text_page(), data=data, mime="image/jpeg", dpi=150)
    document = storage.create_document((DocumentPage(page=record.id),))
    result = export(storage, document)
    assert codes(result) == ["lossy_master"]
    with pikepdf.open(io.BytesIO(result.files[0].data)) as pdf:
        (image,) = pdf.pages[0].get_images().values()
        assert image.read_raw_bytes() == data
    (file,) = export(storage, document, format="jpeg").files
    with Image.open(io.BytesIO(file.data)) as one, Image.open(io.BytesIO(data)) as two:
        assert np.array_equal(np.asarray(one), np.asarray(two))
        assert b"zx:Device" in one.info["xmp"]


@pytest.mark.parametrize(
    "settings", [{"format": f} for f in ("pdf", "pdfa", "tiff", "png", "jpeg")]
)
def test_the_same_document_gives_the_same_bytes_in_another_process(
    storage: Storage, settings: dict[str, object]
) -> None:
    document = make(storage, text_page(lines=2), text_page(lines=3), recipe="document-clean")
    first = export(storage, document, **settings)
    (storage.root / "once").mkdir()
    code = (
        "import sys, hashlib; from pathlib import Path\n"
        "from zxanner_core.storage import Storage; from zxanner_core.recipe import RecipeBook\n"
        "from zxanner_core.export import Exporter, OutputSettings\n"
        "with Storage(Path(sys.argv[1])) as s:\n"
        "    o = OutputSettings.model_validate({'format': sys.argv[3]})\n"
        "    e = Exporter(s, RecipeBook()).export(s.document(sys.argv[2]), o)\n"
        "    print(*(hashlib.sha256(f.data).hexdigest() for f in e.files))\n"
    )
    arguments = [
        sys.executable,
        "-c",
        code,
        str(storage.root),
        document.id,
        str(settings["format"]),
    ]
    again = subprocess.run(arguments, capture_output=True, check=True, text=True).stdout.split()
    import hashlib

    assert again == [hashlib.sha256(f.data).hexdigest() for f in first.files]


def test_tiff_holds_all_pages(storage: Storage) -> None:
    (file,) = export(storage, make(storage, text_page(), text_page(lines=1)), format="tiff").files
    with Image.open(io.BytesIO(file.data)) as image:
        assert image.n_frames == 2  # type: ignore[attr-defined]
        assert image.info["dpi"] == pytest.approx((150, 150))
        assert np.array_equal(np.asarray(image), np.asarray(text_page()))
        assert b"zx:Preset" in image.tag_v2[700]  # type: ignore[attr-defined]


def test_images_come_one_file_a_page(storage: Storage) -> None:
    document = make(storage, text_page(), text_page(lines=1))
    files = export(storage, document, format="png").files
    assert [f.name for f in files] == ["Lease-01.png", "Lease-02.png"]
    with Image.open(io.BytesIO(files[0].data)) as image:
        assert np.array_equal(np.asarray(image), np.asarray(text_page()))
        assert "zx:Preset" in image.info["XML:com.adobe.xmp"]


def test_rotation_and_recipes_by_page(storage: Storage) -> None:
    one, two = (add_page(storage, text_page(), dpi=150).id for _ in range(2))
    entries = (DocumentPage(page=one, rotate=90), DocumentPage(page=two, recipe="document-bw"))
    document = storage.create_document(entries, name="Mixed")
    (file,) = export(storage, document, format="pdfa").files
    with pikepdf.open(io.BytesIO(file.data)) as pdf:
        first, second = ([float(v) for v in p.obj.MediaBox][2:] for p in pdf.pages)
        assert first == pytest.approx(second[::-1], abs=0.5)
        assert b"<zx:Recipe>original@1; document-bw@1</zx:Recipe>" in pdf.Root.Metadata.read_bytes()


@needs_tesseract
def test_ocr_puts_the_text_where_it_is(storage: Storage) -> None:
    document = make(storage, text_page(lines=4))
    result = export(storage, document, format="pdfa", ocr=["en"])
    assert "ocr_unavailable" not in codes(result)
    with pikepdf.open(io.BytesIO(result.files[0].data)) as pdf:
        layer = pdf.pages[0].obj.Resources.XObject.Text
        assert b" Tr" in layer.read_bytes()
        assert len(layer.read_bytes()) > 500
    cached = list((storage.root / "derived").glob("*.text.pdf"))
    assert len(cached) == 1
    assert export(storage, document, format="pdfa", ocr=["en"]) == result


@needs_tesseract
def test_reading() -> None:
    from pages import raster

    text = ocr.read_text(raster(text_page(lines=2, dpi=300), 300), ("eng",))
    assert "This agreement is made between the two parties" in text


@needs_tesseract
def test_a_language_that_is_not_there(storage: Storage) -> None:
    result = export(storage, make(storage, text_page(lines=1)), ocr=["en", "xx"])
    assert [n.detail for n in result.notes if n.code == "ocr_language_missing"] == [
        "no language data for xx"
    ]


def test_without_tesseract_the_file_is_made_and_says_so(
    storage: Storage, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tesseract, "version", lambda: None)
    result = export(storage, make(storage, text_page(lines=1)), ocr=["en"])
    assert "ocr_unavailable" in codes(result)
    assert result.files[0].data.startswith(b"%PDF")


def test_notes(storage: Storage) -> None:
    blank = Image.new("RGB", (1240, 1754), "white")
    result = export(
        storage,
        make(storage, text_page(), blank, recipe="document-clean"),
        ocr=["en"],
        format="png",
    )
    assert [
        (n.code, n.page) for n in result.notes if n.code in ("blank_page", "ocr_needs_pdf")
    ] == [
        ("blank_page", 2),
        ("ocr_needs_pdf", None),
    ]
    with pytest.raises(EmptyDocument):
        export(storage, storage.create_document())


def test_file_names() -> None:
    def stem(name: str) -> str:
        return file_stem(Document(id="x", name=name))

    assert stem("../../etc/passwd") == "etc passwd"
    assert stem('a/b: "c"?') == "a b c"
    assert stem("Umowa najmu, łódź") == "Umowa najmu, łódź"
    assert stem(" . ").startswith("scan-2")


def test_writing_never_replaces_a_file(storage: Storage, tmp_path: Path) -> None:
    result = export(storage, make(storage, text_page(lines=1)))
    out = tmp_path / "out"
    names = [write_export(result, out)[0].name for _ in range(3)]
    assert names == ["Lease.pdf", "Lease (2).pdf", "Lease (3).pdf"]
    assert sorted(p.name for p in out.iterdir()) == sorted(names)


def test_a_long_document_does_not_stay_in_memory(
    storage: Storage, monkeypatch: pytest.MonkeyPatch
) -> None:
    document = make(storage, *(text_page(lines=n) for n in range(1, 13)))
    exporter = Exporter(storage, RecipeBook())
    alive: weakref.WeakSet[Raster] = weakref.WeakSet()
    most = 0
    render = exporter.renderer.render

    def counted(*args: Any, **more: Any) -> Rendered:
        nonlocal most
        rendered = render(*args, **more)
        alive.add(rendered.raster)
        most = max(most, len(alive))
        return rendered

    monkeypatch.setattr(exporter.renderer, "render", counted)
    for format in ("pdf", "pdfa", "tiff", "png", "jpeg"):
        result = exporter.export(document, OutputSettings.model_validate({"format": format}))
        assert result.files
    assert most <= 6  # four at work, and those on their way out


@needs_tesseract
def test_pages_that_look_the_same_are_read_at_once(storage: Storage) -> None:
    blank = Image.new("RGB", (620, 877), (250, 250, 248))
    pages = []
    for number in range(8):
        blank.putpixel((number, 0), (249, 250, 248))  # alike only once they are black and white
        pages.append(blank.copy())
    document = make(storage, *pages, recipe="document-bw")
    for _ in range(3):
        clear_derived(storage)
        assert export(storage, document, ocr=["en"]).files


def test_a_folder_without_hard_links(
    storage: Storage, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refused(self: Path, target: Path) -> None:
        raise OSError(errno.ENOTSUP, "Operation not supported")

    monkeypatch.setattr(Path, "hardlink_to", refused)
    result = export(storage, make(storage, text_page(lines=1)))
    names = [write_export(result, tmp_path / "share")[0].name for _ in range(2)]
    assert names == ["Lease.pdf", "Lease (2).pdf"]
    assert sorted(p.name for p in (tmp_path / "share").iterdir()) == sorted(names)


def test_a_page_that_cannot_be_read_is_named(storage: Storage) -> None:
    broken = add_page(storage, data=b"not an image", mime="image/jpeg").id
    document = storage.create_document((DocumentPage(page=broken),))
    with pytest.raises(Undecodable, match=broken):
        export(storage, document)


def test_each_page_of_a_tiff_is_what_it_is(storage: Storage) -> None:
    one, two = (add_page(storage, text_page(), dpi=150).id for _ in range(2))
    entries = (DocumentPage(page=one), DocumentPage(page=two, recipe="document-bw"))
    (file,) = export(storage, storage.create_document(entries), format="tiff").files
    with Image.open(io.BytesIO(file.data)) as image:
        assert image.mode == "RGB"
        image.seek(1)
        assert (image.mode, image.info["compression"]) == ("1", "group4")
