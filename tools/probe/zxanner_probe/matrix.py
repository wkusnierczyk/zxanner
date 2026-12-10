"""The configurations to try: every one the device declares."""

from __future__ import annotations

from collections.abc import Iterator

from zxanner_device.backend import ScanRequest
from zxanner_device.capabilities import (
    Capabilities,
    DiscreteResolutions,
    Region,
    Resolution,
    Resolutions,
    SourceCapabilities,
)

#: Resolutions tried within a range, beside its ends.
USUAL = (75, 100, 150, 200, 300, 400, 600, 1200, 2400)
STRIP_MM = 50


def matrix(capabilities: Capabilities, *, strip: bool = False) -> list[ScanRequest]:
    return [r for source in capabilities.sources for r in _of_source(source, strip)]


def _of_source(source: SourceCapabilities, strip: bool) -> Iterator[ScanRequest]:
    height = source.maximum.height
    if strip:
        height = min(max(STRIP_MM, source.minimum.height), height)
    region = Region(width=source.maximum.width, height=height)
    for profile in source.profiles:
        for color in profile.colors:
            for format in profile.formats:
                for resolution in _resolutions(profile.resolutions):
                    yield ScanRequest(
                        source=source.name,
                        color=color.mode,
                        bits=color.bits,
                        resolution=resolution,
                        format=format.mime,
                        regions=(region,),
                    )


def _resolutions(found: Resolutions) -> list[Resolution]:
    if isinstance(found, DiscreteResolutions):
        return sorted(found.values, key=lambda r: (r.x, r.y))
    ends = [
        Resolution(x=s[0], y=s[1])
        for s in ((found.x.minimum, found.y.minimum), (found.x.maximum, found.y.maximum))
    ]
    usual = [Resolution.square(d) for d in USUAL if found.accepts(Resolution.square(d))]
    return sorted({*ends, *usual}, key=lambda r: (r.x, r.y))


def name(request: ScanRequest) -> str:
    """A file name that tells the configurations apart."""
    format = request.format.rpartition("/")[2]
    return f"{request.source}-{request.color.value}{request.bits}-{request.resolution}-{format}"


def matches(request: ScanRequest, only: dict[str, str]) -> bool:
    facts = {
        "source": request.source,
        "color": request.color.value,
        "resolution": str(request.resolution),
        "format": request.format.rpartition("/")[2],
    }
    if unknown := only.keys() - facts.keys():
        raise ValueError(f"--only takes {', '.join(facts)}, not {', '.join(sorted(unknown))}")
    return all(facts[key] == value for key, value in only.items())
