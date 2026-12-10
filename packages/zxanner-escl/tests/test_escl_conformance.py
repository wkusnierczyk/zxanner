"""The conformance suite, over every committed eSCL fixture set."""

import pytest
from fake_scanner import FakeScanner, Faults, find_fixtures, load_fixture
from zxanner_device.backend import ScannerBackend
from zxanner_device.conformance import CHECKS, FAULTS, applicable, run
from zxanner_device.quirks import QuirkBook
from zxanner_escl.backend import EsclBackend
from zxanner_escl.client import Timeouts


class FakeEscl:
    def __init__(self, scanner: FakeScanner) -> None:
        self.scanner = scanner
        self.name = scanner.fixture.name
        self.address = scanner.address
        self.faults = frozenset(scanner.fixture.faults)
        self.warnings = frozenset(scanner.fixture.warnings)

    def backend(self, quirks: QuirkBook) -> ScannerBackend:
        return EsclBackend(quirks, timeouts=Timeouts(request=10, page=30, page_poll=0.05))

    def inject(self, fault: str) -> None:
        if fault == "feeder_empty":
            self.scanner.load(0)
        elif fault == "asleep":
            self.scanner.sleep(0.5)
        elif fault != "cancel":
            changes = {
                "busy": {"busy": 1},
                "jam": {"jam_after": 1},
                "cover_open": {"cover_open": True},
                "abort": {"abort_after": 0},
                "wrong_resolution": {"deliver_dpi": 200},
            }
            self.scanner.control({"faults": changes[fault]})

    def load(self, sheets: int) -> None:
        self.scanner.load(sheets)

    def active_jobs(self) -> int:
        return sum(job.state == "Processing" for job in self.scanner.jobs)


FIXTURES = {f.name: f for f in find_fixtures("escl")}
CASES = [
    pytest.param(name, check.name, id=f"{name}-{check.name}")
    for name, fixture in FIXTURES.items()
    for check in CHECKS.values()
    if check.fault is None or check.fault in fixture.faults
]


@pytest.mark.parametrize(("fixture", "check"), CASES)
async def test_conformance(fixture: str, check: str) -> None:
    with FakeScanner(load_fixture(FIXTURES[fixture].path), faults=Faults()) as scanner:
        harness = FakeEscl(scanner)
        assert CHECKS[check] in applicable(harness)
        await run(CHECKS[check], harness)


def test_every_fixture_names_known_faults_only() -> None:
    for fixture in FIXTURES.values():
        assert set(fixture.faults) <= FAULTS.keys()
