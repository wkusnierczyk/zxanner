"""Measures the pipeline on labelled pages and writes the results as CSV.

    python -m bench.measure [--out DIR] [--labelled DIR] [--check]

`--check` fails when a figure is worse than its bound, which is what CI asks.
"""

from __future__ import annotations

import argparse
import csv
import sys
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path
from typing import Any, Final

import numpy as np
from zxanner_core import ocr, tesseract
from zxanner_core.color.cgats import patch_names, read_reference
from zxanner_core.color.profile import fit
from zxanner_core.color.science import delta_e, srgb_to_lab
from zxanner_core.color.target import locate, read_patches
from zxanner_core.raster import decode
from zxanner_core.recipe import RecipeBook
from zxanner_core.render import apply
from zxanner_core.stages import STAGES, Context, Outcome
from zxanner_core.stages.document import BlankPage, ink
from zxanner_core.stages.geometry import skew

from bench.color_target import reference_file, reference_lab, scan_of_target
from bench.reference import Page, blank_pages, geometry_pages, text_pages, turned_pages

ROOT: Final = Path(__file__).resolve().parent.parent
#: The figure, whether it must be at most or at least the bound, and the bound.
BOUNDS: Final = {
    "deskew_residual_median": ("at most", 0.05),
    "deskew_residual_max": ("at most", 0.15),
    "orientation_wrong": ("at most", 0.0),
    "orientation_found": ("at least", 0.85),
    "blank_precision": ("at least", 0.95),
    "blank_recall": ("at least", 0.95),
    "color_before": ("at least", 5.0),
    "color_after": ("at most", 1.0),
    "color_held_out": ("at most", 1.5),
    "ocr_accuracy_en": ("at least", 0.97),
    "ocr_accuracy_de": ("at least", 0.97),
    "ocr_accuracy_pl": ("at least", 0.97),
}

type Rows = list[dict[str, Any]]


def geometry(pages: Iterable[Page]) -> tuple[Rows, dict[str, float]]:
    rows: Rows = []
    limit = STAGES["deskew"].model_fields["max_angle"].default
    for page in pages:
        assert page.angle is not None
        found, certainty = skew(page.raster, limit)
        residual = abs(found - page.angle)
        rows.append(
            {
                "page": page.name,
                "true_angle": page.angle,
                "found_angle": round(found, 3),
                "residual": round(residual, 3),
                "certainty": round(certainty, 1),
            }
        )
    residuals = [row["residual"] for row in rows]
    return rows, {
        "deskew_residual_median": float(np.median(residuals)),
        "deskew_residual_max": float(max(residuals)),
    }


def orientation(pages: Iterable[Page]) -> tuple[Rows, dict[str, float]]:
    """A page turned the wrong way is worse than one left as it lies, so the two are counted apart."""
    rows: Rows = []
    stage = STAGES["auto_orient"]()  # type: ignore[call-arg]
    for page in pages:
        assert page.turned is not None
        result = stage.apply(page.raster, Context())
        details = result.details or {}
        by = details.get("degrees", 0) if result.outcome is Outcome.APPLIED else 0
        left = (page.turned + by) % 360
        rows.append(
            {
                "page": page.name,
                "lies": page.turned,
                "turned_by": by,
                "right": left == 0,
                "wrong": by != 0 and left != 0,
                "confidence": details.get("confidence", ""),
                "said": result.code,
                "tesseract": tesseract.version(),
            }
        )
    return rows, {
        "orientation_wrong": sum(row["wrong"] for row in rows) / len(rows),
        "orientation_found": sum(row["right"] for row in rows) / len(rows),
    }


def color(_pages: Iterable[Page]) -> tuple[Rows, dict[str, float]]:
    """CIEDE2000 over a target's patches, taken for sRGB as they come, and by the profile made from them.

    Held out is each patch judged by a profile made without it: what to expect of any other colour.
    """
    lab = reference_lab()
    raster, _ = scan_of_target(lab)
    reference = read_reference(reference_file(lab))
    corners, _ = locate(raster, reference)
    device, _ = read_patches(raster, corners)
    model, held_out = fit(device, lab)
    before, after = delta_e(srgb_to_lab(device), lab), delta_e(model.lab(device), lab)
    rows: Rows = [
        {"patch": name, "before": round(float(b), 3), "after": round(float(a), 3)}
        for name, b, a in zip(patch_names(), before, after, strict=True)
    ]
    figures = {"before": float(before.mean()), "after": float(after.mean()), "held_out": held_out}
    return rows, {f"color_{name}": value for name, value in figures.items()}


