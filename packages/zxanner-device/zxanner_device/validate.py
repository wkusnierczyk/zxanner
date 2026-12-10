"""Checks a request against a device's capabilities before it is sent.

Nothing is clamped or rounded: a request either fits what the device declares, or comes back with
every reason it does not, each with the nearest supported values. A `ValidatedRequest` can only be
made here, so a backend never sees an unchecked one.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Final

from zxanner_device.backend import ScanRequest
from zxanner_device.capabilities import (
    Capabilities,
    Color,
    ColorMode,
    Model,
    Region,
    SettingProfile,
    Size,
    SourceCapabilities,
)
from zxanner_device.options import Option, OptionValue


class Rejection(StrEnum):
    SOURCE_UNAVAILABLE = "source_unavailable"
    RESOLUTION_UNSUPPORTED = "resolution_unsupported"
    COLOR_MODE_UNSUPPORTED = "color_mode_unsupported"
    FORMAT_UNSUPPORTED = "format_unsupported"
    REGION_OUT_OF_BOUNDS = "region_out_of_bounds"
    REGION_BELOW_MINIMUM = "region_below_minimum"
    MULTIPLE_REGIONS_UNSUPPORTED = "multiple_regions_unsupported"
    ADJUSTMENT_UNSUPPORTED = "adjustment_unsupported"
    PRESET_UNRESOLVABLE = "preset_unresolvable"


class Problem(Model):
    """One reason a request does not fit. `supported` lists the nearest values first; empty means
    the field has to be left out."""

    code: Rejection
    field: str
    detail: str
    requested: Any = None
    supported: tuple[Any, ...] = ()


class Rejected(Model):
    problems: tuple[Problem, ...]


class RequestRejected(Exception):
    """For callers that prefer an exception: see `require`."""

    def __init__(self, rejected: Rejected) -> None:
        super().__init__("; ".join(p.detail for p in rejected.problems))
        self.problems = rejected.problems


_TOKEN: Final = object()


@dataclass(frozen=True, slots=True)
class ValidatedRequest:
    """A request known to fit a source, with nothing left implicit: `request.bits` and
    `request.regions` are always filled in."""

    request: ScanRequest
    source: SourceCapabilities
    _token: object = field(repr=False, compare=False, default=None)

    def __post_init__(self) -> None:
        if self._token is not _TOKEN:
            raise TypeError("a ValidatedRequest is only made by zxanner_device.validate.validate")


def validate(request: ScanRequest, capabilities: Capabilities) -> ValidatedRequest | Rejected:
    source = capabilities.source(request.source)
    if source is None:
        names = tuple(s.name for s in capabilities.sources)
        return Rejected(
            problems=(
                Problem(
                    code=Rejection.SOURCE_UNAVAILABLE,
                    field="source",
                    requested=request.source,
                    supported=names,
                    detail=f"no source {request.source!r}; the device has {', '.join(names)}",
                ),
            )
        )

    problems: list[Problem] = []
    bits = _check_profile(request, source, problems)
    regions = request.regions or (source.full_region,)
    if len(regions) > 1 and not capabilities.multiple_regions:
        problems.append(
            Problem(
                code=Rejection.MULTIPLE_REGIONS_UNSUPPORTED,
                field="regions",
                requested=len(regions),
                supported=(1,),
                detail=f"{len(regions)} regions asked for; the device takes one per job",
            )
        )
    for index, region in enumerate(regions):
        _check_region(index, region, source, problems)
    _check_options("adjustments", request.adjustments, source.adjustments, problems)
    _check_options("extras", request.extras, capabilities.extras, problems)

    if problems:
        return Rejected(problems=tuple(problems))
    resolved = request.model_copy(update={"bits": bits, "regions": regions})
    return ValidatedRequest(request=resolved, source=source, _token=_TOKEN)


def require(request: ScanRequest, capabilities: Capabilities) -> ValidatedRequest:
    """`validate`, raising `RequestRejected` instead of returning a rejection."""
    result = validate(request, capabilities)
    if isinstance(result, Rejected):
        raise RequestRejected(result)
    return result


def apply_fix(request: ScanRequest, problem: Problem) -> ScanRequest:
    """The request with one problem's nearest supported value in place of what was asked for."""
    name, _, key = problem.field.partition(".")
    if name in ("adjustments", "extras"):
        options: dict[str, OptionValue] = dict(getattr(request, name))
        if problem.supported:
            options[key] = problem.supported[0]
        else:
            options.pop(key, None)
        return request.model_copy(update={name: options})
    if problem.code is Rejection.MULTIPLE_REGIONS_UNSUPPORTED:
        return request.model_copy(update={"regions": request.regions[:1]})
    if name.startswith("regions["):
        regions = list(request.regions)
        regions[int(name[len("regions[") : -1])] = problem.supported[0]
        return request.model_copy(update={"regions": tuple(regions)})
    changes: dict[str, Any] = {name: problem.supported[0] if problem.supported else None}
    if name == "color":
        changes["bits"] = None
    return request.model_copy(update=changes)


