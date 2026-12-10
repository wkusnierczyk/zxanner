import json

import pytest
from pydantic import ValidationError
from zxanner_device.backend import DeviceDescriptor, ScanRequest
from zxanner_device.capabilities import (
    Capabilities,
    Color,
    ColorMode,
    DiscreteResolutions,
    Format,
    Region,
    Resolution,
    ResolutionRange,
    SettingProfile,
    Size,
    SourceCapabilities,
    Steps,
    capabilities_schema,
)
from zxanner_device.errors import ErrorCode, ScannerError
from zxanner_device.options import BoolOption, ChoiceOption, NumberOption

PROFILE = SettingProfile(
    colors=(Color(mode=ColorMode.GREY, bits=8), Color(mode=ColorMode.COLOR, bits=8)),
    formats=(Format(mime="image/jpeg", lossless=False),),
    resolutions=DiscreteResolutions(values=(Resolution.square(100), Resolution.square(300))),
)


def source(name: str = "flatbed", **changes: object) -> SourceCapabilities:
    fields: dict[str, object] = {
        "name": name,
        "multi_page": False,
        "maximum": Size(width=200, height=300),
        "minimum": Size(width=10, height=10),
        "profiles": (PROFILE,),
    }
    return SourceCapabilities.model_validate(fields | changes)


def device(**changes: object) -> Capabilities:
    fields: dict[str, object] = {
        "make": "Acme",
        "model": "Scan 1",
        "backend": "escl",
        "sources": (source(),),
    }
    return Capabilities.model_validate(fields | changes)


def test_json_round_trip() -> None:
    caps = device(
        sources=(
            source(adjustments=(NumberOption(name="brightness", minimum=-10, maximum=10, step=1),)),
            source(
                "feeder",
                multi_page=True,
                profiles=(
                    PROFILE.model_copy(
                        update={
                            "resolutions": ResolutionRange(
                                x=Steps(minimum=75, maximum=600), y=Steps(minimum=75, maximum=600)
                            )
                        }
                    ),
                ),
            ),
        ),
        extras=(
            BoolOption(name="escl.BlankPageDetection"),
            ChoiceOption(name="escl.Intent", choices=("Photo", "Document")),
        ),
    )
    assert Capabilities.model_validate_json(caps.model_dump_json()) == caps


def test_schema_is_json() -> None:
    assert "sources" in json.loads(json.dumps(capabilities_schema()))["properties"]


def test_a_source_declared_twice_is_refused() -> None:
    with pytest.raises(ValidationError, match="declared twice"):
        device(sources=(source(), source()))


def test_extras_must_be_namespaced() -> None:
    with pytest.raises(ValidationError, match="namespace"):
        device(extras=(BoolOption(name="sane.x"),))


def test_lossless_availability() -> None:
    assert not source().lossless_available
    png = PROFILE.model_copy(update={"formats": (Format(mime="image/png", lossless=True),)})
    assert source(profiles=(PROFILE, png)).lossless_available


def test_nearest_resolution_is_by_ratio() -> None:
    values = DiscreteResolutions(values=tuple(Resolution.square(d) for d in (75, 150, 300, 600)))
    assert values.nearest(Resolution.square(200)) == (
        Resolution.square(150),
        Resolution.square(300),
    )


def test_steps_nearest_stays_on_the_grid() -> None:
    steps = Steps(minimum=75, maximum=600, step=50)
    assert steps.nearest(10_000) == 575
    assert steps.accepts(steps.nearest(212))


def test_region_bounds() -> None:
    size = Size(width=200, height=300)
    assert Region(x=100, y=0, width=100, height=300).within(size)
    assert not Region(x=101, y=0, width=100, height=300).within(size)


def test_number_option() -> None:
    option = NumberOption(name="contrast", minimum=0, maximum=100, step=25)
    assert option.accepts(50)
    assert not option.accepts(51)
    assert not option.accepts(True)
    assert option.nearest(60) == (50,)
    assert option.nearest("high") == (0, 100)


def test_device_id_survives_a_firmware_update() -> None:
    one = DeviceDescriptor(
        backend="escl", make="Acme", model="Acme Scan 1", uuid="AB-1", firmware="1"
    )
    two = one.model_copy(update={"firmware": "2", "address": "10.0.0.9"})
    assert one.id == two.id
    assert one.key == "acme/scan-1"
    assert DeviceDescriptor.model_validate_json(one.model_dump_json()) == one
    assert one.id.startswith("escl-acme-scan-1-")


def test_device_id_tells_units_apart() -> None:
    one = DeviceDescriptor(backend="escl", make="Acme", model="Scan 1", uuid="1")
    assert one.id != one.model_copy(update={"uuid": "2"}).id


def test_request_round_trip_keeps_option_types() -> None:
    request = ScanRequest(
        source="flatbed",
        color=ColorMode.GREY,
        resolution=Resolution.square(300),
        format="image/jpeg",
        adjustments={"brightness": 1, "blank": True},
    )
    again = ScanRequest.model_validate_json(request.model_dump_json())
    assert again == request
    assert again.adjustments["blank"] is True


def test_scanner_error_carries_backend_detail() -> None:
    error = ScannerError(ErrorCode.BUSY, "in use", backend_detail={"http_status": 503})
    assert (error.code, error.backend_detail["http_status"]) == (ErrorCode.BUSY, 503)
    assert str(error) == "busy: in use"
