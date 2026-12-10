"""Finds the installed backends.

A backend package announces itself under the entry point group `zxanner.backends`: the entry's name
is the backend's, and its value a callable that takes the quirks and returns a `ScannerBackend`.
Nothing above the backend layer imports one.
"""

from __future__ import annotations

from collections.abc import Callable
from importlib.metadata import entry_points
from typing import Final

from zxanner_device.backend import ScannerBackend
from zxanner_device.errors import ErrorCode, ScannerError
from zxanner_device.quirks import QuirkBook

GROUP: Final = "zxanner.backends"

type BackendFactory = Callable[[QuirkBook], ScannerBackend]


def available() -> tuple[str, ...]:
    return tuple(sorted({entry.name for entry in entry_points(group=GROUP)}))


def load(name: str, quirks: QuirkBook) -> ScannerBackend:
    found = entry_points(group=GROUP, name=name)
    if not found:
        installed = ", ".join(available()) or "none"
        raise ScannerError(
            ErrorCode.BACKEND_MISSING, f"no backend {name!r} is installed (there is: {installed})"
        )
    try:
        factory: BackendFactory = next(iter(found)).load()
    except Exception as error:
        raise ScannerError(
            ErrorCode.BACKEND_MISSING,
            f"the backend {name!r} is installed but does not load: {error}",
        ) from error
    return factory(quirks)


def load_all(quirks: QuirkBook) -> tuple[dict[str, ScannerBackend], dict[str, ScannerError]]:
    """Every backend that loads, and why each of the others does not."""
    loaded: dict[str, ScannerBackend] = {}
    failed: dict[str, ScannerError] = {}
    for name in available():
        try:
            loaded[name] = load(name, quirks)
        except ScannerError as error:
            failed[name] = error
    return loaded, failed
