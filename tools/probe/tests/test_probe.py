import csv
import json
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
import yaml
from fake_scanner import FakeScanner, Faults, blank_sheet, load_fixture
from zxanner_device.quirks import load_file
from zxanner_probe.__main__ import main
from zxanner_probe.scrub import Scrubber

Fake = Callable[..., FakeScanner]


@pytest.fixture
def fake() -> Iterator[Fake]:
    running: list[FakeScanner] = []

    def start(name: str = "synthetic/flatbed-adf", **more: object) -> FakeScanner:
        scanner = FakeScanner(load_fixture(name), **more)  # type: ignore[arg-type]
        running.append(scanner.start())
        return scanner

    yield start
    for scanner in running:
        scanner.stop()


def probe(scanner: FakeScanner, root: Path, *more: object) -> int:
    return main([scanner.address, "--root", str(root), "--as", "acme/one", *(str(m) for m in more)])


def rows(root: Path, file: str = "phase0.csv") -> list[dict[str, str]]:
    with (root / "bench/results/acme/one" / file).open() as data:
        return list(csv.DictReader(data))


def test_a_dry_run_lists_what_the_device_declares(
    fake: Fake, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert probe(fake(), tmp_path, "--dry-run") == 0
    listed = capsys.readouterr().out.split()
    assert len(listed) == len(set(listed)) == 2 * 3 * 4 + 2 * 2 + 2 * 3 * 2
    assert "flatbed-bw1-600-png" in listed
    assert list(tmp_path.iterdir()) == []
    assert (
        probe(
            fake("synthetic/duplex-adf"),
            tmp_path,
            "--dry-run",
            "--only",
            "color=bw",
            "--only",
            "format=png",
        )
        == 0
    )
    ranged = capsys.readouterr().out.split()
    assert [r for r in ranged if r.startswith("feeder-")] == [
        f"feeder-bw1-{d}-png" for d in (100, 150, 200, 300, 400, 600)
    ]


def test_a_probe_leaves_a_fixture_set_that_replays(fake: Fake, tmp_path: Path) -> None:
    scanner = fake("synthetic/flatbed-jpeg-only", platen=blank_sheet())
    assert probe(scanner, tmp_path, "--patch", "50,50,20,20") == 0
    found = rows(tmp_path)
    assert [r["configuration"] for r in found] == [
        "flatbed-color8-75-jpeg",
        "flatbed-color8-300-jpeg",
    ]
    assert all(r["outcome"] == "completed" and float(r["noise"]) < 1 for r in found)
    assert [(r["delivered_x"], r["delivered_y"]) for r in found] == [("75", "75"), ("300", "300")]
    assert not (tmp_path / "devices/quirks").exists()
    profile = yaml.safe_load((tmp_path / "devices/profiles/acme/one.yaml").read_text())
    assert profile["sources"]["flatbed"]["lossless"] is False

    fixture = load_fixture(tmp_path / "fixtures/acme/one")
    assert (fixture.provenance, fixture.protocol) == ("recorded", "escl")
    assert fixture.faults == ("busy", "cancel")
    again = tmp_path / "again"
    assert probe(fake(str(fixture.path)), again) == 0
    assert [r["width"] for r in rows(again)] == [r["width"] for r in found]


def test_nothing_that_identifies_the_unit_is_written(fake: Fake, tmp_path: Path) -> None:
    assert probe(fake("synthetic/flatbed-jpeg-only"), tmp_path) == 0
    everything = "".join(p.read_text() for p in tmp_path.rglob("*") if p.is_file())
    assert "SYNTHETIC-3" not in everything
    assert "127.0.0.1" not in everything
    assert "<pwg:MakeAndModel>" in everything


def test_a_wrong_resolution_becomes_a_candidate_quirk(fake: Fake, tmp_path: Path) -> None:
    scanner = fake(faults=Faults(deliver_dpi=300))
    wanted = [
        "--only",
        "source=flatbed",
        "--only",
        "color=grey",
        "--only",
        "format=jpeg",
        "--strip",
    ]
    assert probe(scanner, tmp_path, *wanted) == 0
    candidate = tmp_path / "devices/quirks/acme/one.candidate"
    quirks = load_file(candidate).quirks
    assert [q.id for q in quirks] == ["no-flatbed-75", "no-flatbed-150", "no-flatbed-600"]
    evidence = json.loads((tmp_path / quirks[0].evidence).read_text())
    assert evidence["pages"][0]["warnings"] == ["delivered_resolution_mismatch"]
    assert [e["method"] for e in evidence["exchanges"]][:2] == ["POST", "GET"]


def test_a_device_busy_after_a_job(
    fake: Fake, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from zxanner_probe import probe as module

    monkeypatch.setattr(module.Options, "busy_limit", 0.5)
    scanner = fake("synthetic/flatbed-jpeg-only", faults=Faults(keep_job=True))
    assert probe(scanner, tmp_path, "--limit", 0) == 0
    (quirk,) = load_file(tmp_path / "devices/quirks/acme/one.candidate").quirks
    assert quirk.id == "delete-after-complete"


def test_the_feeder_runs_dry_without_anyone_there(fake: Fake, tmp_path: Path) -> None:
    only = ["--only", "source=feeder", "--only", "color=grey", "--only", "format=jpeg"]
    assert probe(fake(sheets=1), tmp_path, *only) == 0
    assert [r["outcome"] for r in rows(tmp_path)] == ["completed", "feeder_empty"]


def test_with_someone_there(fake: Fake, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    scanner = fake(sheets=0)

    def person(prompt: str) -> str:
        if "cover" in prompt:
            scanner.load(1)
            scanner.faults.cover_open = True
        else:
            scanner.load(0 if "Take" in prompt else 2)
        return ""

    monkeypatch.setattr("builtins.input", person)
    only = ["--only", "source=feeder", "--only", "color=grey", "--only", "format=jpeg"]
    assert probe(scanner, tmp_path, *only, "--interactive") == 0
    assert {r["outcome"] for r in rows(tmp_path)} == {"completed"}
    fixture = load_fixture(tmp_path / "fixtures/acme/one")
    assert fixture.faults == ("busy", "cancel", "cover_open", "feeder_empty")


def test_soak(fake: Fake, tmp_path: Path) -> None:
    scanner = fake(sheets=1, auto_reload=True)
    only = ["--only", "resolution=150", "--only", "format=jpeg"]
    assert probe(scanner, tmp_path, "--soak", 5, *only) == 0
    assert [r["outcome"] for r in rows(tmp_path, "reliability.csv")] == ["completed"] * 5
    assert probe(fake(faults=Faults(jam_after=1)), tmp_path, "--soak", 2, *only) == 1


def test_wrong_usage(fake: Fake, tmp_path: Path) -> None:
    assert probe(fake(), tmp_path, "--dry-run", "--only", "size=a4") == 1
    assert main(["127.0.0.1:9", "--root", str(tmp_path), "--backend", "none"]) == 1


def test_scrubbing_keeps_different_things_different() -> None:
    scrubber = Scrubber(["VNB3K12345", "", "x"])
    one, two = "a0000000-1111-2222-3333-444444444444", "b0000000-1111-2222-3333-444444444444"
    text = scrubber.text(
        f"{one} {two} {one.upper()} vnb3k12345 10.0.0.7 AA:bb:CC:00:11:22 NPI5F.local 2.63"
    )
    first, second, third, *rest = text.split()
    assert first == third != second
    assert rest == ["SCRUBBED", "192.0.2.1", "02:00:00:00:00:00", "device.local", "2.63"]
