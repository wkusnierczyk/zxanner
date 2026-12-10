"""`output = render(master, recipe)`: reproducible, and cached under the hash of what went in."""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path

from zxanner_core.raster import Raster, decode, encode_png
from zxanner_core.recipe import Recipe
from zxanner_core.records import PageRecord
from zxanner_core.stages import Context, Outcome, StageReport
from zxanner_core.stages.geometry import turn
from zxanner_core.storage import NotFound, Storage


@dataclass(frozen=True)
class Rendered:
    """`untouched` says that the pixels are still the master's own."""

    raster: Raster
    reports: tuple[StageReport, ...]
    untouched: bool
    digest: str


def apply(recipe: Recipe, raster: Raster, context: Context) -> tuple[Raster, list[StageReport]]:
    reports: list[StageReport] = []
    for stage in recipe.stages:
        if not stage.enabled:
            reports.append(StageReport(stage=stage.stage, outcome=Outcome.DISABLED))
            continue
        result = stage.apply(raster, context)
        raster = result.raster
        reports.append(
            StageReport(
                stage=stage.stage,
                outcome=result.outcome,
                code=result.code,
                details=result.details or {},
            )
        )
    return raster, reports


class Renderer:
    def __init__(self, storage: Storage) -> None:
        self.storage = storage

    def context(self, page: PageRecord) -> Context:
        folder = self.storage.device_folder(page.device.id)
        return Context(device_folder=folder, source=page.request.source)

    def digest(
        self, page: PageRecord, recipe: Recipe, *, rotate: int = 0, longest: int | None = None
    ) -> str:
        """Names the output without making it."""
        parts = [page.sha256, recipe.digest(self.context(page)), rotate, longest]
        dpi = page.request.resolution
        return hashlib.sha256(json.dumps([*parts, dpi.x, dpi.y]).encode()).hexdigest()

    def render(
        self, page: PageRecord, recipe: Recipe, *, rotate: int = 0, longest: int | None = None
    ) -> Rendered:
        """Runs the recipe on the master, then turns the page as the document has it.

        `longest` renders a proxy: the master is first reduced so that no side is longer.
        """
        raster = decode(self.storage.master(page), page.mime, page_dpi(page))
        if longest is not None:
            raster = raster.scaled(longest)
        result, reports = apply(recipe, raster, self.context(page))
        untouched = longest is None and all(r.outcome is not Outcome.APPLIED for r in reports)
        digest = self.digest(page, recipe, rotate=rotate, longest=longest)
        return Rendered(turn(result, rotate), tuple(reports), untouched and not rotate, digest)

    def cached(self, digest: str) -> Path:
        """An image made before, by its digest."""
        path = self.storage.root / "derived" / f"{digest}.png"
        if not digest.isalnum() or not path.is_file():
            raise NotFound("render", digest)
        return path

    def png(
        self, page: PageRecord, recipe: Recipe, *, rotate: int = 0, longest: int | None = None
    ) -> tuple[Path, tuple[StageReport, ...]]:
        """The rendered page as a file in the cache, made if it is not there."""
        digest = self.digest(page, recipe, rotate=rotate, longest=longest)
        image = self.storage.root / "derived" / f"{digest}.png"
        notes = image.with_suffix(".json")
        if image.is_file() and notes.is_file():
            stored = json.loads(notes.read_text(encoding="utf-8"))
            return image, tuple(StageReport.model_validate(r) for r in stored)
        rendered = self.render(page, recipe, rotate=rotate, longest=longest)
        _store(image, encode_png(rendered.raster))
        reports = [report.model_dump(mode="json") for report in rendered.reports]
        _store(notes, json.dumps(reports).encode())
        return image, rendered.reports


def page_dpi(page: PageRecord) -> tuple[float, float]:
    """What the page was really scanned at: what was asked for, unless the device delivered another.

    A length in mm would otherwise be wrong on such a page.
    """
    for warning in page.warnings:
        if warning.code == "delivered_resolution_mismatch" and isinstance(warning.delivered, dict):
            return float(warning.delivered["x"]), float(warning.delivered["y"])
    return float(page.request.resolution.x), float(page.request.resolution.y)


def _store(path: Path, data: bytes) -> None:
    handle, temporary = tempfile.mkstemp(dir=path.parent, suffix=".part")
    with os.fdopen(handle, "wb") as file:
        file.write(data)
    Path(temporary).replace(path)