def blank(pages: Iterable[Page]) -> tuple[Rows, dict[str, float]]:
    rows: Rows = []
    for page in pages:
        found = ink(page.raster)
        rows.append(
            {
                "page": page.name,
                "blank": page.blank,
                "found_blank": found < BlankPage().threshold,
                "ink_percent": round(found, 4),
            }
        )
    flagged = [row for row in rows if row["found_blank"]]
    truly = [row for row in rows if row["blank"]]
    right = sum(bool(row["blank"]) for row in flagged)
    return rows, {
        "blank_precision": right / len(flagged) if flagged else 0.0,
        "blank_recall": right / len(truly) if truly else 0.0,
    }


def reading(pages: Iterable[Page]) -> tuple[Rows, dict[str, float]]:
    """Through the `document-clean` recipe, since that is how text gets to OCR."""
    rows: Rows = []
    recipe = RecipeBook().get("document-clean")
    for page in pages:
        assert page.text is not None
        assert page.language is not None
        raster, _ = apply(recipe, page.raster, Context())
        languages = ocr.check_languages((page.language,)).usable
        if not languages:
            raise SystemExit(f"Tesseract has no language data for {page.language}")
        wanted, read = _plain(page.text), _plain(ocr.read_text(raster, languages))
        errors = distance(wanted, read)
        rows.append(
            {
                "page": page.name,
                "language": page.language,
                "characters": len(wanted),
                "errors": errors,
                "accuracy": round(max(1 - errors / len(wanted), 0), 4),
                "tesseract": tesseract.version(),
            }
        )
    figures = {}
    for language in dict.fromkeys(row["language"] for row in rows):
        mine = [row for row in rows if row["language"] == language]
        errors, total = (sum(row[key] for row in mine) for key in ("errors", "characters"))
        figures[f"ocr_accuracy_{language}"] = 1 - errors / total
    return rows, figures


def _plain(text: str) -> str:
    """Line breaks are no part of what was read, and a hyphen at a line's end is the typesetter's."""
    return " ".join(text.split())


def distance(one: str, two: str) -> int:
    """The least number of characters to insert, delete or change (Levenshtein)."""
    row = list(range(len(two) + 1))
    for i, a in enumerate(one, 1):
        previous, row[0] = row[0], i
        for j, b in enumerate(two, 1):
            previous, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, previous + (a != b))
    return row[-1]


def labelled(folder: Path) -> Iterator[Page]:
    """Real scans with `labels.csv`: file, dpi, and any of angle, turned, blank, language, text (a file)."""
    kinds = {
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".tif": "image/tiff",
        ".pdf": "application/pdf",
    }
    with (folder / "labels.csv").open(encoding="utf-8") as file:
        for row in csv.DictReader(file):
            path = folder / row["file"]
            dpi = float(row["dpi"])
            text = row.get("text")
            yield Page(
                name=row["file"],
                raster=decode(path.read_bytes(), kinds[path.suffix.lower()], (dpi, dpi)),
                angle=float(row["angle"]) if row.get("angle") else None,
                turned=int(row["turned"]) if row.get("turned") else None,
                blank=row["blank"].lower() in ("1", "true", "yes") if row.get("blank") else None,
                language=row.get("language") or None,
                text=(folder / text).read_text(encoding="utf-8") if text else None,
            )


def main(arguments: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="bench", description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--out", type=Path, default=ROOT / "bench/results/synthetic/reference")
    parser.add_argument("--labelled", type=Path, help="measure these scans instead")
    parser.add_argument("--check", action="store_true", help="fail when a figure misses its bound")
    options = parser.parse_args(arguments)

    given = list(labelled(options.labelled)) if options.labelled else None
    figures: dict[str, float] = {}
    sets: tuple[tuple[str, Callable[..., Any], Callable[[], Iterable[Page]], str], ...] = (
        ("geometry", geometry, geometry_pages, "angle"),
        ("orientation", orientation, turned_pages, "turned"),
        ("blank", blank, blank_pages, "blank"),
        ("color", color, lambda: (), ""),
        ("ocr", reading, text_pages, "text"),
    )
    for name, measure, drawn, label in sets:
        if given is not None and not label:
            continue  # a device's colours are measured by `zx profile make`
        pages = drawn() if given is None else [p for p in given if getattr(p, label) is not None]
        rows, found = measure(pages) if given is None or pages else ([], {})
        if rows:
            write(options.out / f"{name}.csv", rows)
        figures |= found

    failed = False
    for name, value in figures.items():
        sense, bound = BOUNDS[name]
        good = value <= bound if sense == "at most" else value >= bound
        failed |= not good
        print(f"{name:24} {value:.4f}  ({sense} {bound}){'' if good else '  MISSED'}")
    return 1 if failed and options.check else 0


def write(path: Path, rows: Rows) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
