"""Between SANE's options and the neutral model.

SANE has conventions rather than rules for what options are called, so sources and modes are told by the
words in their names. What is not understood is offered under its own name rather than dropped.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Final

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
    Resolutions,
    SettingProfile,
    Size,
    SourceCapabilities,
    Steps,
)
from zxanner_device.options import BoolOption, ChoiceOption, NumberOption, Option, OptionValue
from zxanner_device.validate import ValidatedRequest

from zxanner_sane.options import SaneOption

BACKEND: Final = "sane"
#: What `scanimage` writes itself, whatever the device. Both lose nothing.
FORMATS: Final = (
    Format(mime="image/png", lossless=True),
    Format(mime="image/tiff", lossless=True),
)
FORMAT_NAMES: Final = {"image/png": "png", "image/tiff": "tiff"}

#: SANE's names for what the neutral model has a name for.
ADJUSTMENTS: Final = {
    "brightness": "brightness",
    "contrast": "contrast",
    "gamma": "gamma",
    "highlight": "highlight",
    "shadow": "shadow",
    "sharpen": "sharpness",
    "threshold": "threshold",
}
#: Said by the request in other words, or not for a person to set.
TAKEN: Final = {
    "source", "mode", "depth", "resolution", "x-resolution", "y-resolution", "preview",
    "l", "t", "x", "y", "page-width", "page-height",
    *ADJUSTMENTS.values(),
}  # fmt: skip

_BW: Final = re.compile(r"line ?art|binary|black|\bbw\b|1.?bit|mono", re.IGNORECASE)
_GREY: Final = re.compile(r"gr[ae]y", re.IGNORECASE)
_COLOR: Final = re.compile(r"colou?r|rgb", re.IGNORECASE)
_MIXED: Final = re.compile(r"halftone|dither|diffusion|error", re.IGNORECASE)


class Unusable(ValueError):
    """A device whose options leave nothing to scan with."""


def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_") or "source"


def source_names(options: Mapping[str, SaneOption]) -> dict[str, str | None]:
    """Neutral source names with the device's own. `None` for a device that has only one and no option."""
    option = options.get("source")
    if option is None or not option.active or not option.choices:
        return {FLATBED: None}
    found: dict[str, str | None] = {}
    for choice in option.choices:
        words = choice.lower()
        feeder = re.search(r"adf|feeder|automatic", words) is not None
        if "duplex" in words or "both" in words:
            name = FEEDER_DUPLEX
        elif feeder and "back" not in words:
            name = FEEDER
        elif re.search(r"flatbed|platen|normal|document table", words) and not feeder:
            name = FLATBED
        else:
            name = slug(choice)
        # A second one that would have the same name keeps its own.
        found[name if name not in found else slug(choice)] = choice
    return found


def mode_names(options: Mapping[str, SaneOption]) -> dict[ColorMode, str]:
    """Neutral colour modes with the device's own names, the plainest of each kind."""
    option = options.get("mode")
    found: dict[ColorMode, str] = {}
    for choice in option.choices if option and option.active else ():
        if _MIXED.search(choice):
            continue
        for mode, pattern in (
            (ColorMode.COLOR, _COLOR),
            (ColorMode.GREY, _GREY),
            (ColorMode.BW, _BW),
        ):
            if pattern.search(choice):
                found.setdefault(mode, choice)
                break
    return found


def to_capabilities(
    make: str,
    model: str,
    by_source: Mapping[str, Mapping[str, SaneOption]],
    own: Mapping[str, str | None],
) -> Capabilities:
    """`by_source` holds the options as they are once each source has been chosen."""
    sources = tuple(_source(name, own.get(name), options) for name, options in by_source.items())
    extras: dict[str, Option] = {}
    for options in by_source.values():
        for name, option in options.items():
            if name not in TAKEN and (extra := _extra(option)):
                extras.setdefault(extra.name, extra)
    return Capabilities(
        make=make, model=model, backend=BACKEND, sources=sources, extras=tuple(extras.values())
    )


def _source(name: str, own: str | None, options: Mapping[str, SaneOption]) -> SourceCapabilities:
    across, down = options.get("x"), options.get("y")
    if not (across and down and across.high and down.high):
        raise Unusable(f"{own or name} states no size")
    multi_page = (
        name in (FEEDER, FEEDER_DUPLEX) or re.search(r"adf|feeder|duplex", name) is not None
    )
    adjustments = tuple(
        NumberOption(
            name=neutral,
            title=neutral.replace("_", " ").capitalize(),
            description=option.description,
            unit=option.unit,
            minimum=option.low,
            maximum=option.high,
            step=option.step,
            default=_number(option.default, option.low, option.high),
        )
        for neutral, theirs in ADJUSTMENTS.items()
        if (option := options.get(theirs)) and option.active
        and option.low is not None and option.high is not None
    )  # fmt: skip
    return SourceCapabilities(
        name=name,
        title=own or "",
        multi_page=multi_page,
        duplex=name == FEEDER_DUPLEX,
        maximum=Size(width=across.high, height=down.high),
        minimum=Size(width=max(across.low or 0, 1), height=max(down.low or 0, 1)),
        profiles=_profiles(options),
        adjustments=adjustments,
    )


