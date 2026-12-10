"""Text recognition, through Tesseract."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from zxanner_core import tesseract
from zxanner_core.raster import Raster, encode_png

#: Two-letter codes, as people write them, and Tesseract's own names. Its names are taken as well.
LANGUAGES: Final = {
    "cs": "ces", "da": "dan", "de": "deu", "en": "eng", "es": "spa", "et": "est", "fi": "fin",
    "fr": "fra", "hu": "hun", "it": "ita", "lt": "lit", "lv": "lav", "nl": "nld", "no": "nor",
    "pl": "pol", "pt": "por", "ro": "ron", "sk": "slk", "sl": "slv", "sv": "swe", "uk": "ukr",
}  # fmt: skip


@dataclass(frozen=True)
class Available:
    """What of the languages asked for can be used. `reason` is empty when all can."""

    usable: tuple[str, ...]
    missing: tuple[str, ...]
    reason: str = ""


def check_languages(wanted: tuple[str, ...]) -> Available:
    if tesseract.version() is None:
        return Available((), wanted, "ocr_unavailable")
    installed = tesseract.languages()
    usable = tuple(LANGUAGES.get(w, w) for w in wanted if LANGUAGES.get(w, w) in installed)
    missing = tuple(w for w in wanted if LANGUAGES.get(w, w) not in installed)
    return Available(usable, missing, "ocr_language_missing" if missing else "")


def text_layer(raster: Raster, languages: tuple[str, ...], cache: Path | None = None) -> bytes:
    """A PDF page of the raster's size that holds nothing but its text, invisible."""
    image = encode_png(_for_reading(raster))
    path = cache / f"{_digest(image, languages)}.text.pdf" if cache else None
    if path and path.is_file():
        return path.read_bytes()
    data = tesseract.run(image, *_arguments(raster, languages), "-c", "textonly_pdf=1", "pdf")
    if path:
        temporary = path.with_suffix(".part")
        temporary.write_bytes(data)
        temporary.replace(path)
    return data


def read_text(raster: Raster, languages: tuple[str, ...]) -> str:
    image = encode_png(_for_reading(raster))
    return tesseract.run(image, *_arguments(raster, languages)).decode()


def _arguments(raster: Raster, languages: tuple[str, ...]) -> tuple[str, ...]:
    return "-l", "+".join(languages), "--dpi", str(round(raster.dpi[0]))


def _for_reading(raster: Raster) -> Raster:
    if raster.bilevel:
        return raster
    return Raster(raster.grey(), raster.dpi)


def _digest(image: bytes, languages: tuple[str, ...]) -> str:
    key = json.dumps([hashlib.sha256(image).hexdigest(), languages, tesseract.version()])
    return hashlib.sha256(key.encode()).hexdigest()
