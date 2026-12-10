"""A service on a real port, and fake scanners for it to talk to."""

import json
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import contract
import httpx
import pytest
import uvicorn
from fake_scanner import FakeScanner, load_fixture
from zxanner_service.main import create_app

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


class Service:
    """`http` talks to it; the methods are the steps most tests take."""

    def __init__(self, data: Path) -> None:
        self.data = data
        data.mkdir(exist_ok=True)
        (data / "config.yaml").write_text("owner_grace_seconds: 0.3\n")
        self.start()

    def start(self) -> None:
        config = uvicorn.Config(
            create_app(self.data, look_around=False),
            port=0,
            log_level="error",
            timeout_graceful_shutdown=1,
        )
        self.server = uvicorn.Server(config)
        self.thread = threading.Thread(target=self.server.run)
        self.thread.start()
        while not self.server.started:
            time.sleep(0.01)
        port = self.server.servers[0].sockets[0].getsockname()[1]
        self.url = f"http://127.0.0.1:{port}"
        hooks = {"response": [contract.check]}
        self.http = httpx.Client(base_url=f"{self.url}/api", timeout=30, event_hooks=hooks)

    def stop(self) -> None:
        self.http.close()
        self.server.should_exit = True
        self.thread.join()

    def connect(self, scanner: FakeScanner) -> str:
        answer = self.http.post("/devices/connect", json={"address": scanner.address})
        assert answer.status_code == 200, answer.text
        id: str = answer.json()["id"]
        return id

    def request(
        self, device: str, source: str = "flatbed", dpi: int = 150, **more: Any
    ) -> dict[str, Any]:
        wishes = {"source": source, "resolution": {"x": dpi, "y": dpi}}
        found: dict[str, Any] = self.http.post(f"/devices/{device}/suggest", json=wishes).json()
        return found | more

    def scan(self, device: str, source: str = "flatbed", **more: Any) -> httpx.Response:
        body = {"device": device, "request": self.request(device, source)} | more
        return self.http.post("/scans", json=body)

    def events(self, job: str, **more: Any) -> Iterator[tuple[int, str, dict[str, Any]]]:
        with self.http.stream("GET", f"/jobs/{job}/events", **more) as answer:
            assert answer.headers["content-type"].startswith("text/event-stream")
            fields: dict[str, str] = {}
            for line in answer.iter_lines():
                if line:
                    key, _, value = line.partition(": ")
                    fields[key] = value
                elif "id" in fields:
                    yield int(fields["id"]), fields["event"], json.loads(fields["data"])
                    fields = {}

    def wait(self, job: str) -> dict[str, Any]:
        for _ in self.events(job):
            pass
        found: dict[str, Any] = self.http.get(f"/jobs/{job}").json()["job"]
        return found

    def run(self, device: str, source: str = "flatbed", **more: Any) -> dict[str, Any]:
        """Scans, waits, and returns what was accepted with the job as it ended."""
        answer = self.scan(device, source, **more)
        assert answer.status_code == 202, answer.text
        accepted: dict[str, Any] = answer.json()
        accepted["jobs"] = [self.wait(job["id"]) for job in accepted["jobs"]]
        return accepted


@pytest.fixture
def service(tmp_path: Path) -> Iterator[Service]:
    running = Service(tmp_path / "data")
    yield running
    running.stop()