def _check_profile(
    request: ScanRequest, source: SourceCapabilities, problems: list[Problem]
) -> int | None:
    """Narrows the source's profiles field by field; returns the bit depth to use."""
    profiles: list[SettingProfile] = [
        p for p in source.profiles if any(c.mode is request.color for c in p.colors)
    ]
    if not profiles:
        modes = tuple(dict.fromkeys(c.mode for c in source.colors))
        problems.append(
            Problem(
                code=Rejection.COLOR_MODE_UNSUPPORTED,
                field="color",
                requested=request.color,
                supported=_nearest_modes(request.color, modes),
                detail=f"{source.name} has no colour mode {request.color.value!r}",
            )
        )
        profiles = list(source.profiles)
    elif request.bits is not None:
        wanted = Color(mode=request.color, bits=request.bits)
        matching = [p for p in profiles if wanted in p.colors]
        if matching:
            profiles = matching
        else:
            depths = sorted(
                {c.bits for p in profiles for c in p.colors if c.mode is request.color},
                key=lambda b: abs(b - wanted.bits),
            )
            problems.append(
                Problem(
                    code=Rejection.COLOR_MODE_UNSUPPORTED,
                    field="bits",
                    requested=request.bits,
                    supported=tuple(depths),
                    detail=f"{source.name} has no {request.bits}-bit {request.color.value}",
                )
            )

    matching = [p for p in profiles if any(f.mime == request.format for f in p.formats)]
    if matching:
        profiles = matching
    else:
        formats = tuple(dict.fromkeys(f.mime for p in profiles for f in p.formats))
        problems.append(
            Problem(
                code=Rejection.FORMAT_UNSUPPORTED,
                field="format",
                requested=request.format,
                supported=formats,
                detail=f"{source.name} does not deliver {request.format} with these settings",
            )
        )

    matching = [p for p in profiles if p.resolutions.accepts(request.resolution)]
    if matching:
        profiles = matching
    else:
        near = {r for p in profiles for r in p.resolutions.nearest(request.resolution)}
        ranked = sorted(near, key=lambda r: (r.distance(request.resolution), r.x, r.y))
        problems.append(
            Problem(
                code=Rejection.RESOLUTION_UNSUPPORTED,
                field="resolution",
                requested=request.resolution,
                supported=tuple(ranked[:2]),
                detail=f"{source.name} does not scan at {request.resolution} dpi with these settings",
            )
        )

    if request.bits is not None:
        return request.bits
    return _usual_depth({c.bits for p in profiles for c in p.colors if c.mode is request.color})


def _usual_depth(depths: set[int]) -> int | None:
    """The depth used when the request names none: 8 bits or the closest below, else the lowest."""
    usual = [d for d in depths if d <= 8]
    return max(usual) if usual else min(depths, default=None)


def _nearest_modes(wanted: ColorMode, modes: tuple[ColorMode, ...]) -> tuple[ColorMode, ...]:
    order = list(ColorMode)
    return tuple(sorted(modes, key=lambda m: abs(order.index(m) - order.index(wanted))))


def _check_region(
    index: int, region: Region, source: SourceCapabilities, problems: list[Problem]
) -> None:
    name = f"regions[{index}]"
    if not region.within(source.maximum):
        problems.append(
            Problem(
                code=Rejection.REGION_OUT_OF_BOUNDS,
                field=name,
                requested=region,
                supported=(_fit(region, source.minimum, source.maximum),),
                detail=f"the region reaches outside {source.name}'s "
                f"{source.maximum.width:g} x {source.maximum.height:g} mm",
            )
        )
    elif not _large_enough(region, source.minimum):
        problems.append(
            Problem(
                code=Rejection.REGION_BELOW_MINIMUM,
                field=name,
                requested=region,
                supported=(_fit(region, source.minimum, source.maximum),),
                detail=f"the region is smaller than {source.name}'s minimum, "
                f"{source.minimum.width:g} x {source.minimum.height:g} mm",
            )
        )


def _large_enough(region: Region, minimum: Size) -> bool:
    return region.width >= minimum.width - 0.01 and region.height >= minimum.height - 0.01


def _fit(region: Region, minimum: Size, maximum: Size) -> Region:
    """The region cut to the source, then grown to the minimum and moved back inside if needed."""

    def axis(start: float, length: float, least: float, most: float) -> tuple[float, float]:
        start = min(start, most)
        length = max(min(length, most - start), least)
        return min(start, most - length), length

    x, width = axis(region.x, region.width, minimum.width, maximum.width)
    y, height = axis(region.y, region.height, minimum.height, maximum.height)
    return Region(x=max(x, 0), y=max(y, 0), width=width, height=height)


def _check_options(
    family: str,
    values: dict[str, OptionValue],
    declared: tuple[Option, ...],
    problems: list[Problem],
) -> None:
    options = {o.name: o for o in declared}
    for name, value in values.items():
        option = options.get(name)
        if option is not None and option.accepts(value):
            continue
        problems.append(
            Problem(
                code=Rejection.ADJUSTMENT_UNSUPPORTED,
                field=f"{family}.{name}",
                requested=value,
                supported=option.nearest(value) if option else (),
                detail=f"{name} does not take {value!r}"
                if option
                else f"the device declares no {name}",
            )
        )


__all__ = [
    "Problem",
    "Rejected",
    "Rejection",
    "RequestRejected",
    "ValidatedRequest",
    "apply_fix",
    "require",
    "validate",
]
