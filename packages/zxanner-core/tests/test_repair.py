import sys
from pathlib import Path

import numpy as np
import pytest
from core_samples import add_page
from pages import raster, text_page
from zxanner_core import maintenance
from zxanner_core.raster import Raster, encode_png
from zxanner_core.recipe import Recipe, RecipeBook
from zxanner_core.records import DocumentPage
from zxanner_core.render import Renderer
from zxanner_core.stages import STAGES, Context, Outcome, Result
from zxanner_core.stages.repair import align, find_screen
from zxanner_core.storage import Storage
from zxanner_core.workflows import PassesDiffer, combine

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from bench.repair_samples import NOISE, SHIFTS, inked, passes, picture, printed

PASSES = passes(8)
PATCH = (slice(-230, -30), slice(-300, -40))


def average(count: int, scans: list[Raster] | None = None, **more: object) -> Result:
    given = scans or PASSES
    names = [str(n) for n in range(1, count)]
    stage = STAGES["average"].model_validate({"stage": "average", "pages": names} | more)
    return stage.apply(given[0], Context(load=lambda name: given[int(name)]))


def noise(page: Raster) -> float:
    return float(page.pixels[PATCH].astype(float).std(axis=(0, 1)).mean()) / (page.maximum / 255)


@pytest.mark.parametrize("index", [1, 2, 4, 5])
def test_passes_are_laid_to_a_tenth_of_a_pixel(index: int) -> None:
    found = align(*(PASSES[i].grey().astype(np.float32) for i in (0, index)))
    assert found.matrix[:, 2] == pytest.approx(SHIFTS[index], abs=0.1)
    assert found.residual < 0.2


@pytest.mark.parametrize("count", [2, 4, 8])
def test_noise_goes_down_by_the_square_root(count: int) -> None:
    result = average(count)
    assert result.details
    assert result.details["scans"] == count
    assert noise(PASSES[0]) == pytest.approx(NOISE, rel=0.05)
    # A little less than the square root says: laying a pass over by a part of a pixel smooths it slightly.
    assert 0.82 < noise(result.raster) / (NOISE / count**0.5) < 1.05
    # What the report says agrees with what is measured on an even patch.
    assert result.details["noise_after"] == pytest.approx(noise(result.raster), rel=0.12)


def test_averaging_does_not_blur() -> None:
    clean = picture() * 255
    result = average(8).raster.pixels.astype(float)
    part = (slice(80, 420), slice(60, 460))  # the fine lines
    assert np.abs(result[part] - clean[part]).mean() < 2
    contrast = result[part].std() / clean[part].std()
    assert contrast == pytest.approx(1, abs=0.02)


def test_sixteen_bits_keep_what_averaging_gains() -> None:
    result = average(4, deep=True)
    assert result.raster.pixels.dtype == np.uint16
    assert 0.82 < noise(result.raster) / (NOISE / 2) < 1.05


def test_scans_that_do_not_match_are_left_out() -> None:
    stuttered = PASSES[1].pixels.copy()
    for row in range(0, 1200, 300):  # every other band of rows lies three pixels off
        stuttered[row : row + 150] = np.roll(stuttered[row : row + 150], 3, axis=1)
    other = Raster(np.rot90(PASSES[2].pixels, 2).copy(), PASSES[0].dpi)
    small = Raster(PASSES[3].pixels[:100, :100], PASSES[0].dpi)
    scans = [PASSES[0], Raster(stuttered, PASSES[0].dpi), other, small, PASSES[4]]
    result = average(5, scans)
    assert result.details
    assert (result.details["scans"], result.details["left_out"]) == (2, 3)
    alone = average(4, scans)
    assert (alone.outcome, alone.code) == (Outcome.PASSED_THROUGH, "not_repeatable")
    assert alone.raster is scans[0]


def test_an_empty_page_needs_no_laying() -> None:
    generator = np.random.default_rng(1)
    blank = [
        Raster(generator.normal(200, 3, (600, 600)).clip(0, 255).astype(np.uint8), (300, 300))
        for _ in range(4)
    ]
    result = average(4, blank)
    assert result.details
    assert result.details["shift_px"] == 0
    assert float(result.raster.pixels.std()) == pytest.approx(1.5, abs=0.15)


def test_a_document_of_passes_becomes_one_page(storage: Storage) -> None:
    pages = [add_page(storage, data=encode_png(p), dpi=300) for p in PASSES[:4]]
    entries = tuple(DocumentPage(page=p.id) for p in pages)
    document = storage.create_document(entries, recipe="photo@1")
    combined = combine(storage, RecipeBook(), document.id)
    (entry,) = combined.pages
    assert isinstance(entry.recipe, Recipe)
    assert [s.stage for s in entry.recipe.stages] == ["average", "auto_crop"]
    rendered = Renderer(storage).render(pages[0], Recipe(stages=entry.recipe.stages[:1]))
    assert rendered.reports[0].details["scans"] == 4
    small = Renderer(storage).render(pages[0], Recipe(stages=entry.recipe.stages[:1]), longest=400)
    assert small.reports == rendered.reports  # judged at full size
    # The other passes are part of the page, so nothing may take them for litter.
    assert maintenance.unused_pages(storage) == []
    with pytest.raises(maintenance.InUse):
        maintenance.delete_master(storage, pages[3].id)


def test_pages_that_are_no_passes(storage: Storage) -> None:
    one, two = add_page(storage, dpi=75), add_page(storage, dpi=150)
    for pages in ((one,), (one, two)):
        document = storage.create_document(tuple(DocumentPage(page=p.id) for p in pages))
        with pytest.raises(PassesDiffer):
            combine(storage, RecipeBook(), document.id)


@pytest.mark.parametrize("lpi", [85, 133, 175])
def test_a_screen_is_recognised_and_taken_out(lpi: float) -> None:
    clean = picture()
    page = printed(clean, lpi)
    screen = find_screen(page)
    assert screen
    assert screen.lpi == pytest.approx(lpi, abs=1.5)
    assert {15, 45, 75} <= {round(angle / 5) * 5 % 90 for angle in screen.angles}
    result = STAGES["descreen"]().apply(page, Context())  # type: ignore[call-arg]
    without = inked(clean) * 255

    def off(pixels: np.ndarray) -> float:
        return float(np.sqrt(np.mean((pixels.astype(float) - without) ** 2)))

    assert off(result.raster.pixels) < off(page.pixels) / 8


def test_what_is_not_printed_is_left_alone() -> None:
    stage = STAGES["descreen"]()  # type: ignore[call-arg]
    for page in (PASSES[0], raster(text_page(dpi=300), 300), raster(text_page(lines=0), 150)):
        result = stage.apply(page, Context())
        assert (result.outcome, result.code) == (Outcome.UNCHANGED, "no_screen")
        assert result.raster is page
