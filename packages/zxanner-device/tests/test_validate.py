import dataclasses

import pytest
from hypothesis import given
from hypothesis import strategies as st
from zxanner_device.backend import ScanRequest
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
)
from zxanner_device.options import BoolOption, ChoiceOption, NumberOption
from zxanner_device.validate import (
    Rejected,
    Rejection,
    RequestRejected,
    ValidatedRequest,
    apply_fix,
    require,
    validate,
)

JPEG = Format(mime="image/jpeg", lossless=False)
PNG = Format(mime="image/png", lossless=True)
PDF = Format(mime="application/pdf")
GREY = Color(mode=ColorMode.GREY, bits=8)
COLOR = Color(mode=ColorMode.COLOR, bits=8)


def discrete(*dpi: int) -> DiscreteResolutions:
    return DiscreteResolutions(values=tuple(Resolution.square(d) for d in dpi))


def src(
    name: str, *profiles: SettingProfile, multi_page: bool = False, **more: object
) -> SourceCapabilities:
    return SourceCapabilities.model_validate(
        {
            "name": name,
            "multi_page": multi_page,
            "maximum": Size(width=215.9, height=297),
            "minimum": Size(width=5, height=5),
            "profiles": profiles,
        }
        | more
    )


# Resolutions that depend on the colour mode, and an ordinary simplex feeder.
MIXED = Capabilities(
    make="Acme",
    model="Mixed",
    backend="x",
    sources=(
        src(
            "flatbed",
            SettingProfile(
                colors=(GREY,), formats=(JPEG, PNG), resolutions=discrete(75, 300, 1200)
            ),
            SettingProfile(colors=(COLOR,), formats=(JPEG,), resolutions=discrete(75, 300)),
            adjustments=(
                NumberOption(name="brightness", minimum=-100, maximum=100, step=10),
                ChoiceOption(name="tone", choices=("warm", "cold")),
            ),
        ),
        src(
            "feeder",
            SettingProfile(
                colors=(GREY, COLOR), formats=(JPEG, PDF), resolutions=discrete(200, 300)
            ),
            multi_page=True,
            minimum=Size(width=100, height=150),
        ),
    ),
    extras=(BoolOption(name="x.Fast"),),
)
# Ranges, several depths, several regions, a duplex feeder.
DUPLEX = Capabilities(
    make="Acme",
    model="Duplex",
    backend="x",
    multiple_regions=True,
    sources=(
        src(
            "feeder_duplex",
            SettingProfile(
                colors=(
                    Color(mode=ColorMode.BW, bits=1),
                    GREY,
                    Color(mode=ColorMode.GREY, bits=16),
                ),
                formats=(PNG, PDF),
                resolutions=ResolutionRange(
                    x=Steps(minimum=100, maximum=600, step=50),
                    y=Steps(minimum=100, maximum=600, step=50),
                ),
            ),
            multi_page=True,
            duplex=True,
        ),
    ),
)
# As little as a scanner can do.
MINIMAL = Capabilities(
    make="Acme",
    model="Minimal",
    backend="x",
    sources=(
        src("flatbed", SettingProfile(colors=(COLOR,), formats=(JPEG,), resolutions=discrete(300))),
    ),
)

ANY_DEVICE = st.sampled_from([MIXED, DUPLEX, MINIMAL])
LENGTH = st.floats(min_value=0.1, max_value=500, allow_nan=False)
REQUESTS = st.builds(
    ScanRequest,
    source=st.sampled_from(["flatbed", "feeder", "feeder_duplex", "film"]),
    color=st.sampled_from(ColorMode),
    bits=st.sampled_from([None, 1, 8, 16]),
    resolution=st.builds(Resolution, x=st.integers(1, 5000), y=st.integers(1, 5000))
    | st.sampled_from([Resolution.square(d) for d in (75, 200, 300, 1200)]),
    format=st.sampled_from(["image/jpeg", "image/png", "application/pdf", "image/tiff"]),
    regions=st.lists(
        st.builds(Region, x=LENGTH, y=LENGTH, width=LENGTH, height=LENGTH), max_size=3
    ).map(tuple),
    adjustments=st.dictionaries(
        st.sampled_from(["brightness", "tone", "gamma"]),
        st.integers(-200, 200) | st.booleans() | st.sampled_from(["warm", "hot"]),
    ),
    extras=st.dictionaries(st.sampled_from(["x.Fast", "x.Slow"]), st.booleans() | st.just("yes")),
)


