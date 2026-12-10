"""Fills in what a request leaves open, from what the device declares.

This is the only place where zxanner has a preference of its own: the richest colour mode at the usual
depth, a lossless format if the device has one, and the resolution closest to `USUAL_DPI`. What the
caller gives is kept as it is, fitting or not; validation says what is wrong with it.
"""

from __future__ import annotations

from typing import Final

from zxanner_device.backend import ScanRequest
from zxanner_device.capabilities import (
    Capabilities,
    ColorMode,
    Resolution,
    SettingProfile,
    SourceCapabilities,
)

USUAL_DPI: Final = 300
_RICHEST_FIRST: Final = (ColorMode.COLOR, ColorMode.GREY, ColorMode.BW)


def suggest(
    capabilities: Capabilities,
    *,
    source: str | None = None,
    color: ColorMode | None = None,
    resolution: Resolution | None = None,
    format: str | None = None,
) -> ScanRequest:
    chosen = capabilities.source(source) if source else capabilities.sources[0]
    caps = chosen or capabilities.sources[0]
    if color is None:
        candidates = _narrow(caps, None, resolution, format)
        modes = {c.mode for p in candidates for c in p.colors}
        color = next(mode for mode in _RICHEST_FIRST if mode in modes)
    if format is None:
        formats = [f for p in _narrow(caps, color, resolution, None) for f in p.formats]
        format = next((f for f in formats if f.lossless), formats[0]).mime
    if resolution is None:
        usual = Resolution.square(USUAL_DPI)
        near = {r for p in _narrow(caps, color, None, format) for r in p.resolutions.nearest(usual)}
        resolution = min(near, key=lambda r: (r.distance(usual), r.x, r.y))
    return ScanRequest(
        source=source or caps.name, color=color, resolution=resolution, format=format
    )


def _narrow(
    source: SourceCapabilities,
    color: ColorMode | None,
    resolution: Resolution | None,
    format: str | None,
) -> tuple[SettingProfile, ...]:
    """The profiles that allow what is already chosen, or all of them if none does."""
    fitting = tuple(
        p
        for p in source.profiles
        if (color is None or any(c.mode is color for c in p.colors))
        and (resolution is None or p.resolutions.accepts(resolution))
        and (format is None or any(f.mime == format for f in p.formats))
    )
    return fitting or source.profiles
