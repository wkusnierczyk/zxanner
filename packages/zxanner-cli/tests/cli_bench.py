"""What the tests of the command share."""

from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from fake_scanner import FakeScanner, load_fixture
from typer.testing import CliRunner
from zxanner_cli.main import app

runner = CliRunner()
Fake = Callable[..., FakeScanner]


@pytest.fixture
def fake() -> Iterator[Fake]:
    running: list[FakeScanner] = []

    def start(name: str = "flatbed-adf", **more: object) -> FakeScanner:
        scanner = FakeScanner(load_fixture(f"synthetic/{name}"), **more)  # type: ignore[arg-type]
        running.append(scanner.start())
        return scanner

    yield start
    for scanner in running:
        scanner.stop()


@pytest.fixture(autouse=True)
def data(tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = tmp_path_factory.mktemp("data")
    monkeypatch.setenv("ZXANNER_DATA", str(folder))
    return folder


def zx(*arguments: object, typed: str | None = None) -> tuple[int, str, str]:
    """Runs the command; `typed` is what a person answers."""
    result = runner.invoke(app, [str(a) for a in arguments], input=typed)
    if result.exception and not isinstance(result.exception, SystemExit):
        raise result.exception
    return result.exit_code, result.stdout, result.stderr
