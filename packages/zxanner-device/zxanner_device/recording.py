"""What a backend offers the probe tool: itself, with everything it says and hears written down.

A backend package announces its recorder under the entry point group `zxanner.recorders`, with the
backend's name. One that has none cannot be probed, and works otherwise.
"""

from __future__ import annotations

from importlib.metadata import entry_points
from typing import Any, Final, Protocol

from zxanner_device.backend import ScannerBackend
from zxanner_device.quirks import QuirkBook
from zxanner_device.validate import ValidatedRequest

GROUP: Final = "zxanner.recorders"


class Recorder(Protocol):
    #: The protocol's name in a fixture's `meta.yaml`.
    protocol: str

    def backend(self, quirks: QuirkBook) -> ScannerBackend:
        """A backend whose exchanges with the device are recorded."""
        ...

    def documents(self) -> dict[str, bytes]:
        """The device's latest answers that belong in the fixture set whole, by file name."""
        ...

    def take(self) -> list[dict[str, Any]]:
        """The exchanges since the last call, ready for JSON. Bodies only where they are text."""
        ...

    async def close(self) -> None: ...

    def settings(self, request: ValidatedRequest) -> dict[str, Any]:
        """The request in the protocol's terms, as a recorded job's `settings` state it."""
        ...


def recorders() -> dict[str, Recorder]:
    return {entry.name: entry.load()() for entry in entry_points(group=GROUP)}