def request(**changes: object) -> ScanRequest:
    fields: dict[str, object] = {
        "source": "flatbed",
        "color": "grey",
        "resolution": {"x": 300, "y": 300},
        "format": "image/jpeg",
    }
    return ScanRequest.model_validate(fields | changes)


def codes(result: ValidatedRequest | Rejected) -> list[tuple[str, str]]:
    assert isinstance(result, Rejected)
    return [(p.code.value, p.field) for p in result.problems]


@given(REQUESTS, ANY_DEVICE)
def test_a_validated_request_lies_within_the_capabilities(
    req: ScanRequest, caps: Capabilities
) -> None:
    result = validate(req, caps)
    if isinstance(result, Rejected):
        assert result.problems
        return
    r, source = result.request, result.source
    assert caps.source(r.source) == source
    assert r.bits is not None
    assert r.regions
    assert any(
        Color(mode=r.color, bits=r.bits) in p.colors
        and any(f.mime == r.format for f in p.formats)
        and p.resolutions.accepts(r.resolution)
        for p in source.profiles
    )
    assert all(region.within(source.maximum) for region in r.regions)
    # Nothing that was asked for has been changed.
    assert r.model_copy(update={"bits": req.bits, "regions": req.regions}) == req


@given(REQUESTS, ANY_DEVICE)
def test_the_nearest_supported_values_lead_to_a_valid_request(
    req: ScanRequest, caps: Capabilities
) -> None:
    for _ in range(25):
        result = validate(req, caps)
        if isinstance(result, ValidatedRequest):
            return
        req = apply_fix(req, result.problems[0])
    raise AssertionError(f"still rejected: {result}")


def test_every_problem_is_reported_at_once() -> None:
    result = validate(
        request(
            color="bw",
            format="image/tiff",
            resolution={"x": 10, "y": 10},
            regions=[{"x": 0, "y": 0, "width": 500, "height": 10}],
            adjustments={"gamma": 1},
            extras={"x.Fast": "yes"},
        ),
        MIXED,
    )
    assert codes(result) == [
        ("color_mode_unsupported", "color"),
        ("format_unsupported", "format"),
        ("resolution_unsupported", "resolution"),
        ("region_out_of_bounds", "regions[0]"),
        ("adjustment_unsupported", "adjustments.gamma"),
        ("adjustment_unsupported", "extras.x.Fast"),
    ]


def test_resolution_can_depend_on_the_colour_mode() -> None:
    fine = {"x": 1200, "y": 1200}
    assert isinstance(validate(request(resolution=fine), MIXED), ValidatedRequest)
    result = validate(request(resolution=fine, color="color"), MIXED)
    assert codes(result) == [("resolution_unsupported", "resolution")]
    assert isinstance(result, Rejected)
    assert result.problems[0].supported[0] == Resolution.square(300)


def test_a_missing_source_names_the_ones_there_are() -> None:
    result = validate(request(source="feeder"), MINIMAL)
    assert isinstance(result, Rejected)
    assert result.problems[0].code is Rejection.SOURCE_UNAVAILABLE
    assert result.problems[0].supported == ("flatbed",)


def test_region_below_the_minimum() -> None:
    small = [{"x": 150, "y": 250, "width": 10, "height": 10}]
    result = validate(request(source="feeder", regions=small), MIXED)
    assert codes(result) == [("region_below_minimum", "regions[0]")]


def test_several_regions_only_where_declared() -> None:
    two = [{"width": 20, "height": 20}, {"x": 30, "width": 20, "height": 20}]
    assert codes(validate(request(regions=two), MIXED)) == [
        ("multiple_regions_unsupported", "regions")
    ]
    ok = request(source="feeder_duplex", format="image/png", regions=two)
    assert isinstance(validate(ok, DUPLEX), ValidatedRequest)


def test_the_depth_defaults_to_eight_bits() -> None:
    validated = require(request(source="feeder_duplex", format="image/png"), DUPLEX)
    assert validated.request.bits == 8


def test_require_raises() -> None:
    with pytest.raises(RequestRejected) as caught:
        require(request(color="bw"), MIXED)
    assert caught.value.problems[0].supported == (ColorMode.GREY, ColorMode.COLOR)


def test_a_validated_request_cannot_be_made_elsewhere() -> None:
    with pytest.raises(TypeError, match="only made by"):
        ValidatedRequest(request=request(), source=MINIMAL.sources[0])
    validated = require(request(), MIXED)
    with pytest.raises(dataclasses.FrozenInstanceError):
        validated.request = request(format="image/png")  # type: ignore[misc]
