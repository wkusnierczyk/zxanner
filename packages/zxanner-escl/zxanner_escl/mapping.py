"""Between eSCL's terms and the neutral model."""

from __future__ import annotations

from typing import Final

from zxanner_device.backend import DeviceState, DeviceStatus, FeederState
from zxanner_device.capabilities import (
    FEEDER,
    FEEDER_DUPLEX,
    FLATBED,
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
from zxanner_device.options import BoolOption, ChoiceOption, NumberOption, Option, OptionValue
from zxanner_device.validate import ValidatedRequest

from zxanner_escl.xml import (
    InputCaps,
    Profile,
    Range,
    ScannerCapabilities,
    ScannerStatus,
    ScanSettings,
    XmlError,
)

BACKEND: Final = "escl"
UNITS_PER_MM: Final = 300 / 25.4

COLORS: Final = {
    "BlackAndWhite1": Color(mode=ColorMode.BW, bits=1),
    "Grayscale8": Color(mode=ColorMode.GREY, bits=8),
    "Grayscale16": Color(mode=ColorMode.GREY, bits=16),
    "RGB24": Color(mode=ColorMode.COLOR, bits=8),
    "RGB48": Color(mode=ColorMode.COLOR, bits=16),
}
COLOR_NAMES: Final = {(c.mode, c.bits): name for name, c in COLORS.items()}

#: Neutral adjustment names and eSCL's settings.
ADJUSTMENTS: Final = {
    "brightness": "Brightness",
    "compression": "CompressionFactor",
    "contrast": "Contrast",
    "gamma": "Gamma",
    "highlight": "Highlight",
    "noise_removal": "NoiseRemoval",
    "shadow": "Shadow",
    "sharpen": "Sharpen",
    "threshold": "Threshold",
}

#: What a format says about itself. PDF and TIFF can hold either, so they are left out.
LOSSLESS: Final = {
    "image/jpeg": False,
    "image/png": True,
    "image/bmp": True,
}
#: Pixels without a word about their size or depth. Nothing here can read them, so they are not offered.
RAW: Final = "application/octet-stream"

ADF_STATES: Final = {
    "ScannerAdfLoaded": FeederState.LOADED,
    "ScannerAdfProcessing": FeederState.LOADED,
    "ScannerAdfEmpty": FeederState.EMPTY,
    "ScannerAdfJam": FeederState.JAM,
    "ScannerAdfMispick": FeederState.JAM,
    "ScannerAdfMultipickDetected": FeederState.JAM,
    "ScannerAdfHatchOpen": FeederState.COVER_OPEN,
    "ScannerAdfDoorOpen": FeederState.COVER_OPEN,
}
STATES: Final = {
    "Idle": DeviceState.IDLE,
    "Processing": DeviceState.PROCESSING,
    "Testing": DeviceState.PROCESSING,
    "Stopped": DeviceState.STOPPED,
    "Down": DeviceState.STOPPED,
}


def make_and_model(caps: ScannerCapabilities) -> tuple[str, str]:
    """eSCL gives the two as one string; the make is its first word unless stated apart."""
    whole = caps.make_and_model
    if caps.manufacturer:
        model = whole
        if whole.casefold().startswith(caps.manufacturer.casefold()):
            model = whole[len(caps.manufacturer) :].strip()
        return caps.manufacturer, model or whole
    make, _, model = whole.partition(" ")
    return make or "unknown", model or whole or "unknown"


def to_capabilities(caps: ScannerCapabilities) -> Capabilities:
    make, model = make_and_model(caps)
    adjustments = tuple(
        _number(name, caps.adjustments[setting])
        for name, setting in ADJUSTMENTS.items()
        if setting in caps.adjustments
    )
    inputs = (
        (FLATBED, "Flatbed", caps.platen),
        (FEEDER, "Document feeder", caps.adf_simplex),
        (FEEDER_DUPLEX, "Document feeder, both sides", caps.adf_duplex),
    )
    present = [(name, title, found) for name, title, found in inputs if found is not None]
    sources = tuple(
        SourceCapabilities(
            name=name,
            title=title,
            multi_page=name != FLATBED,
            duplex=name == FEEDER_DUPLEX,
            capacity=caps.feeder_capacity or None if name != FLATBED else None,
            maximum=_size(found.max_width, found.max_height),
            minimum=_size(found.min_width, found.min_height),
            profiles=_profiles(name, found),
            adjustments=adjustments,
        )
        for name, title, found in present
    )
    if not sources:
        raise XmlError("the device declares no input source")
    return Capabilities(
        make=make,
        model=model,
        backend=BACKEND,
        multiple_regions=all(found.max_regions > 1 for _, _, found in present),
        sources=sources,
        extras=_extras(caps, [found for _, _, found in present]),
    )


def to_status(status: ScannerStatus) -> DeviceStatus:
    feeder = None
    if status.adf_state:
        feeder = ADF_STATES.get(status.adf_state, FeederState.UNKNOWN)
    active = sum(job.state in ("Pending", "Processing") for job in status.jobs)
    return DeviceStatus(
        state=STATES.get(status.state, DeviceState.UNKNOWN),
        feeder=feeder,
        active_jobs=active,
        detail=" ".join(filter(None, (status.state, status.adf_state))),
    )


def to_settings(validated: ValidatedRequest, version: str) -> ScanSettings:
    request, source = validated.request, validated.source
    assert request.bits is not None  # a validated request leaves nothing open
    optional = {ADJUSTMENTS[name]: _value(value) for name, value in request.adjustments.items()} | {
        name.partition(".")[2]: _value(value) for name, value in request.extras.items()
    }
    return ScanSettings(
        version=version,
        input_source="Platen" if source.name == FLATBED else "Feeder",
        duplex=source.duplex,
        color_mode=COLOR_NAMES[request.color, request.bits],
        x_resolution=request.resolution.x,
        y_resolution=request.resolution.y,
        format=request.format,
        regions=[_units(region, source.maximum) for region in request.regions],
        optional=optional,
    )


def _units(region: Region, maximum: Size) -> tuple[int, int, int, int]:
    """Rounded to the grid, without letting the rounding reach past the edge."""
    across, down = round(maximum.width * UNITS_PER_MM), round(maximum.height * UNITS_PER_MM)
    x, y = round(region.x * UNITS_PER_MM), round(region.y * UNITS_PER_MM)
    width = max(min(round(region.width * UNITS_PER_MM), across - x), 1)
    height = max(min(round(region.height * UNITS_PER_MM), down - y), 1)
    return x, y, width, height


def _size(width: int, height: int) -> Size:
    return Size(width=width / UNITS_PER_MM, height=height / UNITS_PER_MM)


def _value(value: OptionValue) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(int(value)) if isinstance(value, float) and value.is_integer() else str(value)


def _number(name: str, found: Range) -> NumberOption:
    normal = found.normal
    if normal is not None and not found.minimum <= normal <= found.maximum:
        normal = None
    return NumberOption(
        name=name,
        title=name.replace("_", " ").capitalize(),
        minimum=found.minimum,
        maximum=found.maximum,
        step=found.step,
        default=normal,
    )


def _profiles(name: str, caps: InputCaps) -> tuple[SettingProfile, ...]:
    found = tuple(p for profile in caps.profiles if (p := _profile(profile)) is not None)
    if not found:
        raise XmlError(f"{name} declares no usable setting profile")
    return found


def _profile(profile: Profile) -> SettingProfile | None:
    colors = tuple(COLORS[c] for c in profile.color_modes if c in COLORS)
    formats = tuple(Format(mime=f, lossless=LOSSLESS.get(f)) for f in profile.formats if f != RAW)
    if not formats:
        return None
    resolutions: DiscreteResolutions | ResolutionRange
    if profile.discrete:
        values = tuple(dict.fromkeys(Resolution(x=x, y=y) for x, y in profile.discrete))
        resolutions = DiscreteResolutions(values=values)
    elif profile.x_range and profile.y_range:
        resolutions = ResolutionRange(x=_steps(profile.x_range), y=_steps(profile.y_range))
    else:
        return None
    if not colors or not formats:
        return None
    return SettingProfile(colors=colors, formats=formats, resolutions=resolutions)


def _steps(found: Range) -> Steps:
    return Steps(minimum=max(found.minimum, 1), maximum=found.maximum, step=found.step)


def _extras(caps: ScannerCapabilities, inputs: list[InputCaps]) -> tuple[Option, ...]:
    def choices(values: list[str]) -> tuple[str, ...]:
        return tuple(dict.fromkeys(values))

    extras: list[Option] = []
    if intents := choices([i for found in inputs for i in found.intents]):
        extras.append(ChoiceOption(name=f"{BACKEND}.Intent", title="Intent", choices=intents))
    profiles = [p for found in inputs for p in found.profiles]
    if channels := choices([c for p in profiles for c in p.ccd_channels]):
        extras.append(
            ChoiceOption(name=f"{BACKEND}.CcdChannel", title="Sensor channel", choices=channels)
        )
    if renderings := choices([r for p in profiles for r in p.binary_renderings]):
        extras.append(
            ChoiceOption(
                name=f"{BACKEND}.BinaryRendering",
                title="Black and white rendering",
                choices=renderings,
            )
        )
    titles = {
        "BlankPageDetection": "Detect blank pages",
        "BlankPageDetectionAndRemoval": "Remove blank pages",
    }
    extras.extend(
        BoolOption(name=f"{BACKEND}.{flag}", title=titles[flag]) for flag in sorted(caps.flags)
    )
    return tuple(extras)
