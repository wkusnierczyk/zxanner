"""What the tests of the command share."""

import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
import uvicorn
from fake_scanner import FakeScanner, load_fixture
from typer.testing import CliRunner
from zxanner_cli.main import app
from zxanner_service.main import create_app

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


@pytest.fixture(autouse=True, params=["here", "service"])
def data(
    request: pytest.FixtureRequest,
    tmp_path_factory: pytest.TempPathFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[Path]:
    """Every test runs twice: the command doing the work itself, and through a service."""
    folder = tmp_path_factory.mktemp("data")
    if request.param == "here":
        monkeypatch.setenv("ZXANNER_DATA", str(folder))
        yield folder
        return
    if request.node.get_closest_marker("here_only"):
        pytest.skip("is about the data directory on this machine")
    config = uvicorn.Config(create_app(folder, look_around=False), port=0, log_level="error")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run)
    thread.start()
    while not server.started:
        time.sleep(0.01)
    port = server.servers[0].sockets[0].getsockname()[1]
    monkeypatch.setenv("ZXANNER_API", f"http://127.0.0.1:{port}")
    monkeypatch.setenv("ZXANNER_DATA", "/nowhere")  # nothing may be kept on this side
    yield folder
    server.should_exit = True
    thread.join()


def zx(*arguments: object, typed: str | None = None) -> tuple[int, str, str]:
    """Runs the command; `typed` is what a person answers."""
    result = runner.invoke(app, [str(a) for a in arguments], input=typed)
    if result.exception and not isinstance(result.exception, SystemExit):
        raise result.exception
    return result.exit_code, result.stdout, result.stderr
