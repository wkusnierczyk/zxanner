"""What a backend's tests give the suite."""

from __future__ import annotations

from typing import Final, Protocol

from zxanner_device.backend import ScannerBackend
from zxanner_device.quirks import QuirkBook

#: The faults a device can be told to show, and what each means.
FAULTS: Final = {
    "busy": "the next job is refused because the device is busy",
    "feeder_empty": "there is nothing in the feeder",
    "jam": "the feeder jams after one page",
    "cover_open": "the feeder's cover is open",
    "asleep": "the device does not answer for a moment, then does",
    "cancel": "a running job can be cancelled (no fault: the scenario needs nothing injected)",
    "abort": "the device gives the job up before its first page",
    "wrong_resolution": "pages arrive at another resolution than asked for",
}


class Harness(Protocol):
    """One device, fresh for each check."""

    name: str
    address: str
    #: The scenarios from `FAULTS` that this device can show.
    faults: frozenset[str]
    #: Delivery warnings the device is known to cause.
    warnings: frozenset[str]

    def backend(self, quirks: QuirkBook) -> ScannerBackend: ...

    def inject(self, fault: str) -> None: ...

    def load(self, sheets: int) -> None:
        """Puts sheets printed on both sides into the feeder; does nothing without one."""
        ...

    def active_jobs(self) -> int:
        """Jobs the device still counts as running."""
        ...
