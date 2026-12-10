"""Puts this directory on the path, for the samples the tests share."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

import pytest
from fake_scanner import load_fixture
from sane_bench import FakeSane


@pytest.fixture
def sane(
    request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> FakeSane:
    """The flatbed with a feeder, or the set the test names."""
    name = getattr(request, "param", "synthetic/sane-flatbed-adf")
    made = FakeSane(load_fixture(name), tmp_path)
    monkeypatch.setenv("FAKE_SCANIMAGE", str(made.path))
    return made
