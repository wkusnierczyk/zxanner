"""Which ways of working a device allows."""

from __future__ import annotations

from zxanner_device.capabilities import FLATBED, Capabilities, Model


class WorkflowInfo(Model):
    name: str
    title: str
    #: The sources it can use.
    sources: tuple[str, ...]
    available: bool
    #: What is missing, when it is not available.
    needs: str = ""


def workflows(capabilities: Capabilities) -> list[WorkflowInfo]:
    """Every workflow, with the reason where one is not available."""
    every = capabilities.sources
    glass = tuple(s.name for s in every if s.name == FLATBED)
    single = tuple(s.name for s in every if s.multi_page and not s.duplex)
    double = tuple(s.name for s in every if s.duplex)
    by_hand = () if double else single
    table = [
        ("scan", "Single page", glass, "a flatbed"),
        ("preview", "Preview and region", glass, "a flatbed"),
        ("batch", "Batch from the feeder", single, "a document feeder"),
        ("duplex", "Both sides", double, "a feeder that reads both sides"),
        ("manual_duplex", "Both sides, turning the stack", by_hand, "a one-sided feeder"),
        ("photo_split", "Several photos at once", glass, "a flatbed"),
        ("multi_pass", "Several scans of one thing, averaged", glass, "a flatbed"),
    ]
    return [
        WorkflowInfo(
            name=name,
            title=title,
            sources=sources,
            available=bool(sources),
            needs="" if sources else needs,
        )
        for name, title, sources, needs in table
    ]
