"""`output = render(master, recipe)`: reproducible, and cached under the hash of what went in."""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Final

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


#: Reduced pages kept in memory, a few MB each.
KEPT_PROXIES: Final = 8


class Renderer:
    def __init__(self, storage: Storage) -> None:
        self.storage = storage
        self._begun: dict[str, tuple[Raster, list[StageReport]]] = {}
        self._lock = threading.Lock()

    def context(self, page: PageRecord) -> Context:
        folder = self.storage.device_folder(page.device.id)
        # Pages never change, so a recipe that names one by its id says all there is to its digest.
        return Context(
            device_folder=folder,
            source=page.request.source,
            load=lambda other: self._master(self.storage.page(other)),
        )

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
        if longest is None:
            result, reports = apply(recipe, self._master(page), self.context(page))
        else:
            result, reports = self._proxy(page, recipe, longest)
        untouched = longest is None and all(r.outcome is not Outcome.APPLIED for r in reports)
        digest = self.digest(page, recipe, rotate=rotate, longest=longest)
        return Rendered(turn(result, rotate), tuple(reports), untouched and not rotate, digest)

    def _master(self, page: PageRecord) -> Raster:
        return decode(self.storage.master(page), page.mime, page_dpi(page))

    def _proxy(
        self, page: PageRecord, recipe: Recipe, longest: int
    ) -> tuple[Raster, list[StageReport]]:
        """Runs a recipe on a reduced page, after the stages that need every detail ran on the whole."""
        context = self.context(page)
        needing = [i for i, s in enumerate(recipe.stages, 1) if s.enabled and s.needs_detail]
        split = needing[-1] if needing else 0
        head = recipe.model_copy(update={"stages": recipe.stages[:split]})
        tail = recipe.model_copy(update={"stages": recipe.stages[split:]})
        # Kept, because someone trying out the later stages asks for the same beginning each time.
        key = self.digest(page, head, longest=longest)
        with self._lock:
            begun = self._begun.get(key)
        if begun is None:
            raster, reports = apply(head, self._master(page), context)
            begun = raster.scaled(longest), reports
            with self._lock:
                self._begun[key] = begun
                while len(self._begun) > KEPT_PROXIES:
                    self._begun.pop(next(iter(self._begun)))
        result, later = apply(tail, begun[0], context)
        # The digest leaves disabled stages out, so what was kept may have been made with others.
        done = iter([report for report in begun[1] if report.outcome is not Outcome.DISABLED])
        first = [
            next(done)
            if stage.enabled
            else StageReport(stage=stage.stage, outcome=Outcome.DISABLED)
            for stage in head.stages
        ]
        return result, [*first, *later]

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
