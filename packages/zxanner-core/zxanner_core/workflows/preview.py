"""A fast look at the glass, and scanning only what was picked there."""

from __future__ import annotations

from typing import Final

from zxanner_device.backend import ScanRequest
from zxanner_device.capabilities import FLATBED, Capabilities, Resolution
from zxanner_device.suggest import suggest

#: Enough to pick a region by; more only takes longer.
PREVIEW_DPI: Final = 75


def preview_request(capabilities: Capabilities) -> ScanRequest | None:
    """The whole glass at the resolution closest to a preview's; `None` without a flatbed."""
    source = capabilities.source(FLATBED)
    if source is None:
        return None
    wanted = Resolution.square(PREVIEW_DPI)
    near = {r for p in source.profiles for r in p.resolutions.nearest(wanted)}
    resolution = min(near, key=lambda r: (r.distance(wanted), r.x, r.y))
    return suggest(capabilities, source=source.name, resolution=resolution)


def split_jobs(request: ScanRequest, capabilities: Capabilities) -> list[ScanRequest]:
    """One job for all regions where the device takes several, otherwise one for each."""
    if len(request.regions) <= 1 or capabilities.multiple_regions:
        return [request]
    return [request.model_copy(update={"regions": (region,)}) for region in request.regions]
