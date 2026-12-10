import json
import sys
from pathlib import Path

import pytest
from cli_bench import Fake, zx
from fake_scanner import Sheet
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from bench.color_target import reference_file, reference_lab, scan_of_target


def test_from_a_target_on_the_glass_to_corrected_colours(fake: Fake, tmp_path: Path) -> None:
    lab = reference_lab()
    (tmp_path / "target.txt").write_text(reference_file(lab))
    glass = Image.fromarray(scan_of_target(lab, dpi=150)[0].pixels)
    scanner = fake(platen=Sheet.from_image(glass, 150))
    code, out, err = zx("scan", scanner.address, "--resolution", 150, "--color", "color")
    assert code == 0, err
    page = out.strip()
    code, out, err = zx("profile", "make", page, "--reference", tmp_path / "target.txt", "--json")
    assert code == 0, err
    report = json.loads(out)
    assert report["source"] == "flatbed"
    assert report["after_mean"] < 1.5 < 5 < report["before_mean"]
    assert "on colours it has not seen" in zx("profile", "list", scanner.address)[1]
    _, _, err = zx("process", page, "--recipe", "photo-color", "--out", tmp_path)
    assert "color_profile: applied" in err
    assert zx("profile", "delete", scanner.address, "flatbed")[0] == 0
    _, _, err = zx("process", page, "--recipe", "photo-color", "--out", tmp_path)
    assert "color_profile: passed_through (no_device_profile)" in err
    code, _, err = zx("profile", "delete", scanner.address, "flatbed")
    assert (code, err.startswith("profile_not_found")) == (1, True)


@pytest.mark.parametrize("text", ["not a reference", ""])
def test_a_wrong_reference(fake: Fake, tmp_path: Path, text: str) -> None:
    (tmp_path / "target.txt").write_text(text)
    page = zx("scan", fake().address, "--resolution", 75)[1].strip()
    code, _, err = zx("profile", "make", page, "--reference", tmp_path / "target.txt")
    assert (code, err.startswith("reference_invalid")) == (1, True)


def test_a_page_without_a_target(fake: Fake, tmp_path: Path) -> None:
    (tmp_path / "target.txt").write_text(reference_file(reference_lab()))
    page = zx("scan", fake().address, "--resolution", 75)[1].strip()
    code, _, err = zx("profile", "make", page, "--reference", tmp_path / "target.txt")
    assert (code, err.startswith("target_not_found")) == (1, True)
