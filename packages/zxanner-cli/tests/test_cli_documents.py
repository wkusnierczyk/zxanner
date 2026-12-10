import json
import sys
from pathlib import Path

import pikepdf
import pytest
from cli_bench import Fake, zx
from fake_scanner import Faults, photo_sheet, text_sheet
from zxanner_core import tesseract


@pytest.fixture
def person(monkeypatch: pytest.MonkeyPatch) -> None:
    """Someone is at the terminal."""
    from zxanner_cli import main

    monkeypatch.setattr(main, "_someone_there", lambda: True)


def scan(*arguments: object) -> dict[str, object]:
    code, out, err = zx(*arguments, "--json")
    assert code == 0, err + out
    found: dict[str, object] = json.loads(out)
    return found


def test_from_a_preset_to_a_searchable_pdf(fake: Fake, tmp_path: Path) -> None:
    address = fake("duplex-adf", sheets=2).address
    code, out, err = zx(
        "scan", address, "--preset", "contract", "--name", "Lease", "--export", tmp_path
    )
    assert code == 0, err
    assert "feeder_duplex, grey 8-bit, 300 dpi, image/png" in err
    path = Path(out.splitlines()[-1])
    assert path == tmp_path / "Lease.pdf"
    with pikepdf.open(path) as pdf:
        assert len(pdf.pages) == 4
        assert b"<zx:Preset>contract</zx:Preset>" in pdf.Root.Metadata.read_bytes()
        assert ("/Text" in pdf.pages[0].obj.Resources.XObject) == (tesseract.version() is not None)
    code, out, _ = zx("docs", "list")
    assert "Lease, 4 page(s)" in out


def test_a_preset_the_device_cannot_do(fake: Fake) -> None:
    address = fake("flatbed-jpeg-only").address
    code, _, err = zx("scan", address, "--preset", "contract")
    assert code == 3
    assert "preset_unresolvable" in err
    assert "closest: flatbed, color, 300 dpi, image/jpeg" in err
    code, out, _ = zx("presets", "resolve", "contract", "--device", address, "--json")
    assert (code, json.loads(out)["code"]) == (3, "preset_unresolvable")


def test_presets_and_recipes() -> None:
    assert "contract@1" in zx("presets", "list")[1]
    assert "300 dpi (200 to 400)" in zx("presets", "show", "contract")[1]
    assert "document-clean@1" in zx("recipes", "list")[1]
    code, _, err = zx("presets", "show", "nothing")
    assert (code, err.startswith("preset_not_found")) == (1, True)


def test_resolving_shows_why(fake: Fake) -> None:
    code, out, _ = zx("presets", "resolve", "contract", "-d", fake().address)
    assert code == 0
    assert out.startswith("manual_duplex: feeder, grey 8-bit, 300 dpi, image/png")
    assert "the feeder reads one side only" in out


def test_options_beside_a_preset_win(fake: Fake) -> None:
    found = scan("scan", fake().address, "--preset", "receipt", "--resolution", 150)
    request = found["jobs"][0]["request"]  # type: ignore[index]
    assert (request["resolution"]["x"], request["color"]) == (150, "grey")
    assert found["document"]["recipe"] == "receipt@1"  # type: ignore[index]


def test_process_and_export_again(fake: Fake, tmp_path: Path) -> None:
    found = scan("scan", fake().address, "--resolution", 150, "--name", "Page")
    document = str(found["document"]["id"])  # type: ignore[index]
    code, out, err = zx("process", document, "--recipe", "document-bw", "--out", tmp_path)
    assert code == 0, err
    assert Path(out.strip()).is_file()
    assert "binarise: applied" in err
    for format, suffix in (("pdfa", ".pdf"), ("tiff", ".tif"), ("png", ".png")):
        code, out, err = zx("export", document, "--format", format, "--dest", tmp_path / format)
        assert code == 0, err
        assert Path(out.strip()).name == f"Page{suffix}"
    code, out, _ = zx("docs", "show", document)
    assert out.splitlines()[0] == f"{document}  Page"
    assert zx("export", document, "--format", "gif")[0] == 2
    code, _, err = zx("export", "nope")
    assert (code, err.startswith("document_not_found")) == (1, True)


@pytest.mark.here_only
def test_the_default_destination_and_a_named_one(fake: Fake, data: Path, tmp_path: Path) -> None:
    document = str(scan("scan", fake().address, "--resolution", 75)["document"]["id"])  # type: ignore[index]
    assert Path(zx("export", document)[1].strip()).parent == data / "exports"
    (data / "config.yaml").write_text(f"destinations: {{archive: {tmp_path / 'archive'}}}\n")
    assert Path(zx("export", document, "--to", "archive")[1].strip()).parent.name == "archive"
    code, _, err = zx("export", document, "--to", "moon")
    assert (code, err.strip()) == (
        1,
        "destination_not_found: no destination 'moon'; there is archive",
    )
    (data / "config.yaml").write_text("destinations: {archive: somewhere}\n")
    assert zx("export", document)[0] == 1