def _profiles(options: Mapping[str, SaneOption]) -> tuple[SettingProfile, ...]:
    resolutions = _resolutions(options.get("resolution"))
    modes = mode_names(options)
    depth = options.get("depth")
    depths = tuple(int(c) for c in depth.choices if c.isdigit()) if depth else ()
    if depth and depth.low is not None and depth.high is not None:
        depths = tuple(d for d in (8, 16) if depth.low <= d <= depth.high)
    deep = tuple(d for d in depths if d in (8, 16)) or (8,)
    colors = [Color(mode=m, bits=d) for m in modes if m is not ColorMode.BW for d in deep]
    if ColorMode.BW in modes:
        colors.append(Color(mode=ColorMode.BW, bits=1))
    if not modes:  # a device that can do one thing only does not ask
        colors = [Color(mode=ColorMode.GREY, bits=d) for d in deep]
    return (SettingProfile(colors=tuple(colors), formats=FORMATS, resolutions=resolutions),)


def _resolutions(option: SaneOption | None) -> Resolutions:
    if option and option.choices:
        values = sorted({round(float(c)) for c in option.choices if re.fullmatch(r"[\d.]+", c)})
        if values:
            return DiscreteResolutions(values=tuple(Resolution.square(v) for v in values))
    if option and option.low is not None and option.high is not None:
        low = max(round(option.low), 1)
        step = max(round(option.step or 1), 1)
        steps = Steps(minimum=low, maximum=max(round(option.high), low), step=step)
        return ResolutionRange(x=steps, y=steps)
    raise Unusable("the device states no resolution")


def _extra(option: SaneOption) -> Option | None:
    """What a person can set of the rest. Buttons and free text are not offered."""
    if not option.active:
        return None
    name = f"{BACKEND}.{option.name}"
    title = option.name.replace("-", " ").capitalize()
    text = option.description
    if option.switch:
        default = {"yes": True, "no": False}.get(option.default)
        return BoolOption(name=name, title=title, description=text, default=default)
    if option.choices:
        usual = option.default if option.default in option.choices else None
        return ChoiceOption(
            name=name, title=title, description=text, choices=option.choices, default=usual
        )
    if option.low is not None and option.high is not None:
        return NumberOption(
            name=name,
            title=title,
            description=text,
            unit=option.unit,
            minimum=option.low,
            maximum=option.high,
            step=option.step,
            default=_number(option.default, option.low, option.high),
        )
    return None


def _number(text: str, low: float | None, high: float | None) -> float | None:
    try:
        value = float(text)
    except ValueError:
        return None
    return value if low is not None and high is not None and low <= value <= high else None


def to_arguments(
    validated: ValidatedRequest, own: str | None, options: Mapping[str, SaneOption]
) -> list[str]:
    """The request as `scanimage` takes it. Each value is joined to its option, so that none can pass for
    an option itself. The source comes first, since the others depend on it."""
    request = validated.request
    arguments = [f"--source={own}"] if own is not None else []
    mode = mode_names(options).get(request.color)
    if mode is not None:
        arguments.append(f"--mode={mode}")
    depth = options.get("depth")
    if (
        depth
        and depth.active
        and request.color is not ColorMode.BW
        and (depth.choices or depth.high)
    ):
        arguments.append(f"--depth={request.bits}")
    arguments.append(f"--resolution={request.resolution.x}")
    for name, value in request.adjustments.items():
        arguments.append(f"--{ADJUSTMENTS[name]}={_value(value)}")
    for name, value in request.extras.items():
        arguments.append(f"--{name.partition('.')[2]}={_value(value)}")
    region = request.regions[0] if request.regions else Region(width=1, height=1)
    for flag, length in (
        ("l", region.x),
        ("t", region.y),
        ("x", region.width),
        ("y", region.height),
    ):
        if flag in options:
            arguments += [f"-{flag}", f"{length:.4f}".rstrip("0").rstrip(".")]
    return [*arguments, f"--format={FORMAT_NAMES[request.format]}"]


def _value(value: OptionValue) -> str:
    if isinstance(value, bool):
        return "yes" if value else "no"
    return f"{value:g}" if isinstance(value, float) else str(value)
