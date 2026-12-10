import io
import struct
import subprocess
import sys
import zlib
from pathlib import Path

import numpy as np
import pikepdf
import pytest
from core_samples import add_page
from PIL import Image
from pydantic import ValidationError
from zxanner_core.raster import Raster, Undecodable, decode, encode_png
from zxanner_core.recipe import Recipe, RecipeBook, RecipeError
from zxanner_core.records import DocumentPage
from zxanner_core.render import Renderer
from zxanner_core.stages import STAGES, Context, Outcome, catalogue
from zxanner_core.stages.geometry import Extract
from zxanner_core.storage import Storage


def recipe(*stages: dict[str, object] | str, **more: object) -> Recipe:
    return Recipe.model_validate({"name": "test", "stages": stages} | more)


def gradient(width: int = 620, height: int = 877) -> Image.Image:
    """An A4 page at 75 dpi with a different colour everywhere."""
    x = np.linspace(0, 255, width, dtype=np.uint8)[None, :].repeat(height, 0)
    y = np.linspace(0, 255, height, dtype=np.uint8)[:, None].repeat(width, 1)
    return Image.fromarray(np.dstack([x, y, 255 - x]))


def test_nothing_to_do_leaves_the_pixels_alone(storage: Storage) -> None:
    page = add_page(storage, gradient())
    rendered = Renderer(storage).render(page, recipe())
    assert rendered.untouched
    assert np.array_equal(rendered.raster.pixels, np.asarray(gradient()))


def test_crop_is_in_mm_and_rotate_is_clockwise(storage: Storage) -> None:
    page = add_page(storage, gradient())
    crop = {"stage": "crop", "x": 25.4, "y": 50.8, "width": 50.8, "height": 25.4}
    rendered = Renderer(storage).render(page, recipe(crop, {"stage": "rotate", "degrees": 90}))
    expected = np.asarray(gradient())[150:225, 75:225]
    assert np.array_equal(rendered.raster.pixels, np.rot90(expected, -1))
    assert not rendered.untouched


def test_each_stage_reports(storage: Storage) -> None:
    page = add_page(storage, gradient())
    outside = {"stage": "crop", "x": 500}
    off = {"stage": "rotate", "enabled": False}
    rendered = Renderer(storage).render(
        page, recipe(outside, off, {"stage": "rotate", "degrees": 0})
    )
    assert [(r.outcome, r.code) for r in rendered.reports] == [
        (Outcome.PASSED_THROUGH, "outside_page"),
        (Outcome.DISABLED, ""),
        (Outcome.UNCHANGED, ""),
    ]
    assert rendered.untouched


def test_the_cache_is_used_and_named_by_its_content(storage: Storage) -> None:
    page = add_page(storage, gradient())
    renderer = Renderer(storage)
    turn = {"stage": "rotate", "degrees": 180}
    first, _ = renderer.png(page, recipe(turn))
    same, _ = renderer.png(page, recipe(turn, name="other", version=7))
    with_disabled, _ = renderer.png(page, recipe(turn, {"stage": "crop", "enabled": False}))
    assert first == same == with_disabled
    others = {
        renderer.png(page, recipe())[0],
        renderer.png(page, recipe(turn), rotate=90)[0],
        renderer.png(page, recipe(turn), longest=100)[0],
        renderer.png(add_page(storage, gradient(300, 300)), recipe(turn))[0],
    }
    assert first not in others
    assert len(others) == 4
    first.write_bytes(b"cached")
    assert renderer.png(page, recipe(turn))[0].read_bytes() == b"cached"


def test_rendering_never_touches_the_master(storage: Storage) -> None:
    page = add_page(storage, gradient())
    before = storage.master(page)
    Renderer(storage).png(page, recipe("rotate"))
    assert storage.master(page) == before


