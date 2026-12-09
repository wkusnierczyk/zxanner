"""Fixture sets on disk. `fixtures/README.md` describes the format."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml


@dataclass(frozen=True)
class Recording:
    """One recorded job: what was asked, and what the device delivered for it."""

    name: str
    settings: dict[str, Any]
    pages: tuple[dict[str, Any], ...]

    def matches(self, asked: dict[str, Any]) -> bool:
        # JSON has no tuples, so the resolution is a list on one side only.
        return all(_plain(asked.get(key)) == _plain(v) for key, v in self.settings.items())


@dataclass(frozen=True)
class Fixture:
    path: Path
    protocol: str
    provenance: str
    faults: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    recordings: tuple[Recording, ...] = field(default=(), repr=False)

    @property
    def name(self) -> str:
        return "/".join(self.path.parts[-2:])

    def read(self, file: str) -> bytes:
        return (self.path / file).read_bytes()


def fixtures_root() -> Path:
    """`$ZXANNER_FIXTURES`, or the checkout's `fixtures/`."""
    if configured := os.environ.get("ZXANNER_FIXTURES"):
        return Path(configured)
    for parent in Path(__file__).resolve().parents:
        if (parent / "fixtures" / "README.md").is_file():
            return parent / "fixtures"
    raise FileNotFoundError("no fixtures/ above this file; set ZXANNER_FIXTURES")


def load_fixture(path: Path | str) -> Fixture:
    """From a directory, or from a name such as `synthetic/flatbed-adf`."""
    folder = Path(path)
    if not (folder / "meta.yaml").is_file():
        folder = fixtures_root() / path
    meta = yaml.safe_load((folder / "meta.yaml").read_text(encoding="utf-8"))
    if meta["provenance"] not in ("recorded", "synthetic"):
        raise ValueError(f"{folder}: provenance is neither recorded nor synthetic")
    jobs = sorted((folder / "jobs").glob("*.json"))
    return Fixture(
        path=folder,
        protocol=meta["protocol"],
        provenance=meta["provenance"],
        faults=tuple(meta.get("faults", ())),
        warnings=tuple(meta.get("warnings", ())),
        recordings=tuple(_recording(job) for job in jobs),
    )


def find_fixtures(protocol: str) -> list[Fixture]:
    metas = sorted(fixtures_root().glob("*/*/meta.yaml"))
    found = (load_fixture(meta.parent) for meta in metas)
    return [fixture for fixture in found if fixture.protocol == protocol]


def _plain(value: Any) -> Any:
    return [_plain(v) for v in value] if isinstance(value, (list, tuple)) else value


def _recording(path: Path) -> Recording:
    data = json.loads(path.read_text(encoding="utf-8"))
    return Recording(path.stem, data["settings"], tuple(data["pages"]))
