import numpy as np
import pytest
from pages import DPI, raster, skewed, text_page
from PIL import Image, ImageDraw, ImageFont
from pydantic import ValidationError
from zxanner_core import tesseract
from zxanner_core.raster import Raster, encode_png
from zxanner_core.recipe import Recipe, RecipeBook
from zxanner_core.render import apply
from zxanner_core.stages import STAGES, Context, Outcome, Result
from zxanner_core.stages.document import ink
from zxanner_core.stages.geometry import rotate_by, skew, turn

needs_tesseract = pytest.mark.skipif(
    tesseract.version() is None, reason="Tesseract is not installed"
)


def run(name: str, page: Raster, **parameters: object) -> Result:
    return STAGES[name].model_validate({"stage": name} | parameters).apply(page, Context())


def grey(page: Raster) -> np.ndarray:
    return page.grey().astype(int)


# Geometry


@pytest.mark.parametrize("angle", [-6.0, -2.3, -0.4, 0.4, 1.7, 5.5])
def test_deskew_leaves_less_than_a_twentieth_of_a_degree(angle: float) -> None:
    result = run("deskew", raster(skewed(angle)))
    assert result.outcome is Outcome.APPLIED
    assert result.details
    assert result.details["angle"] == pytest.approx(angle, abs=0.05)
    assert abs(skew(result.raster, 7)[0]) <= 0.05


def test_deskew_leaves_what_it_should() -> None:
    assert run("deskew", raster(text_page())).outcome is Outcome.UNCHANGED
    blank = run("deskew", raster(Image.new("RGB", (600, 800), "white")))
    assert (blank.outcome, blank.code) == (Outcome.UNCHANGED, "no_lines")
    for seed in range(4):
        noise = np.random.default_rng(seed).integers(0, 255, (800, 600, 3), dtype=np.uint8)
        assert run("deskew", Raster(noise, (DPI, DPI))).code == "no_lines"
    assert skew(raster(text_page(lines=1)), 7)[1] > 20  # a single line is enough


def test_deskew_fills_with_the_paper_not_with_black() -> None:
    page = raster(skewed(3))
    turned = run("deskew", page).raster
    assert (turned.width, turned.height) == (page.width, page.height)
    corners = turned.pixels[[0, 0, -1, -1], [0, -1, 0, -1]].astype(int)
    assert np.abs(corners - (250, 250, 248)).max() <= 2


def test_auto_crop_finds_a_receipt_on_the_glass() -> None:
    glass = Image.new("RGB", (1240, 1754), (255, 255, 255))
    glass.paste(Image.new("RGB", (472, 886), (205, 205, 200)), (300, 200))  # 80 x 150 mm
    glass.putpixel((1200, 1700), (0, 0, 0))  # dust
    result = run("auto_crop", raster(glass), margin=0)
    assert result.details
    assert result.details["width_mm"] == pytest.approx(80, abs=1)
    assert result.details["height_mm"] == pytest.approx(150, abs=1)
    wider = run("auto_crop", raster(glass), margin=10).raster
    assert wider.size_mm[0] == pytest.approx(100, abs=1)


def test_auto_crop_leaves_an_empty_page_alone() -> None:
    result = run("auto_crop", raster(Image.new("RGB", (600, 800), "white")))
    assert (result.outcome, result.code) == (Outcome.UNCHANGED, "no_content")


@needs_tesseract
@pytest.mark.parametrize("degrees", [0, 90, 180, 270])
def test_auto_orient(degrees: int) -> None:
    upright = raster(text_page())
    result = run("auto_orient", turn(upright, degrees))
    assert result.outcome is (Outcome.APPLIED if degrees else Outcome.UNCHANGED)
    assert np.array_equal(result.raster.pixels, upright.pixels)


