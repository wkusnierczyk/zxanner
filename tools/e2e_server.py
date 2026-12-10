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
from zxanner_core.raster import encode_png
from zxanner_service.main import create_app

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from bench.color_target import reference_file, reference_lab, scan_of_target
from bench.repair_samples import picture, printed

PICTURES = Path(__file__).resolve().parent.parent / "ui/e2e/pictures"


def draw_pictures() -> None:
    """What the tests lay on the glass: a colour target with its reference file, and a printed picture."""
    PICTURES.mkdir(exist_ok=True)
    lab = reference_lab()
    target, _ = scan_of_target(lab, dpi=150)
    (PICTURES / "target.png").write_bytes(encode_png(target))
    (PICTURES / "reference.txt").write_text(reference_file(lab), encoding="utf-8")
    (PICTURES / "printed.png").write_bytes(encode_png(printed(picture((1200, 1200)), 133)))


def main(port: int) -> None:
    draw_pictures()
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
