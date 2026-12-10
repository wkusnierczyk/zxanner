import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))
import version


@pytest.fixture
def tree(tmp_path: Path) -> Path:
    for name in ("one", "two"):
        folder = tmp_path / "packages" / name
        folder.mkdir(parents=True)
        text = f'[project]\nname = "{name}"\nversion = "0.1.0.dev0"\ndependencies = ["x>=2"]\n'
        (folder / "pyproject.toml").write_text(text)
    (tmp_path / "release-notes").mkdir()
    return tmp_path


def test_the_repository_is_consistent() -> None:
    assert version.check(version.ROOT, None) == []


def test_setting_and_printing(tree: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert version.main(["set", "0.2.0"], tree) == 0
    assert version.main([], tree) == 0
    assert capsys.readouterr().out == "0.2.0\n"
    assert version.versions(tree) == {"one": "0.2.0", "two": "0.2.0"}


def test_a_release_needs_notes_and_the_right_tag(tree: Path) -> None:
    assert version.main(["check"], tree) == 0
    version.set_version(tree, "0.2.0")
    assert version.main(["check"], tree) == 1
    (tree / "release-notes" / "0.2.0.md").write_text("notes")
    assert version.main(["check", "v0.2.0"], tree) == 0
    assert version.main(["check", "v0.2.1"], tree) == 1


def test_packages_that_disagree(tree: Path) -> None:
    file = tree / "packages" / "one" / "pyproject.toml"
    file.write_text(file.read_text().replace("0.1.0.dev0", "0.1.1"))
    assert "disagree" in version.check(tree, None)[0]


def test_wrong_usage(tree: Path) -> None:
    assert version.main(["set", "latest"], tree) == 2