def test_auto_orient_does_not_judge_what_it_cannot_read() -> None:
    """At 100 dpi Tesseract turns upright pages over, and is sure of it."""
    result = run("auto_orient", raster(text_page(dpi=100), 100))
    expected = "resolution_too_low" if tesseract.version() else "ocr_unavailable"
    assert result.code == expected
    assert result.outcome is not Outcome.APPLIED


@needs_tesseract
def test_auto_orient_without_text() -> None:
    result = run("auto_orient", raster(Image.new("RGB", (600, 800), "white")))
    assert (result.outcome, result.code) == (Outcome.UNCHANGED, "no_text")


def test_without_tesseract_the_page_goes_through_and_says_so(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(tesseract, "version", lambda: "5.0")
    recipe = Recipe.model_validate({"stages": ["auto_orient"]})
    with_it = recipe.digest()
    monkeypatch.setattr(tesseract, "version", lambda: None)
    result = run("auto_orient", raster(text_page()))
    assert (result.outcome, result.code) == (Outcome.PASSED_THROUGH, "ocr_unavailable")
    # What was cached without Tesseract is not used once it is there.
    assert with_it != recipe.digest()


# Tone


def ramp(dtype: type = np.uint8) -> Raster:
    maximum = np.iinfo(dtype).max
    row = np.linspace(0, maximum, 256).astype(dtype)
    return Raster(np.tile(row, (4, 1)), (DPI, DPI))


def test_levels() -> None:
    out = run("levels", ramp(), black=0.2, white=0.8).raster.pixels[0]
    assert (out[:52] == 0).all()
    assert (out[204:] == 255).all()
    assert out[128] == pytest.approx(128, abs=2)
    assert run("levels", ramp()).outcome is Outcome.UNCHANGED


def test_gamma_keeps_black_and_white() -> None:
    out = run("gamma", ramp(), gamma=2).raster.pixels[0]
    assert (out[0], out[255]) == (0, 255)
    assert out[64] == pytest.approx(255 * (64 / 255) ** 0.5, abs=1)


def test_sixteen_bits_stay_sixteen_bits() -> None:
    out = run("gamma", ramp(np.uint16), gamma=1.5).raster.pixels
    assert out.dtype == np.uint16
    assert len(np.unique(out)) == 256


def test_curves_pass_through_their_points_without_overshooting() -> None:
    points = [[0, 0.1], [0.25, 0.1], [0.5, 0.8], [1, 0.9]]
    out = run("curves", ramp(), points=points).raster.pixels[0] / 255
    for x, y in points:
        assert out[round(x * 255)] == pytest.approx(y, abs=0.01)
    assert (np.diff(out) >= 0).all()
    assert out.max() <= 0.902
    for wrong in ([[0, 0]], [[0.5, 0], [0.5, 1]], [[0, 0], [1, 2]]):
        with pytest.raises(ValidationError):
            run("curves", ramp(), points=wrong)


def test_white_point_takes_the_tint_out() -> None:
    result = run("white_point", raster(text_page(paper=(240, 225, 190))))
    paper = result.raster.pixels[5, 5]
    assert paper.min() >= 253
    assert grey(result.raster).min() < 60  # the ink is still ink
    dark = run("white_point", raster(Image.new("RGB", (300, 300), (60, 50, 40))))
    assert dark.code == "no_paper"


def test_greyscale() -> None:
    assert not run("greyscale", raster(text_page())).raster.is_color
    assert run("greyscale", ramp()).outcome is Outcome.UNCHANGED


# Documents


def shaded(page: Image.Image) -> Raster:
    """With light falling off to the right by almost half, as beside a book's gutter."""
    pixels = np.asarray(page).astype(float)
    falloff = np.linspace(1, 0.55, pixels.shape[1])[None, :, None]
    return Raster((pixels * falloff).astype(np.uint8), (DPI, DPI))


def test_whiten_removes_a_shadow_and_keeps_the_text() -> None:
    page = shaded(text_page())
    out = grey(run("whiten", page).raster)
    clean = grey(raster(text_page()))
    paper = clean > 240
    assert out[paper].mean() > 250
    assert np.percentile(out[paper], 1) > 235
    assert out[clean < 40].mean() < 70


def test_binarise_copes_with_a_shadow() -> None:
    result = run("binarise", shaded(text_page()))
    assert result.raster.bilevel
    clean = grey(raster(text_page()))
    out = result.raster.pixels
    assert (out[clean < 40] == 0).mean() > 0.97
    assert (out[clean > 245] == 255).mean() > 0.995
    blank = run("binarise", raster(Image.new("RGB", (400, 400), (230, 230, 225))))
    assert (blank.raster.pixels == 255).all()


def test_despeckle_removes_dust_and_not_the_dots_on_the_i() -> None:
    page = text_page(dpi=300)
    clean = raster(page, 300)
    generator = np.random.default_rng(3)
    draw = ImageDraw.Draw(page)
    for x, y in generator.integers(20, (2400, 200), (80, 2)):
        draw.point((int(x), int(y)), fill=(0, 0, 0))
    out = run("despeckle", raster(page, 300))
    assert out.details
    assert out.details["removed"] >= 75
    assert np.abs(grey(out.raster) - grey(clean))[:250].max() < 30
    assert run("despeckle", clean).outcome is Outcome.UNCHANGED


def test_blank_pages_are_flagged_and_kept() -> None:
    generator = np.random.default_rng(5)
    noise = generator.normal(245, 3, (1754, 1240, 3)).clip(0, 255).astype(np.uint8)
    empty = Raster(noise, (DPI, DPI))
    result = run("blank_page", empty)
    assert (result.code, result.outcome) == ("blank_page", Outcome.UNCHANGED)
    assert result.raster is empty
    assert result.details
    assert result.details["blank"] is True
    one_line = run("blank_page", raster(text_page(lines=1)))
    assert one_line.code == ""
    assert ink(raster(text_page())) > ink(raster(text_page(lines=1))) > 0.03
    number = text_page(lines=0)
    ImageDraw.Draw(number).text((620, 1650), "7", (25, 25, 30), ImageFont.load_default(23))
    assert run("blank_page", raster(number)).code == ""  # a page number is something


# All of them


@pytest.mark.parametrize("name", sorted(STAGES))
@pytest.mark.parametrize("kind", ["color", "grey", "bilevel", "sixteen", "tiny"])
def test_every_stage_takes_every_kind_of_page_and_repeats_itself(name: str, kind: str) -> None:
    page = raster(skewed(1.5, dpi=75), 75)
    if kind == "grey":
        page = Raster(page.grey(), page.dpi)
    elif kind == "bilevel":
        page = run("binarise", page).raster
    elif kind == "sixteen":
        page = Raster(page.pixels.astype(np.uint16) * 257, page.dpi)
    elif kind == "tiny":
        page = Raster(np.full((2, 3, 3), 200, np.uint8), page.dpi)
    before = page.pixels.copy()
    first, second = run(name, page), run(name, page)
    assert np.array_equal(page.pixels, before), "the stage changed its input"
    assert encode_png(first.raster) == encode_png(second.raster)
    if first.raster.bilevel:
        assert set(np.unique(first.raster.pixels)) <= {0, 255}


@pytest.mark.parametrize("recipe", RecipeBook().all(), ids=lambda r: r.reference)
def test_the_recipes_that_come_with_zxanner_run(recipe: Recipe) -> None:
    result, reports = apply(recipe, raster(skewed(2)), Context())
    assert len(reports) == len(recipe.stages)
    assert result.width > 100


def test_rotate_by_is_clockwise() -> None:
    page = Raster(np.full((101, 101), 255, np.uint8), (DPI, DPI))
    page.pixels[10, 50] = 0  # above the centre
    moved = np.argwhere(rotate_by(page, 30).pixels < 200)
    assert moved[:, 1].mean() > 60  # goes to the right
