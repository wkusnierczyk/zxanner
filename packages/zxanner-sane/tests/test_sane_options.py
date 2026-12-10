import pytest
from fake_scanner import load_fixture
from zxanner_device.backend import ScanRequest
from zxanner_device.capabilities import Capabilities, ColorMode, Resolution
from zxanner_device.options import BoolOption, ChoiceOption, NumberOption
from zxanner_device.validate import require
from zxanner_sane.mapping import Unusable, mode_names, source_names, to_arguments, to_capabilities
from zxanner_sane.options import SaneOption, parse_options

USB, SHEETFED = (load_fixture(f"synthetic/{n}") for n in ("sane-flatbed-adf", "sane-duplex"))


def options(fixture: object, source: str) -> dict[str, SaneOption]:
    return parse_options(fixture.read(f"options-{source}.txt").decode())  # type: ignore[attr-defined]


def capabilities(fixture: object) -> Capabilities:
    own = source_names(parse_options(fixture.read("options.txt").decode()))  # type: ignore[attr-defined]
    return to_capabilities("Synthetic", "x", {name: options(fixture, name) for name in own}, own)


def one(line: str) -> SaneOption:
    (option,) = parse_options(f"    {line}\n        What it does.\n        And more.\n").values()
    return option


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        (
            "--mode Lineart|Gray|Color [Color]",
            {"choices": ("Lineart", "Gray", "Color"), "default": "Color"},
        ),
        ("--resolution 75|150|300dpi [75]", {"choices": ("75", "150", "300"), "unit": "dpi"}),
        ("--resolution 75..600dpi (in steps of 25) [75]", {"low": 75, "high": 600, "step": 25}),
        (
            "--resolution 50..1200dpi [inactive]",
            {"low": 50, "high": 1200, "step": None, "active": False},
        ),
        (
            "-x 0..215.9mm (in steps of 0.0846667) [215.9]",
            {"name": "x", "high": 215.9, "unit": "mm"},
        ),
        ("--brightness -100..100% (in steps of 1) [0]", {"low": -100, "high": 100, "unit": "%"}),
        (
            "--depth 8|16bit [8] [advanced]",
            {"choices": ("8", "16"), "default": "8", "active": True},
        ),
        ("--swcrop[=(yes|no)] [no] [advanced]", {"switch": True, "default": "no"}),
        ("--swcrop[=(auto|yes|no)] [no]", {"switch": True}),
        ("--source ADF Front|ADF Duplex [ADF Front]", {"choices": ("ADF Front", "ADF Duplex")}),
        ("--calibrate", {"choices": (), "low": None, "switch": False}),
        ("--filter <string> [inactive]", {"choices": (), "active": False}),
        ("--scan[=(yes|no)] [no] [hardware]", {"switch": True, "active": True}),
        ("--lamp 0..99.", {"low": 0, "high": 99}),
    ],
)
def test_each_kind_of_option(line: str, expected: dict[str, object]) -> None:
    option = one(line)
    assert {key: getattr(option, key) for key in expected} == expected
    assert option.description == "What it does. And more."


def test_the_rest_of_the_help_is_no_option() -> None:
    found = options(USB, "flatbed")
    assert list(found) == [
        "mode", "resolution", "source", "l", "t", "x", "y", "brightness", "contrast", "threshold",
        "lamp-off-time", "gamma-correction", "scan", "clear-calibration", "color-filter",
    ]  # fmt: skip


@pytest.mark.parametrize(
    ("choices", "expected"),
    [
        (("Flatbed", "ADF"), ["flatbed", "feeder"]),
        (("ADF Front", "ADF Back", "ADF Duplex"), ["feeder", "adf_back", "feeder_duplex"]),
        (("Normal", "ADF", "Transparency Unit"), ["flatbed", "feeder", "transparency_unit"]),
        (("Automatic Document Feeder", "Document Table"), ["feeder", "flatbed"]),
        (("FlatBed", "Automatic Document Feeder(left aligned)"), ["flatbed", "feeder"]),
    ],
)
def test_sources_by_the_words_in_their_names(choices: tuple[str, ...], expected: list[str]) -> None:
    assert list(source_names({"source": SaneOption("source", choices=choices)})) == expected
    assert source_names({}) == {"flatbed": None}


