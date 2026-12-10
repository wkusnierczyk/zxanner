"""The installer, with a `uv` that only notes what it was asked."""

import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
OURS = ("cli", "core", "device", "escl", "service", "sane")


def install(tmp_path: Path, *more: str, versions: tuple[str, ...] = ("0.6.0",)) -> list[str]:
    wheels = tmp_path / "wheels"
    wheels.mkdir(exist_ok=True)
    for version in versions:
        for name in OURS:
            (wheels / f"zxanner_{name}-{version}-py3-none-any.whl").touch()
    tools = tmp_path / "bin"
    tools.mkdir(exist_ok=True)
    asked = tmp_path / "asked"
    uv = tools / "uv"
    uv.write_text(
        f'#!/bin/sh\n[ "$2" = dir ] && {{ echo {tmp_path}/tools; exit; }}\n'
        f'printf "%s\\n" "$@" > {asked}\n'
    )
    uv.chmod(0o755)
    # Without the system's own service manager, whatever machine this runs on.
    nobody = tools / "systemctl"
    nobody.write_text("#!/bin/sh\nexit 1\n")
    nobody.chmod(0o755)
    environment = os.environ | {"PATH": f"{tools}:{os.environ['PATH']}"}
    subprocess.run(
        [ROOT / "deploy/install.sh", wheels, *more],
        env=environment,
        check=True,
        capture_output=True,
    )
    return asked.read_text().splitlines()


def test_our_packages_are_never_looked_for_by_name(tmp_path: Path) -> None:
    asked = install(tmp_path)
    assert not {"--find-links", "--index", "--extra-index-url"} & set(asked)
    wheels = [Path(a) for a in asked if a.endswith(".whl")]
    assert {w.name.split("-")[0] for w in wheels} == {
        "zxanner_cli", "zxanner_core", "zxanner_device", "zxanner_escl", "zxanner_service",
    }  # fmt: skip
    assert all(w.is_absolute() for w in wheels)
    names = [a for a, before in zip(asked[1:], asked, strict=False) if before == "--with"]
    assert all(name.endswith(".whl") for name in names)


def test_every_package_we_depend_on_is_one_the_installer_names() -> None:
    """A new package of ours that the installer does not know would be taken from PyPI."""
    script = (ROOT / "deploy/install.sh").read_text()
    for project in (ROOT / "packages").iterdir():
        if (project / "pyproject.toml").is_file():
            assert project.name.removeprefix("zxanner-") in script, project.name


@pytest.mark.parametrize("asked_for", [True, False])
def test_sane_comes_when_asked_for_and_stays(tmp_path: Path, asked_for: bool) -> None:
    if not asked_for:  # it is there from before
        python = tmp_path / "tools/zxanner-cli/bin/python"
        python.parent.mkdir(parents=True)
        python.write_text("#!/bin/sh\nexit 0\n")
        python.chmod(0o755)
    assert any("zxanner_sane" in a for a in install(tmp_path, *(["sane"] if asked_for else [])))


def test_the_newest_release_in_the_folder_is_taken_whole(tmp_path: Path) -> None:
    asked = install(tmp_path, versions=("0.9.0", "0.10.0"))
    assert {Path(a).name.split("-")[1] for a in asked if a.endswith(".whl")} == {"0.10.0"}