def test_manual_duplex_with_a_person(fake: Fake, person: None) -> None:
    scanner = fake(sheets=2, maker=lambda n: text_sheet(f"Front {n}"), auto_reload=True)
    code, _, err = zx("duplex", scanner.address, "--resolution", 150, typed="y\n")
    assert code == 0, err
    assert "Turn the stack over" in err
    assert err.splitlines()[-1].endswith("4 page(s)")


def test_manual_duplex_in_two_steps(fake: Fake) -> None:
    scanner = fake(sheets=3)
    first = scan("duplex", scanner.address, "--resolution", 150)["document"]
    assert len(first["duplex"]["fronts"]) == 3  # type: ignore[index]
    document = str(first["id"])  # type: ignore[index]
    scanner.load(2)
    again = ["duplex", scanner.address, "--resolution", 150, "--continue", document]
    code, _, err = zx(*again)
    assert code == 1
    assert "duplex_count_mismatch: 3 fronts but 2 backs" in err
    assert "waiting: 3 front(s), 2 back(s)" in zx("docs", "show", document)[1]
    scanner.load(3)
    assert len(scan(*again)["document"]["pages"]) == 6  # type: ignore[index]


def test_a_jam_with_a_person(fake: Fake, person: None, monkeypatch: pytest.MonkeyPatch) -> None:
    import typer

    scanner = fake(sheets=3, faults=Faults(jam_after=1))

    def confirm(text: str, **_: object) -> bool:
        assert "Put it right" in text
        scanner.clear_jam()
        return True

    monkeypatch.setattr(typer, "confirm", confirm)
    code, _, err = zx("batch", scanner.address, "--resolution", 150)
    assert code == 0, err
    assert "jam: paper is jammed in the feeder (1 page(s) kept in" in err
    assert err.splitlines()[-1].endswith("3 page(s)")


def test_split(fake: Fake, tmp_path: Path) -> None:
    scanner = fake(platen=photo_sheet(3))
    code, out, err = zx(
        "split", scanner.address, "--resolution", 150, "--name", "Trip", "--export", tmp_path
    )
    assert code == 0, err
    assert err.splitlines()[-1].endswith("3 page(s)") or "lossy" in err
    assert Path(out.splitlines()[-1]).name == "Trip.tif"


def test_several_regions_on_a_device_that_takes_one(fake: Fake) -> None:
    scanner = fake()
    regions = ["--region", "0,0,50,50", "--region", "60,0,50,50"]
    found = scan("scan", scanner.address, "--resolution", 150, *regions)
    assert len(found["jobs"]) == len(scanner.jobs) == 2  # type: ignore[arg-type]
    assert len(found["document"]["pages"]) == 2  # type: ignore[index]


@pytest.mark.here_only
def test_maintenance(fake: Fake, data: Path) -> None:
    scan("scan", fake().address, "--resolution", 75)
    assert "1 page(s), all as stored" in zx("maintenance", "verify")[1]
    assert zx("maintenance", "reindex")[1].strip() == "1 page(s)"
    assert zx("maintenance", "clear-cache")[0] == 0
    assert zx("maintenance", "delete-unused")[1] == ""
    for file in (data / "documents").iterdir():
        file.unlink()
    zx("maintenance", "reindex")
    assert "would be deleted" in zx("maintenance", "delete-unused")[2]
    assert zx("maintenance", "delete-unused", "--yes")[0] == 0
    assert list((data / "masters").iterdir()) == []


def test_the_command_is_installed() -> None:
    assert Path(sys.executable).with_name("zx").exists()


def test_a_destination_on_the_service(fake: Fake, data: Path) -> None:
    document = str(scan("scan", fake().address, "--resolution", 75)["document"]["id"])  # type: ignore[index]
    assert Path(zx("export", document, "--to", "exports")[1].strip()).parent == data / "exports"


@pytest.mark.here_only
def test_a_service_that_is_not_there(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ZXANNER_API", "http://127.0.0.1:9")
    code, _, err = zx("docs", "list")
    assert (code, err.startswith("service_unreachable")) == (1, True)
    assert zx("maintenance", "verify")[0] == 2


def test_averaging(fake: Fake, tmp_path: Path) -> None:
    scanner = fake(platen=photo_sheet(3))
    code, out, err = zx(
        "average", scanner.address, "--passes", 3, "--resolution", 75, "--export", tmp_path
    )
    assert code == 0, err
    assert len(scanner.jobs) == 3
    assert "average: applied" in err
    assert "scans 3" in err
    assert Path(out.splitlines()[-1]).suffix == ".tif"
    assert zx("average", scanner.address, "--passes", 1)[0] == 2
