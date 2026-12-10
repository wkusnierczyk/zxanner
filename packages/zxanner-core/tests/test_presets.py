from pathlib import Path

import pytest
from core_samples import DEVICE, capabilities
from fake_scanner import load_fixture
from pydantic import ValidationError
from zxanner_core.preset import (
    Preset,
    PresetBook,
    PresetError,
    Resolved,
    Unresolvable,
    names,
    resolve,
)
from zxanner_core.recipe import RecipeBook
from zxanner_device.backend import DeviceDescriptor
from zxanner_device.capabilities import Capabilities, Format, Resolution
from zxanner_device.options import NumberOption
from zxanner_device.validate import ValidatedRequest, validate


def synthetic(name: str) -> Capabilities:
    """The capabilities of a synthetic device, mapped by its backend, found as a plugin."""
    from importlib import import_module

    xml, mapping = (import_module(f"zxanner_escl.{m}") for m in ("xml", "mapping"))
    found: Capabilities = mapping.to_capabilities(
        xml.parse_capabilities(load_fixture(f"synthetic/{name}").read("capabilities.xml"))
    )
    return found


ADF, DUPLEX, JPEG = (synthetic(n) for n in ("flatbed-adf", "duplex-adf", "flatbed-jpeg-only"))
BOOK = PresetBook()


def preset(**intent: object) -> Preset:
    fields: dict[str, object] = {
        "source": ["feeder", "flatbed"],
        "color": "grey",
        "resolution": {"target": 300, "tolerance": [200, 400]},
    }
    return Preset.model_validate({"name": "test", "intent": fields | intent})


@pytest.mark.parametrize(
    ("name", "caps", "expected"),
    [
        ("contract", ADF, ("feeder", "grey", 300, "image/png", "manual_duplex")),
        ("contract", DUPLEX, ("feeder_duplex", "grey", 300, "image/png", "duplex")),
        ("contract", JPEG, None),  # no grey
        ("receipt", ADF, ("flatbed", "grey", 300, "image/png", "scan")),
        ("receipt", DUPLEX, None),  # no flatbed
        ("receipt", JPEG, None),
        ("photo-archive", ADF, ("flatbed", "color", 600, "image/png", "scan")),
        ("photo-archive", DUPLEX, None),
        ("photo-archive", JPEG, ("flatbed", "color", 300, "image/jpeg", "scan")),
        ("quick-preview", ADF, ("flatbed", "color", 75, "image/jpeg", "scan")),
        ("quick-preview", DUPLEX, None),
        ("quick-preview", JPEG, ("flatbed", "color", 75, "image/jpeg", "scan")),
    ],
)
def test_each_built_in_preset_on_each_kind_of_device(
    name: str, caps: Capabilities, expected: tuple[object, ...] | None
) -> None:
    result = resolve(BOOK.get(name), caps)
    assert result.reasons
    if expected is None:
        assert isinstance(result, Unresolvable)
        assert isinstance(validate(result.closest, caps), ValidatedRequest)
        return
    assert isinstance(result, Resolved)
    r = result.request
    assert (r.source, r.color, r.resolution.x, r.format, result.workflow) == expected
    assert isinstance(validate(r, caps), ValidatedRequest)


def test_the_closest_candidate_stays_near_the_intent() -> None:
    result = resolve(BOOK.get("contract"), JPEG)
    assert isinstance(result, Unresolvable)
    assert result.code == "preset_unresolvable"
    assert result.reasons == ("the feeder reads one side only", "no feeder", "flatbed has no grey")
    assert (result.closest.source, result.closest.resolution) == ("flatbed", Resolution.square(300))


def test_the_order_of_sources_counts() -> None:
    first = resolve(preset(), ADF)
    second = resolve(preset(source=["flatbed", "feeder"]), ADF)
    assert isinstance(first, Resolved)
    assert isinstance(second, Resolved)
    assert (first.request.source, first.workflow) == ("feeder", "batch")
    assert second.request.source == "flatbed"


def test_duplex() -> None:
    def how(mode: str, caps: Capabilities) -> str:
        result = resolve(preset(source=["feeder"], duplex=mode), caps)
        return result.workflow if isinstance(result, Resolved) else "none"

    assert [how(m, ADF) for m in ("off", "auto", "native", "manual")] == [
        "batch", "manual_duplex", "none", "manual_duplex",
    ]  # fmt: skip
    assert [how(m, DUPLEX) for m in ("off", "auto", "native", "manual")] == [
        "batch", "duplex", "duplex", "manual_duplex",
    ]  # fmt: skip


