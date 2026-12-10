"""Device misbehaviour as data.

A quirk file says which devices it is for and how they depart from their protocol, in a closed
vocabulary of effects that this module implements. `devices/README.md` describes the format.
"""

from __future__ import annotations

import fnmatch
import os
import re
import sys
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Annotated, Any, Final, Literal

import yaml
from pydantic import BeforeValidator, Field, ValidationError

from zxanner_device.backend import DeviceDescriptor
from zxanner_device.capabilities import (
    Capabilities,
    DiscreteResolutions,
    Model,
    SettingProfile,
    SourceCapabilities,
)

DEVICES_ENV: Final = "ZXANNER_DEVICES"


class QuirkError(Exception):
    """A quirk file that does not load, or a quirk without its evidence."""


class AlwaysDelete(Model):
    always_delete_job_after_last_page: Literal[True]


class RetryBusy(Model):
    retry_busy_after_ms: int = Field(gt=0, le=60_000)
    max_retries: int = Field(gt=0, le=100)


class RetryWake(Model):
    retry_wake_after_ms: int = Field(gt=0, le=60_000)
    max_retries: int = Field(gt=0, le=100)


class OmitSettings(Model):
    omit_settings: tuple[str, ...] = Field(min_length=1)


class DropResolutions(Model):
    drop_resolutions: tuple[int, ...] = Field(min_length=1)
    source: str | None = None


def _bare_name(value: Any) -> Any:
    """An effect without parameters may be written as its name alone."""
    return {value: True} if isinstance(value, str) else value


type Effect = Annotated[
    AlwaysDelete | RetryBusy | RetryWake | OmitSettings | DropResolutions,
    BeforeValidator(_bare_name),
]


class Quirk(Model):
    id: str = Field(pattern=r"^[a-z0-9]+(-[a-z0-9]+)*$")
    effect: Effect
    evidence: str = Field(min_length=1)
    note: str = ""


_COMPARISON: Final = re.compile(r"^(>=|<=|==|!=|>|<)\s*(\S+)$")


class Match(Model):
    make: str
    model: str
    firmware: str = ""

    def model_post_init(self, _: Any) -> None:
        for part in self._comparisons():
            if not _COMPARISON.match(part):
                raise ValueError(f"firmware comparison {part!r} is not understood")

    def _comparisons(self) -> list[str]:
        return [part.strip() for part in self.firmware.split(",") if part.strip()]

    def matches(self, device: DeviceDescriptor) -> bool:
        make = device.make.casefold()
        model = device.model.casefold().removeprefix(make).strip()
        if self.make.casefold() != make:
            return False
        if not fnmatch.fnmatchcase(model, self.model.casefold().removeprefix(make).strip()):
            return False
        comparisons = self._comparisons()
        if not comparisons:
            return True
        # An unknown firmware satisfies no condition on it.
        return bool(device.firmware) and all(_holds(device.firmware, c) for c in comparisons)


class QuirkFile(Model):
    version: int = Field(ge=1)
    match: Match
    quirks: tuple[Quirk, ...] = Field(min_length=1)


class Retry(Model):
    after_ms: int
    max_retries: int


class DeviceQuirks(Model):
    """The quirks of one device, as a backend asks for them."""

    quirks: tuple[Quirk, ...] = ()

    @property
    def ids(self) -> tuple[str, ...]:
        """For the job's record, so that what was applied is visible."""
        return tuple(q.id for q in self.quirks)

    @property
    def delete_after_last_page(self) -> bool:
        return any(isinstance(q.effect, AlwaysDelete) for q in self.quirks)

    @property
    def busy_retry(self) -> Retry:
        for quirk in self.quirks:
            if isinstance(quirk.effect, RetryBusy):
                effect = quirk.effect
                return Retry(after_ms=effect.retry_busy_after_ms, max_retries=effect.max_retries)
        return Retry(after_ms=0, max_retries=0)

    @property
    def wake_retry(self) -> Retry:
        """Any device may be asleep, so there is a short bounded wait without a quirk as well."""
        for quirk in self.quirks:
            if isinstance(quirk.effect, RetryWake):
                effect = quirk.effect
                return Retry(after_ms=effect.retry_wake_after_ms, max_retries=effect.max_retries)
        return Retry(after_ms=1000, max_retries=3)

    @property
    def omitted_settings(self) -> frozenset[str]:
        effects = (q.effect for q in self.quirks)
        return frozenset(n for e in effects if isinstance(e, OmitSettings) for n in e.omit_settings)

    def correct(self, capabilities: Capabilities) -> Capabilities:
        """The capabilities without what the device declares but does not honour."""
        omitted = self.omitted_settings
        sources = tuple(self._correct_source(s, omitted) for s in capabilities.sources)
        extras = tuple(e for e in capabilities.extras if e.name not in omitted)
        return capabilities.model_copy(update={"sources": sources, "extras": extras})

    def _correct_source(
        self, source: SourceCapabilities, omitted: frozenset[str]
    ) -> SourceCapabilities:
        dropped = {
            dpi
            for q in self.quirks
            if isinstance(q.effect, DropResolutions) and q.effect.source in (None, source.name)
            for dpi in q.effect.drop_resolutions
        }
        profiles: list[SettingProfile] = []
        for profile in source.profiles:
            if not isinstance(profile.resolutions, DiscreteResolutions):
                profiles.append(profile)
                continue
            kept = tuple(
                r for r in profile.resolutions.values if r.x not in dropped and r.y not in dropped
            )
            if kept:
                resolutions = DiscreteResolutions(values=kept)
                profiles.append(profile.model_copy(update={"resolutions": resolutions}))
        if not profiles:
            raise QuirkError(f"the quirks {self.ids} leave {source.name} with no resolution")
        adjustments = tuple(a for a in source.adjustments if a.name not in omitted)
        return source.model_copy(update={"profiles": tuple(profiles), "adjustments": adjustments})


