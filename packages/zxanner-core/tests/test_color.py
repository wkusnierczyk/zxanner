import io
import sys
from pathlib import Path

import numpy as np
import pytest
from core_samples import DEVICE, add_page
from PIL import Image, ImageCms
from zxanner_core.color.cgats import BadReference, patch_names, read_reference
from zxanner_core.color.icc import display_p3
from zxanner_core.color.profile import ProfileReport, delete_profile, make_profile, profiles
from zxanner_core.color.science import (
    delta_e,
    lab_to_srgb,
    lab_to_xyz,
    srgb_to_lab,
    xyz_to_lab,
)
from zxanner_core.color.target import Corners, TargetNotFound, locate, read_patches
from zxanner_core.export import Exporter, OutputSettings
from zxanner_core.raster import Raster, decode, encode_png
from zxanner_core.recipe import Recipe, RecipeBook
from zxanner_core.records import DocumentPage, PageRecord
from zxanner_core.render import Renderer
from zxanner_core.stages import STAGES, Context, Outcome
from zxanner_core.storage import NotFound, Storage

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from bench.color_target import reference_file, reference_lab, scan_of_target, sensed_color

LAB = reference_lab()
REFERENCE = reference_file(LAB)


@pytest.mark.parametrize(
    ("one", "two", "expected"),
    [  # Sharma, Wu and Dalal, "The CIEDE2000 Color-Difference Formula", table 1
        ((50, 2.6772, -79.7751), (50, 0, -82.7485), 2.0425),
        ((50, 3.1571, -77.2803), (50, 0, -82.7485), 2.8615),
        ((50, 2.8361, -74.0200), (50, 0, -82.7485), 3.4412),
        ((50, -1.3802, -84.2814), (50, 0, -82.7485), 1.0000),
        ((50, 0, 0), (50, -1, 2), 2.3669),
        ((50, 2.49, -0.001), (50, -2.49, 0.0009), 7.1792),
        ((60.2574, -34.0099, 36.2677), (60.4626, -34.1751, 39.4387), 1.2644),
        ((22.7233, 20.0904, -46.6940), (23.0331, 14.9730, -42.5619), 2.0373),
        ((2.0776, 0.0795, -1.1350), (0.9033, -0.0636, -0.5514), 0.9082),
    ],
)
def test_the_difference_between_colours(one: object, two: object, expected: float) -> None:
    assert delta_e(np.array(one), np.array(two)) == pytest.approx(expected, abs=1e-4)
    assert delta_e(np.array(two), np.array(one)) == pytest.approx(expected, abs=1e-4)


def test_spaces_go_there_and_back() -> None:
    assert np.allclose(xyz_to_lab(lab_to_xyz(LAB)), LAB)
    rgb = np.random.default_rng(0).random((50, 3))
    assert np.allclose(lab_to_srgb(srgb_to_lab(rgb)), rgb, atol=1e-6)
    assert np.allclose(srgb_to_lab(np.ones(3)), [100, 0, 0], atol=0.03)


def test_the_reference_file() -> None:
    read = read_reference(REFERENCE)
    assert len(read) == 264
    assert read["A1"] == pytest.approx(tuple(LAB[0]), abs=1e-3)
    assert read["L22"] == pytest.approx(tuple(LAB[-1]), abs=1e-3)
    xyz = lab_to_xyz(LAB) * 100
    rows = "\n".join(
        f"{n} {v[0]:.5f} {v[1]:.5f} {v[2]:.5f}" for n, v in zip(patch_names(), xyz, strict=True)
    )
    other = f"BEGIN_DATA_FORMAT\nSAMPLE_ID XYZ_X XYZ_Y XYZ_Z\nEND_DATA_FORMAT\nBEGIN_DATA\n{rows}\nEND_DATA"
    assert read_reference(other)["L22"] == pytest.approx(tuple(LAB[-1]), abs=0.01)


@pytest.mark.parametrize(
    "text", ["", "a,b,c\n1,2,3", REFERENCE.replace("LAB_L", "RGB_R"), REFERENCE.replace("A01", "Z01"), REFERENCE.replace("SAMPLE_ID", "X")]
)  # fmt: skip
def test_a_file_that_is_no_reference(text: str) -> None:
    with pytest.raises(BadReference):
        read_reference(text)


@pytest.mark.parametrize("angle", [-2.0, 0.0, 1.2, 91.0, 180.5])
def test_the_target_is_found_however_it_lies(angle: float) -> None:
    raster, corners = scan_of_target(LAB, angle=angle)
    found, likeness = locate(raster, read_reference(REFERENCE))
    assert likeness > 0.95
    off = np.linalg.norm(np.array(found.points) - corners, axis=1)
    patch = np.linalg.norm(corners[1] - corners[0]) / 22
    assert off.max() < patch * 0.1, f"a corner is {off.max():.1f} mm off"


def test_no_target_is_said_rather_than_guessed() -> None:
    reference = read_reference(REFERENCE)
    noise = np.random.default_rng(2).integers(0, 255, (900, 700, 3), dtype=np.uint8)
    for pixels in (noise, np.full((900, 700, 3), 250, np.uint8), noise[:, :, 0]):
        with pytest.raises(TargetNotFound):
            locate(Raster(pixels, (100, 100)), reference)


