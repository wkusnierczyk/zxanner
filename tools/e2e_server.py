"""Runs the service with two fake scanners, for the UI's end-to-end tests.

    python tools/e2e_server.py <port>

The scanners listen on the two ports after it: a flatbed with a one-sided feeder, then a duplex feeder.
Everything scanned goes into a directory that is deleted at the end.
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

import uvicorn
from fake_scanner import FakeScanner, load_fixture
from zxanner_service.main import create_app


def main(port: int) -> None:
    with (
        tempfile.TemporaryDirectory() as folder,
        FakeScanner(load_fixture("synthetic/flatbed-adf"), port=port + 1),
        FakeScanner(load_fixture("synthetic/duplex-adf"), port=port + 2),
    ):
        data = Path(folder)
        # Not looked for on the network: only these two are meant, whatever else is there.
        (data / "config.yaml").write_text("owner_grace_seconds: 1\n", encoding="utf-8")
        app = create_app(data, look_around=False)
        uvicorn.run(app, port=port, log_level="warning", timeout_graceful_shutdown=1)


if __name__ == "__main__":
    main(int(sys.argv[1]))
