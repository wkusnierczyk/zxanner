"""The workspace's one version, kept in every released package's `pyproject.toml`.

python tools/version.py                 print it
python tools/version.py set 0.2.0       set it everywhere (then run `uv lock`)
python tools/version.py check [TAG]     fail unless the packages agree, the notes exist for a
                                        version that is no development one, and TAG is `v<version>`
"""

from __future__ import annotations

import re
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LINE = re.compile(r'^version = "([^"]*)"$', re.MULTILINE)
VERSION = re.compile(r"\d+\.\d+\.\d+(\.dev\d+)?")


def files(root: Path) -> list[Path]:
    return sorted((root / "packages").glob("*/pyproject.toml"))


def versions(root: Path) -> dict[str, str]:
    projects = (tomllib.loads(f.read_text(encoding="utf-8"))["project"] for f in files(root))
    return {p["name"]: p["version"] for p in projects}


def set_version(root: Path, version: str) -> None:
    for file in files(root):
        text, count = LINE.subn(f'version = "{version}"', file.read_text(encoding="utf-8"), count=1)
        if not count:
            raise SystemExit(f"{file}: no version line")
        file.write_text(text, encoding="utf-8")


def check(root: Path, tag: str | None) -> list[str]:
    found = versions(root)
    if len(set(found.values())) != 1:
        return [f"the packages disagree: {found}"]
    version = next(iter(found.values()))
    problems: list[str] = []
    if not VERSION.fullmatch(version):
        problems.append(f"{version} is no version of the form 1.2.3 or 1.2.3.dev0")
    notes = root / "release-notes" / f"{version}.md"
    if ".dev" not in version and not notes.is_file():
        problems.append(f"no release notes at {notes.relative_to(root)}")
    if tag is not None and tag != f"v{version}":
        problems.append(f"the tag {tag} is not v{version}")
    return problems


def main(arguments: list[str], root: Path = ROOT) -> int:
    match arguments:
        case []:
            print(next(iter(versions(root).values())))
        case ["set", version] if VERSION.fullmatch(version):
            set_version(root, version)
        case ["check", *rest] if len(rest) <= 1:
            problems = check(root, rest[0] if rest else None)
            print("\n".join(problems), end="\n" if problems else "", file=sys.stderr)
            return 1 if problems else 0
        case _:
            print(__doc__, file=sys.stderr)
            return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