def test_a_fresh_process_renders_the_same_bytes(storage: Storage) -> None:
    page = add_page(storage, gradient())
    path, _ = Renderer(storage).png(page, recipe("rotate", "crop"))
    code = (
        "import sys; from pathlib import Path\n"
        "from zxanner_core.storage import Storage; from zxanner_core.render import Renderer\n"
        "from zxanner_core.recipe import Recipe; from zxanner_core.raster import encode_png\n"
        "with Storage(Path(sys.argv[1])) as s:\n"
        "    r = Recipe.model_validate({'stages': ['rotate', 'crop']})\n"
        "    sys.stdout.buffer.write(encode_png(Renderer(s).render(s.page(sys.argv[2]), r).raster))\n"
    )
    arguments = [sys.executable, "-c", code, str(storage.root), page.id]
    again = subprocess.run(arguments, capture_output=True, check=True)
    assert again.stdout == path.read_bytes()


def test_a_proxy_shows_the_same_place(storage: Storage) -> None:
    page = add_page(storage, gradient())
    crop = recipe({"stage": "crop", "x": 50, "y": 50, "width": 100, "height": 100})
    full = Renderer(storage).render(page, crop).raster
    small = Renderer(storage).render(page, crop, longest=300).raster
    assert small.width == pytest.approx(full.width * 300 / 877, abs=1)
    centre = full.pixels[full.height // 2, full.width // 2].astype(int)
    assert np.abs(small.pixels[small.height // 2, small.width // 2] - centre).max() <= 3


@pytest.mark.parametrize("mode", ["1", "L", "RGB"])
@pytest.mark.parametrize("format", ["PNG", "TIFF", "PDF", "JPEG"])
def test_every_format_decodes(mode: str, format: str) -> None:
    if (mode, format) == ("1", "JPEG"):
        pytest.skip("JPEG has no 1-bit form")
    image = gradient(64, 48).convert(mode)
    out = io.BytesIO()
    image.save(out, format)
    mime = {"PDF": "application/pdf"}.get(format, f"image/{format.lower()}")
    raster = decode(out.getvalue(), mime, (75, 75))
    assert (raster.width, raster.height) == (64, 48)
    assert raster.is_color == (mode == "RGB")
    assert raster.bilevel == (mode == "1")
    if format != "JPEG" and not (format == "PDF" and mode != "1"):
        wanted = np.asarray(image.convert("L") if mode == "1" else image)
        assert np.array_equal(raster.pixels, wanted)


def test_sixteen_bits_survive() -> None:
    pixels = np.arange(48, dtype=np.uint16).reshape(4, 4, 3) * 1000
    again = decode(encode_png(Raster(pixels, (300, 300))), "image/png", (300, 300))
    assert np.array_equal(again.pixels, pixels)
    assert again.maximum == 65535


def test_what_cannot_be_decoded() -> None:
    with pytest.raises(Undecodable):
        decode(b"nothing", "image/png", (75, 75))
    with pytest.raises(Undecodable):
        decode(b"%PDF-nothing", "application/pdf", (75, 75))
    empty = io.BytesIO()
    pdf = pikepdf.new()
    pdf.add_blank_page()
    pdf.save(empty)
    with pytest.raises(Undecodable, match="0 images"):
        decode(empty.getvalue(), "application/pdf", (75, 75))


def test_a_recipe_with_an_unknown_stage_or_parameter() -> None:
    with pytest.raises(ValidationError, match="no stage 'sparkle'"):
        recipe("sparkle")
    with pytest.raises(ValidationError):
        recipe({"stage": "rotate", "angle": 3})


def test_a_recipe_and_a_document_come_back_from_json() -> None:
    one = recipe({"stage": "crop", "x": 5})
    assert Recipe.model_validate_json(one.model_dump_json()) == one
    entry = DocumentPage(page="p", recipe=one)
    assert DocumentPage.model_validate_json(entry.model_dump_json()) == entry


def test_the_book_keeps_every_version(tmp_path: Path) -> None:
    book = RecipeBook(tmp_path / "recipes")
    first = book.save(recipe("rotate", name="mine"))
    assert book.save(recipe("rotate", name="mine")) == first
    second = book.save(recipe("crop", name="mine"))
    assert (first.reference, second.reference) == ("mine@1", "mine@2")
    assert book.get("mine") == second
    assert book.get("mine@1") == first
    assert book.get(None).stages == book.get("original").stages == ()
    for wrong in ("mine@3", "yours", "../mine", "mine@0"):
        with pytest.raises(RecipeError):
            book.get(wrong)


def test_the_recipes_that_come_with_zxanner_load() -> None:
    assert RecipeBook().all()


def test_the_catalogue_describes_every_stage() -> None:
    described = {entry["stage"]: entry for entry in catalogue()}
    assert described.keys() == STAGES.keys()
    assert all(entry["description"] and entry["group"] for entry in described.values())
    assert described["rotate"]["parameters"]["properties"]["degrees"]["enum"] == [0, 90, 180, 270]


def test_a_page_at_another_resolution_than_asked_for_keeps_its_measure(storage: Storage) -> None:
    from zxanner_device.backend import PageWarning

    warning = PageWarning(
        code="delivered_resolution_mismatch", detail="", delivered={"x": 150, "y": 150}
    )
    page = add_page(storage, gradient()).model_copy(update={"warnings": (warning,)})
    inch = recipe({"stage": "crop", "width": 25.4, "height": 25.4})
    assert Renderer(storage).render(page, inch).raster.width == 150


def test_a_preview_agrees_with_the_export_on_what_takes_detail(
    storage: Storage, monkeypatch: pytest.MonkeyPatch
) -> None:
    from zxanner_core import tesseract
    from zxanner_core.stages.geometry import ORIENT_DPI

    seen: list[int] = []

    def answer(image: bytes, *_: str) -> bytes:
        with Image.open(io.BytesIO(image)) as opened:
            seen.append(opened.width)
        return b"Rotate: 180\nOrientation confidence: 9\n"

    monkeypatch.setattr(tesseract, "version", lambda: "5")
    monkeypatch.setattr(tesseract, "languages", lambda: frozenset({"osd"}))
    monkeypatch.setattr(tesseract, "run", answer)
    page = add_page(storage, gradient(1240, 1754), dpi=ORIENT_DPI)
    renderer = Renderer(storage)

    def look(gamma: float, **crop: object) -> tuple[list[str], int]:
        first = {"stage": "crop", "enabled": False} | crop
        stages = (first, "auto_orient", {"stage": "gamma", "gamma": gamma})
        rendered = renderer.render(page, recipe(*stages), longest=400)
        return [r.outcome.value for r in rendered.reports], max(rendered.raster.pixels.shape)

    assert look(2) == (["disabled", "applied", "applied"], 400)
    assert seen == [1240], "the orientation was judged on the reduced page"
    assert look(3) == (["disabled", "applied", "applied"], 400)
    assert look(1) == (["disabled", "applied", "unchanged"], 400)
    assert seen == [1240], "the same beginning was made twice"
    assert look(1, enabled=True, width=50, height=50)[0] == ["applied", "applied", "unchanged"]
    assert len(seen) == 2


def test_a_small_file_cannot_claim_any_size() -> None:
    def png(width: int, height: int) -> bytes:
        def chunk(name: bytes, body: bytes) -> bytes:
            crc = struct.pack(">I", zlib.crc32(name + body))
            return struct.pack(">I", len(body)) + name + body + crc

        header = struct.pack(">IIBBBBB", width, height, 1, 0, 0, 0, 0)
        rows = zlib.compress(bytes(((width + 7) // 8 + 1) * height), 9)
        return (
            b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", header)
            + chunk(b"IDAT", rows)
            + chunk(b"IEND", b"")
        )

    with pytest.raises(Undecodable, match="more than any page"):
        decode(png(32000, 32000), "image/png", (300, 300))
    assert decode(png(9921, 14031), "image/png", (1200, 1200)).width == 9921  # A4 at 1200 dpi


@pytest.mark.parametrize("mime", ["image/jpeg", "image/png", "application/pdf", ""])
@pytest.mark.parametrize("data", [b"", b"x", b"\xff\xd8\xff\xd9", b"%PDF-1.4"])
def test_what_is_no_image_is_undecodable(data: bytes, mime: str) -> None:
    with pytest.raises(Undecodable):
        decode(data, mime, (300, 300))


def test_a_cut_out_is_no_larger_than_the_page(storage: Storage) -> None:
    raster = Raster(np.zeros((300, 200), np.uint8), (100, 100))
    stage = Extract(x=25, y=38, width=5000, height=5000)
    result = stage.apply(raster, Context())
    assert (result.code, result.raster) == ("larger_than_page", raster)