def test_resolution_takes_the_nearest_within_the_tolerance() -> None:
    def dpi(target: int, low: int, high: int, caps: Capabilities = ADF) -> int | None:
        wish = {"target": target, "tolerance": [low, high]}
        result = resolve(preset(resolution=wish, source=["flatbed", "feeder"]), caps)
        return result.request.resolution.x if isinstance(result, Resolved) else None

    assert dpi(200, 100, 300) == 150
    assert dpi(250, 100, 300) == 300
    assert dpi(200, 180, 220) is None
    assert dpi(220, 180, 260, DUPLEX) == 200  # a range with steps of 50
    assert dpi(900, 800, 1000, DUPLEX) is None


def test_lossless_only() -> None:
    assert isinstance(resolve(preset(format="lossless", source=["flatbed"]), ADF), Resolved)
    refused = resolve(preset(format="lossless", source=["flatbed"], color="color"), JPEG)
    assert isinstance(refused, Unresolvable)
    assert refused.reasons[-1] == "flatbed has no format that is certainly lossless"


def test_pins_apply_to_their_device_only() -> None:
    pins = {"synthetic/adf": {"sharpen": 0, "escl.Intent": "Document", "resolution": 150}}
    pinned = preset().model_copy(update={"pins": pins})
    device = DeviceDescriptor(backend="escl", make="Synthetic", model="Flatbed ADF")
    result = resolve(pinned, ADF, device)
    assert isinstance(result, Resolved)
    assert result.request.adjustments == {"sharpen": 0}
    assert result.request.extras == {"escl.Intent": "Document"}
    assert result.request.resolution.x == 150
    other = resolve(pinned, ADF, DEVICE)
    assert isinstance(other, Resolved)
    assert other.request.adjustments == {}


def test_a_pin_the_device_does_not_take() -> None:
    assert isinstance(ADF.sources[0].adjustments[0], NumberOption)
    pinned = preset().model_copy(update={"pins": {"synthetic/adf": {"sharpen": 99}}})
    device = DeviceDescriptor(backend="escl", make="Synthetic", model="Flatbed ADF")
    result = resolve(pinned, ADF, device)
    assert isinstance(result, Unresolvable)
    assert result.problems[0].field == "adjustments.sharpen"


@pytest.mark.parametrize(
    ("key", "expected"),
    [
        ("acme/super-scan-x100", True),
        ("acme/x100", True),
        ("Acme/X100", True),
        ("acme/100", False),
        ("other/x100", False),
        ("x100", False),
    ],
)
def test_what_a_pin_is_filed_under(key: str, expected: bool) -> None:
    device = DeviceDescriptor(backend="x", make="Acme", model="Acme Super Scan X100")
    assert names(key, device) is expected
    assert names(device.id, device)


def test_a_preset_that_contradicts_itself() -> None:
    with pytest.raises(ValidationError, match="not within"):
        preset(resolution={"target": 600, "tolerance": [100, 300]})


def test_the_book(tmp_path: Path) -> None:
    book = PresetBook(tmp_path / "presets")
    own = book.save(preset())
    assert (own.version, book.save(preset())) == (1, own)
    assert book.save(preset(color="color")).version == 2
    changed = book.get("contract").model_copy(update={"description": "Mine"})
    assert book.save(changed).version == 2
    assert not book.is_built_in("contract")
    book.delete("contract")
    assert book.get("contract").version == 1
    with pytest.raises(PresetError) as caught:
        book.delete("contract")
    assert caught.value.code == "preset_built_in"
    with pytest.raises(PresetError):
        book.get("nothing")


def test_a_broken_file_is_named(tmp_path: Path) -> None:
    (tmp_path / "broken.yaml").write_text("intent: 3\n")
    with pytest.raises(PresetError, match=r"broken\.yaml"):
        PresetBook(tmp_path).all()


def test_built_in_presets_use_recipes_that_exist() -> None:
    recipes = RecipeBook()
    assert {p.name for p in BOOK.all()} == {"contract", "receipt", "photo-archive", "quick-preview"}
    for each in BOOK.all():
        assert recipes.get(each.recipe)


def test_a_preset_takes_jpeg_rather_than_pdf(tmp_path: Path) -> None:
    caps = capabilities()
    profile = caps.sources[0].profiles[0]
    formats = (Format(mime="application/pdf"), Format(mime="image/jpeg", lossless=False))
    source = caps.sources[0].model_copy(
        update={"profiles": (profile.model_copy(update={"formats": formats}),)}
    )
    caps = caps.model_copy(update={"sources": (source,)})
    book = PresetBook(tmp_path)
    for name in ("contract", "photo-archive", "receipt"):
        found = resolve(book.get(name), caps, DEVICE)
        assert isinstance(found, Resolved), found
        assert found.request.format == "image/jpeg"
