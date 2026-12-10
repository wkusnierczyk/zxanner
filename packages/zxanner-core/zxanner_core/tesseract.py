"""Runs Tesseract, the one outside program the pipeline uses. Everything works without it but OCR and
finding a page's orientation, and those say that it is missing."""

from __future__ import annotations

import os
import shutil
import subprocess
from functools import lru_cache
from typing import Final

TIMEOUT: Final = 300


class TesseractError(Exception):
    pass


@lru_cache(maxsize=1)
def version() -> str | None:
    """`None` when Tesseract is not installed."""
    if shutil.which("tesseract") is None:
        return None
    result = subprocess.run(["tesseract", "--version"], capture_output=True, text=True, check=False)
    lines = (result.stdout or result.stderr).splitlines()
    return lines[0].removeprefix("tesseract ").strip() if lines else "unknown"


@lru_cache(maxsize=1)
def languages() -> frozenset[str]:
    if version() is None:
        return frozenset()
    result = subprocess.run(
        ["tesseract", "--list-langs"], capture_output=True, text=True, check=False
    )
    return frozenset(line.strip() for line in result.stdout.splitlines()[1:] if line.strip())


def run(image: bytes, *arguments: str) -> bytes:
    """Feeds an image to Tesseract and returns what it prints."""
    # One thread: its answers must not depend on how many cores the machine has.
    environment = os.environ | {"OMP_THREAD_LIMIT": "1"}
    try:
        result = subprocess.run(
            ["tesseract", "stdin", "stdout", *arguments],
            input=image,
            capture_output=True,
            timeout=TIMEOUT,
            env=environment,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise TesseractError(str(error)) from error
    if result.returncode:
        raise TesseractError(result.stderr.decode(errors="replace").strip())
    return result.stdout
