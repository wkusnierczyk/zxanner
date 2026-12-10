"""The conformance suite, over every committed SANE fixture set."""

import pytest
from fake_scanner import find_fixtures
from sane_bench import FakeSane
from zxanner_device.conformance import CHECKS, FAULTS, run

FIXTURES = {f.name: f for f in find_fixtures("sane")}
CASES = [
    pytest.param(name, check.name, id=f"{name}-{check.name}")
    for name, fixture in FIXTURES.items()
    for check in CHECKS.values()
    if check.fault is None or check.fault in fixture.faults
]


@pytest.mark.parametrize(("sane", "check"), CASES, indirect=["sane"])
async def test_conformance(sane: FakeSane, check: str) -> None:
    await run(CHECKS[check], sane)


def test_the_fixtures_name_known_faults_only() -> None:
    assert len(FIXTURES) >= 2
    for fixture in FIXTURES.values():
        assert set(fixture.faults) <= FAULTS.keys()
