import json
import os
import signal
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from fake_scanner import FakeScanner, Faults, load_fixture
from typer.testing import CliRunner
from zxanner_cli.main import app
from zxanner_device.imageinfo import read_info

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


def zx(*arguments: object) -> tuple[int, str, str]:
    result = runner.invoke(app, [str(a) for a in arguments])
    if result.exception and not isinstance(result.exception, SystemExit):
        raise result.exception
    return result.exit_code, result.stdout, result.stderr


def test_version() -> None:
    code, out, _ = zx("--version")
    assert code == 0
    assert out.strip()


def test_devices(fake: Fake) -> None:
    scanner = fake()
    code, out, _ = zx("devices", "--host", scanner.address, "--timeout", 0.1, "--json")
    assert code == 0
    assert "Flatbed ADF" in [d["model"] for d in json.loads(out)]


def test_caps_and_status(fake: Fake) -> None:
    scanner = fake()
    code, out, _ = zx("caps", scanner.address)
    assert code == 0
    assert "75, 150, 300, 600 dpi" in out
    assert "brightness: -1000 to 1000" in out
    assert "escl.Intent: Document, Photo, Preview" in out
    code, out, _ = zx("caps", fake("duplex-adf").address)
    assert "100 to 600 in steps of 50 dpi" in out
    code, out, _ = zx("status", scanner.address)
    assert out.strip() == "idle, feeder loaded, 0 job(s) running"


def test_a_flatbed_scan_with_nothing_but_the_device(fake: Fake, tmp_path: Path) -> None:
    code, out, err = zx("scan", fake().address, "--out", tmp_path / "new")
    assert code == 0, err
    assert "flatbed, color 8-bit, 300 dpi, image/png" in err
    info = read_info(Path(out.strip()).read_bytes())
    assert info is not None
    assert (info.width, info.height) == (2550, 3508)


def test_a_batch_from_the_feeder(fake: Fake, tmp_path: Path) -> None:
    arguments = ["--source", "feeder", "--color", "grey", "--resolution", 150, "--format", "jpeg"]
    code, out, _ = zx("scan", fake().address, *arguments, "--out", tmp_path, "--json")
    result = json.loads(out)
    assert code == 0
    assert [p["number"] for p in result["pages"]] == [1, 2, 3]
    assert all(Path(p["file"]).suffix == ".jpg" for p in result["pages"])
    assert result["error"] is None


def test_region_and_settings(fake: Fake, tmp_path: Path) -> None:
    scanner = fake()
    settings = ["--set", "brightness=10", "--set", "escl.Intent=Photo"]
    region = ["--region", "10,20,50.8,25.4", "--resolution", 150]
    code, _, err = zx("scan", scanner.address, *settings, *region, "--out", tmp_path)
    assert code == 0, err
    assert scanner.jobs[0].settings["optional"] == {"Brightness": "10", "Intent": "Photo"}
    assert scanner.jobs[0].settings["regions"] == [(118, 236, 600, 300)]


def test_a_rejection_names_the_nearest_supported_values(fake: Fake, tmp_path: Path) -> None:
    scanner = fake()
    wrong = ["--resolution", 200, "--color", "grey"]
    code, _, err = zx("scan", scanner.address, *wrong, "--out", tmp_path)
    assert code == 3
    assert "resolution_unsupported" in err
    assert "nearest supported: 150 dpi, 300 dpi" in err
    code, out, _ = zx("scan", scanner.address, *wrong, "--out", tmp_path, "--json")
    assert (code, json.loads(out)["rejected"][0]["field"]) == (3, "resolution")
    assert scanner.jobs == []
    assert list(tmp_path.iterdir()) == []


def test_a_jam_keeps_the_pages_and_fails(fake: Fake, tmp_path: Path) -> None:
    scanner = fake(faults=Faults(jam_after=2))
    code, out, err = zx("scan", scanner.address, "--source", "feeder", "--out", tmp_path, "--json")
    result = json.loads(out)
    assert (code, result["error"]["code"], len(result["pages"])) == (4, "jam", 2)
    assert "jam" in err
    assert len(list(tmp_path.iterdir())) == 2


def test_a_busy_device_and_a_device_that_is_not_there(fake: Fake, tmp_path: Path) -> None:
    code, _, err = zx("scan", fake(faults=Faults(busy=1)).address, "--out", tmp_path)
    assert (code, err.splitlines()[-1]) == (4, "busy: the device is busy")
    assert zx("status", "nobody", "--timeout", 0.1)[0] == 4


@pytest.mark.parametrize(
    "wrong", [["--resolution", "fine"], ["--region", "1,2"], ["--set", "x"], ["--color", "red"]]
)
def test_wrong_usage(wrong: list[str]) -> None:
    assert zx("scan", "10.0.0.1", *wrong)[0] == 2


def test_ctrl_c_cancels_the_job_on_the_device(fake: Fake, tmp_path: Path) -> None:
    scanner = fake(faults=Faults(page_delay=0.2), sheets=50)
    arguments = ["scan", scanner.address, "--source", "feeder", "--out", str(tmp_path)]
    process = subprocess.Popen(
        [sys.executable, "-c", "from zxanner_cli.main import main; main()", *arguments],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=os.environ | {"PYTHONUNBUFFERED": "1"},
    )
    deadline = time.monotonic() + 20
    while not list(tmp_path.iterdir()) and time.monotonic() < deadline:
        time.sleep(0.05)
    process.send_signal(signal.SIGINT)
    _, err = process.communicate(timeout=10)
    assert process.returncode == 130, err
    assert len(scanner.deleted) == 1
    assert scanner.jobs[0].state == "Canceled"
