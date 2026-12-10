"""What a stage is.

A stage is a small model: its fields are its parameters, and `apply` is a pure function of them, the
image and the device's stored data. Lengths are in mm, so that a recipe means the same at every
resolution and on the reduced proxy that a preview uses.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any, ClassVar, Final

from pydantic import Field
from zxanner_device.capabilities import Model

from zxanner_core.raster import Raster


class Outcome(StrEnum):
    APPLIED = "applied"
    #: It looked, and there was nothing to do.
    UNCHANGED = "unchanged"
    #: It could not do its work, says why in `code`, and let the image through.
    PASSED_THROUGH = "passed_through"
    DISABLED = "disabled"


class StageReport(Model):
    """What a stage did. `code` is a stable word for anything but plain success."""

    stage: str
    outcome: Outcome
    code: str = ""
    details: dict[str, Any] = Field(default_factory=dict)


@dataclass(frozen=True)
class Context:
    """What a stage may know beside the image."""

    #: The directory of the device the page came from, for profiles; `None` when there is none.
    device_folder: Path | None = None
    source: str = ""
    #: Another page as it was scanned, for a stage that puts several together.
    load: Callable[[str], Raster] | None = None


@dataclass(frozen=True)
class Result:
    raster: Raster
    outcome: Outcome = Outcome.APPLIED
    code: str = ""
    details: dict[str, Any] | None = None


class Stage(Model):
    """Subclasses set `stage` to a literal name and register with `@stage`."""

    #: Part of the hash of everything rendered: goes up when the result changes for the same input.
    version: ClassVar[int] = 1
    group: ClassVar[str] = ""
    #: Judges the page by detail that a reduced proxy has lost. A preview then runs it, and what comes
    #: before it, on the whole page, so that the preview and the export cannot disagree.
    needs_detail: ClassVar[bool] = False

    stage: str
    enabled: bool = Field(default=True, description="Whether the stage runs")

    def apply(self, raster: Raster, context: Context) -> Result:
        raise NotImplementedError

    def device_data(self, context: Context) -> list[Path]:
        """The device's files that the result depends on."""
        return []

    def fingerprint(self, context: Context) -> dict[str, Any]:
        """Everything but the image that decides the result."""
        data = {
            path.name: hashlib.sha256(path.read_bytes()).hexdigest()
            for path in self.device_data(context)
            if path.is_file()
        }
        return self.model_dump(mode="json") | {"#version": self.version, "#device": data}


STAGES: Final[dict[str, type[Stage]]] = {}


def stage[S: Stage](cls: type[S]) -> type[S]:
    """Registers a stage under its name."""
    name = cls.model_fields["stage"].default
    if name in STAGES:
        raise ValueError(f"two stages are called {name!r}")
    STAGES[name] = cls
    return cls


def unchanged(raster: Raster, code: str = "", /, **details: Any) -> Result:
    return Result(raster, Outcome.UNCHANGED, code, details)


def passed_through(raster: Raster, code: str, /, **details: Any) -> Result:
    return Result(raster, Outcome.PASSED_THROUGH, code, details)
