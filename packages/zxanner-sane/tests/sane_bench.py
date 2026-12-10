"""A fake `scanimage` for the tests of this package, and the hands at its device."""

import sys
from pathlib import Path
from typing import Any

from fake_scanimage import State
from fake_scanner import Fixture
from zxanner_device.backend import ScannerBackend
from zxanner_device.quirks import QuirkBook
from zxanner_sane.backend import SaneBackend, Timeouts

COMMAND = (sys.executable, str(Path(__file__).with_name("fake_scanimage.py")))


class FakeSane:
    """Also the conformance suite's harness."""

    def __init__(self, fixture: Fixture, folder: Path) -> None:
        self.name = fixture.name
        self.path = folder / "state.json"
        State(str(fixture.path)).save(self.path)
        self.address = (fixture.path / "list.txt").read_text().split("\t")[0]
        self.faults = frozenset(fixture.faults)
        self.warnings = frozenset(fixture.warnings)

    def backend(self, quirks: QuirkBook) -> ScannerBackend:
        return SaneBackend(quirks, command=COMMAND, timeouts=Timeouts(ask=20, page=20))

    def change(self, **changes: Any) -> None:
        state = State.load(self.path)
        for name, value in changes.items():
            setattr(state, name, value)
        state.save(self.path)

    def inject(self, fault: str) -> None:
        changes: dict[str, dict[str, Any]] = {
            "busy": {"busy": 1},
            "feeder_empty": {"sheets": 0},
            "jam": {"jam_after": 1},
            "cover_open": {"cover_open": True},
            "abort": {"abort": True},
            "wrong_resolution": {"deliver_dpi": 200},
            "cancel": {},
        }
        self.change(**changes[fault])

    def load(self, sheets: int) -> None:
        self.change(sheets=sheets)

    def active_jobs(self) -> int:
        return len(list(self.path.parent.glob(f"{self.path.name}.*.running")))
