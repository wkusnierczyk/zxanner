import pytest
from escl_samples import CAPABILITIES, status
from lxml import etree
from zxanner_device.backend import DeviceState, FeederState, ScanRequest
from zxanner_device.capabilities import Color, ColorMode, Region, Resolution
from zxanner_device.options import NumberOption
from zxanner_device.validate import require
from zxanner_escl.mapping import to_capabilities, to_settings, to_status
from zxanner_escl.xml import XmlError, build_settings, parse_capabilities, parse_status

CAPS = to_capabilities(parse_capabilities(CAPABILITIES))


def request(**changes: object) -> ScanRequest:
    fields: dict[str, object] = {
        "source": "flatbed",
        "color": "grey",
        "resolution": {"x": 300, "y": 300},
        "format": "image/jpeg",
    }
    return ScanRequest.model_validate(fields | changes)


def settings(**changes: object) -> dict[str, str]:
    document = etree.fromstring(
        build_settings(to_settings(require(request(**changes), CAPS), "2.63"))
    )
    return {etree.QName(e).localname: (e.text or "").strip() for e in document.iter()}


def test_the_device_and_its_sources() -> None:
    assert (CAPS.make, CAPS.model, CAPS.multiple_regions) == ("Acme", "Scan 1", False)
    flatbed, feeder = CAPS.sources
    assert (flatbed.name, flatbed.multi_page, flatbed.capacity) == ("flatbed", False, None)
    assert (feeder.name, feeder.multi_page, feeder.capacity) == ("feeder", True, 50)
    assert flatbed.maximum.width == pytest.approx(215.9)
    assert flatbed.maximum.height == pytest.approx(297.01, abs=0.01)


def test_profiles_keep_what_belongs_together() -> None:
    first, second = CAPS.sources[0].profiles
    assert first.resolutions.accepts(Resolution.square(600))
    assert second.colors == (Color(mode=ColorMode.BW, bits=1),)
    assert not second.resolutions.accepts(Resolution.square(600))
    feeder = CAPS.sources[1].profiles[0].resolutions
    assert feeder.accepts(Resolution.square(325))
    assert not feeder.accepts(Resolution.square(330))


def test_an_unknown_colour_mode_is_left_out_and_lossless_is_stated_only_when_known() -> None:
    assert Color(mode=ColorMode.COLOR, bits=8) in CAPS.sources[0].colors
    assert len(CAPS.sources[0].colors) == 3
    assert {f.mime: f.lossless for f in CAPS.sources[0].formats} == {
        "image/jpeg": False,
        "application/pdf": None,
    }


def test_adjustments_and_extras_come_from_the_declaration() -> None:
    (brightness,) = CAPS.sources[0].adjustments
    assert isinstance(brightness, NumberOption)
    assert (brightness.name, brightness.minimum, brightness.default) == ("brightness", -1000, 0)
    assert [e.name for e in CAPS.extras] == [
        "escl.Intent",
        "escl.CcdChannel",
        "escl.BlankPageDetection",
    ]


def test_settings_hold_what_was_asked_for_and_nothing_optional_otherwise() -> None:
    plain = settings()
    assert plain["InputSource"] == "Platen"
    assert (plain["ColorMode"], plain["XResolution"]) == ("Grayscale8", "300")
    assert (plain["Width"], plain["Height"], plain["XOffset"]) == ("2550", "3508", "0")
    assert plain["DocumentFormat"] == plain["DocumentFormatExt"] == "image/jpeg"
    assert not {"Brightness", "Intent", "BlankPageDetection", "Duplex"} & plain.keys()
    full = settings(
        source="feeder",
        adjustments={"brightness": -20},
        extras={"escl.Intent": "Photo", "escl.BlankPageDetection": True},
    )
    assert (full["InputSource"], full["Duplex"]) == ("Feeder", "false")
    assert (full["Brightness"], full["Intent"], full["BlankPageDetection"]) == (
        "-20",
        "Photo",
        "true",
    )


def test_region_units_never_reach_past_the_edge() -> None:
    region = Region(x=100.05, y=0, width=115.85, height=297.01)
    found = settings(regions=[region])
    assert int(found["XOffset"]) + int(found["Width"]) <= 2550
    assert int(found["Height"]) <= 3508


def test_status() -> None:
    neutral = to_status(
        parse_status(status("ScannerAdfJam", "Processing", "/ScanJobs/1", "Processing"))
    )
    assert neutral.state is DeviceState.PROCESSING
    assert (neutral.feeder, neutral.active_jobs) == (FeederState.JAM, 1)
    unknown = to_status(parse_status(status("ScannerAdfSomethingNew", "Odd")))
    assert (unknown.state, unknown.feeder) == (DeviceState.UNKNOWN, FeederState.UNKNOWN)


@pytest.mark.parametrize("data", [b"", b"<html/>", b"<a", b"not xml"])
def test_what_is_not_escl_is_refused(data: bytes) -> None:
    with pytest.raises(XmlError):
        parse_capabilities(data)


def test_external_entities_are_not_read(tmp_path: object) -> None:
    document = CAPABILITIES.replace(
        b'encoding="UTF-8"?>',
        b'encoding="UTF-8"?><!DOCTYPE x [<!ENTITY e SYSTEM "file:///etc/hosts">]>',
    ).replace(b"Acme Scan 1", b"Acme &e;")
    assert "localhost" not in parse_capabilities(document).make_and_model


def test_a_profile_can_be_referred_to_by_name() -> None:
    named = CAPABILITIES.replace(
        b"<scan:SettingProfile>", b'<scan:SettingProfile name="p0">', 1
    ).replace(
        b"</scan:SettingProfiles>", b'<scan:SettingProfile ref="p0"/></scan:SettingProfiles>', 1
    )
    caps = parse_capabilities(named)
    assert caps.platen is not None
    assert caps.platen.profiles[0] == caps.platen.profiles[2]


def test_raw_pixels_are_not_offered() -> None:
    raw = CAPABILITIES.replace(b"application/pdf", b"application/octet-stream")
    found = to_capabilities(parse_capabilities(raw))
    mimes = {f.mime for s in found.sources for p in s.profiles for f in p.formats}
    assert mimes == {"image/jpeg"}