def test_patches_are_read_at_their_middle() -> None:
    raster, corners = scan_of_target(LAB, noise=0)
    read, uneven = read_patches(raster, Corners(points=tuple(map(tuple, corners.tolist()))))
    assert np.abs(read - sensed_color(LAB)).max() < 0.02
    assert uneven.max() < 0.02


@pytest.fixture
def scanned(storage: Storage) -> PageRecord:
    raster, _ = scan_of_target(LAB)
    return add_page(storage, data=encode_png(raster), dpi=200)


def test_a_profile_makes_the_colours_right(storage: Storage, scanned: PageRecord) -> None:
    report = make_profile(storage, scanned, REFERENCE)
    assert report.before_mean > 5
    assert report.after_mean < 1
    assert report.after_mean <= report.held_out_mean < 1.5
    # What the stage does with it, through LittleCMS, on colours that are not on the target.
    others = np.random.default_rng(3).uniform((25, -30, -30), (85, 30, 30), (400, 3))
    pixels = np.rint(sensed_color(others) * 255).astype(np.uint8).reshape(20, 20, 3)
    context = Context(storage.device_folder(DEVICE.id), "flatbed")
    result = STAGES["color_profile"]().apply(Raster(pixels, (200, 200)), context)  # type: ignore[call-arg]
    assert result.outcome is Outcome.APPLIED
    assert result.raster.space == "srgb"
    inside = ((lab_to_srgb(others) > 0.02) & (lab_to_srgb(others) < 0.98)).all(axis=1)
    seen = srgb_to_lab(result.raster.pixels.reshape(-1, 3) / 255)
    errors = delta_e(seen, others)[inside]
    assert inside.sum() > 200
    assert errors.mean() < 1.5
    uncorrected = delta_e(srgb_to_lab(pixels.reshape(-1, 3) / 255), others)[inside]
    assert errors.mean() < uncorrected.mean() / 4


def test_the_profile_is_one_that_others_can_read(storage: Storage, scanned: PageRecord) -> None:
    make_profile(storage, scanned, REFERENCE)
    data = (storage.device_folder(DEVICE.id) / "icc" / "flatbed.icc").read_bytes()
    profile = ImageCms.ImageCmsProfile(io.BytesIO(data)).profile
    assert (profile.device_class.strip(), profile.xcolor_space.strip()) == ("scnr", "RGB")
    assert profile.connection_space.strip() == "Lab"
    assert profile.profile_description == "Acme One, flatbed"
    wide = ImageCms.ImageCmsProfile(io.BytesIO(display_p3())).profile
    assert wide.profile_description == "Display P3"


def test_a_profile_is_for_its_own_device_and_source_only(
    storage: Storage, scanned: PageRecord
) -> None:
    make_profile(storage, scanned, REFERENCE)
    stage = STAGES["color_profile"]()  # type: ignore[call-arg]
    page = Raster(np.full((4, 4, 3), 90, np.uint8), (100, 100))
    for context in (
        Context(storage.device_folder(DEVICE.id), "feeder"),
        Context(storage.device_folder("another-device"), "flatbed"),
        Context(),
    ):
        result = stage.apply(page, context)
        assert (result.outcome, result.code) == (Outcome.PASSED_THROUGH, "no_device_profile")
        assert result.raster is page


def test_a_new_profile_renders_pages_anew(storage: Storage, scanned: PageRecord) -> None:
    recipe = Recipe.model_validate({"stages": ["color_profile"]})
    renderer = Renderer(storage)
    without = renderer.digest(scanned, recipe)
    make_profile(storage, scanned, REFERENCE)
    with_it = renderer.digest(scanned, recipe)
    assert without != with_it
    delete_profile(storage, DEVICE.id, "flatbed")
    assert renderer.digest(scanned, recipe) == without
    assert profiles(storage, DEVICE.id) == []
    with pytest.raises(NotFound):
        delete_profile(storage, DEVICE.id, "flatbed")


def test_every_measurement_is_kept(storage: Storage, scanned: PageRecord) -> None:
    first = make_profile(storage, scanned, REFERENCE)
    again = make_profile(storage, scanned, REFERENCE, first.corners)
    assert profiles(storage, DEVICE.id) == [again]
    assert isinstance(again, ProfileReport)
    assert again.after_mean == first.after_mean
    table = (storage.device_folder(DEVICE.id) / "measurements" / "color.csv").read_text()
    assert len(table.splitlines()) == 3


@pytest.mark.parametrize("format", ["pdfa", "tiff", "png", "jpeg"])
def test_files_say_which_colours_they_hold(
    storage: Storage, scanned: PageRecord, format: str
) -> None:
    make_profile(storage, scanned, REFERENCE)
    wide = Recipe.model_validate({"stages": [{"stage": "color_profile", "to": "display-p3"}]})
    document = storage.create_document((DocumentPage(page=scanned.id),), recipe=wide)
    settings = OutputSettings.model_validate({"format": format})
    (file,) = Exporter(storage, RecipeBook()).export(document, settings).files
    if format == "pdfa":
        assert b"/ICCBased" in file.data
        assert decode(file.data, file.mime, (200, 200)).is_color
        return
    with Image.open(io.BytesIO(file.data)) as image:
        assert image.info["icc_profile"] == display_p3()