class QuirkBook:
    """Every quirk file under a directory."""

    def __init__(self, files: Iterable[QuirkFile] = ()) -> None:
        self.files = tuple(files)

    @classmethod
    def load(cls, devices: Path | None = None) -> QuirkBook:
        root = (devices or devices_root()) / "quirks"
        return cls(load_file(path) for path in sorted(root.rglob("*.yaml")))

    def for_device(self, device: DeviceDescriptor) -> DeviceQuirks:
        """A more specific file does not replace a general one: their quirks add up."""
        found: dict[str, Quirk] = {}
        for file in self.files:
            if file.match.matches(device):
                for quirk in file.quirks:
                    found.setdefault(quirk.id, quirk)
        return DeviceQuirks(quirks=tuple(found.values()))


def devices_root() -> Path:
    """Where the device data is: `$ZXANNER_DEVICES`, a checkout's `devices/`, or the package's own."""
    if configured := os.environ.get(DEVICES_ENV):
        return Path(configured)
    for parent in Path(__file__).resolve().parents:
        if (parent / "devices" / "quirks").is_dir():
            return parent / "devices"
    return Path(__file__).parent / "data"


def load_file(path: Path) -> QuirkFile:
    try:
        file = QuirkFile.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
    except (yaml.YAMLError, ValidationError) as error:
        raise QuirkError(f"{path}: {error}") from error
    ids = [q.id for q in file.quirks]
    if len(ids) != len(set(ids)):
        raise QuirkError(f"{path}: a quirk id is used twice")
    return file


def check(repository: Path) -> list[str]:
    """Every problem of the repository's quirk files, evidence that does not exist included."""
    problems: list[str] = []
    root = repository.resolve()
    for path in sorted((root / "devices" / "quirks").rglob("*.yaml")):
        try:
            file = load_file(path)
        except QuirkError as error:
            problems.append(str(error))
            continue
        for quirk in file.quirks:
            evidence = (root / quirk.evidence).resolve()
            if not evidence.is_relative_to(root) or not evidence.is_file():
                problems.append(f"{path}: {quirk.id}: no evidence at {quirk.evidence}")
    return problems


def _holds(firmware: str, comparison: str) -> bool:
    match = _COMPARISON.match(comparison)
    assert match is not None  # checked when the file was loaded
    operator, wanted = match.groups()
    ours, theirs = _version(firmware), _version(wanted)
    return {
        ">=": ours >= theirs,
        "<=": ours <= theirs,
        "==": ours == theirs,
        "!=": ours != theirs,
        ">": ours > theirs,
        "<": ours < theirs,
    }[operator]


def _version(text: str) -> tuple[tuple[int, int, str], ...]:
    """Runs of digits compare as numbers and the rest as text; trailing zeros do not count."""
    parts = [
        (1, int(run), "") if run.isdigit() else (0, 0, run.lower())
        for run in re.findall(r"\d+|[A-Za-z]+", text)
    ]
    while parts and parts[-1] == (1, 0, ""):
        parts.pop()
    return tuple(parts)


def main(arguments: Sequence[str]) -> int:
    if len(arguments) != 2 or arguments[0] != "check":
        print("usage: python -m zxanner_device.quirks check <repository>", file=sys.stderr)
        return 2
    problems = check(Path(arguments[1]))
    for problem in problems:
        print(problem, file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
