"""Makes a colour profile for a device, from a scan of a target and what its patches measure.

The profile belongs to one source of one device, and is used for no other.
"""

from __future__ import annotations

import csv
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from itertools import combinations_with_replacement, product
from pathlib import Path
from typing import Final

import numpy as np
from zxanner_device.capabilities import Model

from zxanner_core.color.cgats import patch_names, read_reference
from zxanner_core.color.icc import scanner_profile
from zxanner_core.color.science import curve, curved_to_lab, delta_e, lab_to_curved, srgb_to_lab
from zxanner_core.color.target import Corners, likeness_of, locate, read_patches
from zxanner_core.raster import Pixels
from zxanner_core.records import PageRecord
from zxanner_core.storage import NotFound, Storage, StorageError
from zxanner_core.workflows.photos import page_raster

NODES: Final = 33
FOLDS: Final = 10


class ProfileError(StorageError):
    pass


class ProfileReport(Model):
    """How good a profile is, in CIEDE2000 over the target's 264 patches."""

    device: str
    source: str
    page: str
    made: datetime
    corners: Corners
    #: How alike the patches and the reference looked: 1 is perfectly.
    likeness: float
    #: Taking the scan's colours for sRGB, which is what happens without a profile.
    before_mean: float
    before_max: float
    after_mean: float
    after_max: float
    #: The mean over patches that the profile was not made from, each judged by a profile made without it.
    #: This is what to expect of colours that are not on the target.
    held_out_mean: float


@dataclass(frozen=True)
class _Shape:
    degree: int
    gamma: float
    ridge: float


class _Model:
    """A polynomial from device RGB to the cube-root space under L*a*b*, where both are nearly straight."""

    def __init__(self, shape: _Shape, device: Pixels, lab: Pixels) -> None:
        self.shape = shape
        # Black and white hold the ends, with less say than a patch: no target reaches them.
        device = np.vstack([device, [[0, 0, 0], [1, 1, 1]]])
        curved = np.vstack([lab_to_curved(lab), curve(np.zeros((1, 3))), np.ones((1, 3))])
        weight = np.ones(len(device))
        weight[-2:] = 0.3
        terms = self._terms(device) * weight[:, None]
        penalty = np.eye(terms.shape[1]) * shape.ridge * len(device)
        penalty[:4, :4] = 0  # the straight part is free
        self._weights = np.linalg.solve(
            terms.T @ terms + penalty, terms.T @ (curved * weight[:, None])
        )

    def lab(self, device: Pixels) -> Pixels:
        found = curved_to_lab(self._terms(device) @ self._weights)
        found[..., 0] = np.clip(found[..., 0], 0, 100)
        found[..., 1:] = np.clip(found[..., 1:], -127, 127)
        return found

    def _terms(self, device: Pixels) -> Pixels:
        bent = curve(np.clip(device, 0, 1) ** self.shape.gamma)
        columns = [np.ones(len(bent)), *bent.T]
        for degree in range(2, self.shape.degree + 1):
            columns += [
                np.prod(bent[:, list(c)], axis=1)
                for c in combinations_with_replacement(range(3), degree)
            ]
        return np.stack(columns, axis=1)


def _held_out(shape: _Shape, device: Pixels, lab: Pixels) -> float:
    """The mean difference on patches that had no part in the model they are judged by."""
    folds = np.arange(len(device)) % FOLDS
    # Neighbours on the target are alike, so each fold takes patches from all over it.
    folds = folds[np.random.default_rng(1).permutation(len(device))]
    errors = []
    for fold in range(FOLDS):
        model = _Model(shape, device[folds != fold], lab[folds != fold])
        errors.append(delta_e(model.lab(device[folds == fold]), lab[folds == fold]))
    return float(np.concatenate(errors).mean())


def fit(device: Pixels, lab: Pixels) -> tuple[_Model, float]:
    """The shape that does best on patches it has not seen, then made from all of them."""
    shapes = [_Shape(*s) for s in product((1, 2, 3), (1.0, 1.4, 1.8, 2.2, 2.6), (1e-6, 1e-5, 1e-4))]
    scored = [(_held_out(shape, device, lab), i) for i, shape in enumerate(shapes)]
    error, best = min(scored)
    return _Model(shapes[best], device, lab), error


def make_profile(
    storage: Storage, page: PageRecord, reference: str, corners: Corners | None = None
) -> ProfileReport:
    """Makes the profile of the device and source that a page came from, in place of any before it."""
    patches = read_reference(reference)
    raster = page_raster(storage, page)
    if not raster.is_color:
        raise ProfileError("scan_not_color", "a colour profile needs a scan in colour")
    if corners is None:
        corners, likeness = locate(raster, patches)
    else:
        likeness = likeness_of(raster, corners, patches)
    device, _ = read_patches(raster, corners)
    lab = np.array([patches[name] for name in patch_names()])
    model, held_out = fit(device, lab)

    steps = np.linspace(0, 1, NODES)
    nodes = np.stack(np.meshgrid(steps, steps, steps, indexing="ij"), axis=-1).reshape(-1, 3)
    made = datetime.now(UTC).replace(microsecond=0)
    name = f"{page.device.make} {page.device.model}, {page.request.source}"
    data = scanner_profile(model.lab(nodes).reshape(NODES, NODES, NODES, 3), name, made)

    before, after = delta_e(srgb_to_lab(device), lab), delta_e(model.lab(device), lab)
    report = ProfileReport(
        device=page.device.id,
        source=page.request.source,
        page=page.id,
        made=made,
        corners=corners,
        likeness=round(likeness, 4),
        before_mean=round(float(before.mean()), 3),
        before_max=round(float(before.max()), 3),
        after_mean=round(float(after.mean()), 3),
        after_max=round(float(after.max()), 3),
        held_out_mean=round(held_out, 3),
    )
    _store(storage, report, data)
    return report


def profiles(storage: Storage, device: str) -> list[ProfileReport]:
    folder = storage.device_folder(device) / "icc"
    found = [p.read_text(encoding="utf-8") for p in sorted(folder.glob("*.json"))]
    return [ProfileReport.model_validate_json(text) for text in found]


def delete_profile(storage: Storage, device: str, source: str) -> None:
    folder = storage.device_folder(device) / "icc"
    report = next((p for p in profiles(storage, device) if p.source == source), None)
    if report is None:
        raise NotFound("profile", source)
    for suffix in (".icc", ".json"):
        (folder / f"{report.source}{suffix}").unlink(missing_ok=True)


def _store(storage: Storage, report: ProfileReport, data: bytes) -> None:
    folder = storage.device_folder(report.device)
    (folder / "icc").mkdir(parents=True, exist_ok=True)
    path = folder / "icc" / f"{report.source}.icc"
    _replace(path, data)
    _replace(path.with_suffix(".json"), (report.model_dump_json(indent=1) + "\n").encode())
    # Every one ever made, the latest last, so that a scanner's drift over the years can be seen.
    measured = folder / "measurements" / "color.csv"
    measured.parent.mkdir(parents=True, exist_ok=True)
    row = {k: v for k, v in json.loads(report.model_dump_json()).items() if k != "corners"}
    fresh = not measured.is_file()
    with measured.open("a", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, list(row), lineterminator="\n")
        if fresh:
            writer.writeheader()
        writer.writerow(row)


def _replace(path: Path, data: bytes) -> None:
    temporary = path.with_suffix(".part")
    temporary.write_bytes(data)
    temporary.replace(path)