@pytest.mark.parametrize(
    ("choices", "expected"),
    [
        (("Lineart", "Halftone", "Gray", "Color"), {"bw": "Lineart", "grey": "Gray", "color": "Color"}),
        (("Black & White", "Gray[Error Diffusion]", "True Gray", "24bit Color"),
         {"bw": "Black & White", "grey": "True Gray", "color": "24bit Color"}),
        (("Binary", "Grayscale"), {"bw": "Binary", "grey": "Grayscale"}),
    ],
)  # fmt: skip
def test_modes_by_the_words_in_their_names(
    choices: tuple[str, ...], expected: dict[str, str]
) -> None:
    found = mode_names({"mode": SaneOption("mode", choices=choices)})
    assert {mode.value: name for mode, name in found.items()} == expected


def test_a_flatbed_with_a_feeder() -> None:
    caps = capabilities(USB)
    flatbed, feeder = caps.sources
    assert (flatbed.name, feeder.name, flatbed.multi_page, feeder.multi_page) == (
        "flatbed",
        "feeder",
        False,
        True,
    )
    assert (flatbed.maximum.height, feeder.maximum.height) == (297.011, 355.6)
    assert flatbed.profiles[0].resolutions.accepts(Resolution.square(325))
    assert not flatbed.profiles[0].resolutions.accepts(Resolution.square(330))
    assert flatbed.lossless_available
    assert [a.name for a in flatbed.adjustments] == [
        "brightness",
        "contrast",
    ]  # the threshold is inactive
    extras = {e.name: e for e in caps.extras}
    assert set(extras) == {"sane.lamp-off-time", "sane.gamma-correction", "sane.scan"}
    assert isinstance(extras["sane.gamma-correction"], ChoiceOption)
    assert isinstance(extras["sane.scan"], BoolOption)


def test_a_sheet_fed_scanner() -> None:
    caps = capabilities(SHEETFED)
    assert [s.name for s in caps.sources] == ["feeder", "adf_back", "feeder_duplex"]
    assert [s.duplex for s in caps.sources] == [False, False, True]
    assert all(s.multi_page for s in caps.sources)
    assert {c.mode for c in caps.sources[0].colors} == set(ColorMode)
    timer = next(e for e in caps.extras if e.name == "sane.sleeptimer")
    assert isinstance(timer, NumberOption)
    assert (timer.maximum, timer.step) == (60, 1)


def test_arguments() -> None:
    caps = capabilities(USB)
    request = ScanRequest.model_validate(
        {
            "source": "feeder",
            "color": "grey",
            "resolution": {"x": 300, "y": 300},
            "format": "image/png",
            "regions": [{"x": 10, "y": 20.5, "width": 100, "height": 150}],
            "adjustments": {"brightness": -20},
            "extras": {"sane.gamma-correction": "User defined", "sane.scan": True},
        }
    )
    assert to_arguments(require(request, caps), "ADF", options(USB, "feeder")) == [
        "--source=ADF", "--mode=Gray", "--resolution=300", "--brightness=-20",
        "--gamma-correction=User defined", "--scan=yes", "-l", "10", "-t", "20.5", "-x", "100", "-y", "150",
        "--format=png",
    ]  # fmt: skip


def test_a_device_with_nothing_to_scan_with() -> None:
    for missing in ("x", "resolution"):
        found = options(USB, "flatbed")
        del found[missing]
        with pytest.raises(Unusable):
            to_capabilities("a", "b", {"flatbed": found}, {"flatbed": None})
