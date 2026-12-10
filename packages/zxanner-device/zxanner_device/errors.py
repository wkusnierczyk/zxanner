"""The typed errors every backend raises.

A backend attaches what its protocol said as `backend_detail`; it never replaces the shared code.
"""

from __future__ import annotations

from collections.abc import Mapping
from enum import StrEnum
from typing import Any


class ErrorCode(StrEnum):
    BUSY = "busy"
    FEEDER_EMPTY = "feeder_empty"
    JAM = "jam"
    COVER_OPEN = "cover_open"
    TIMEOUT = "timeout"
    UNREACHABLE = "unreachable"
    CANCELLED = "cancelled"
    PROTOCOL_ERROR = "protocol_error"
    DEVICE_ERROR = "device_error"
    DEVICE_UNKNOWN = "device_unknown"
    BACKEND_MISSING = "backend_missing"


class ScannerError(Exception):
    """A typed failure. Catch this one class and read `code`."""

    def __init__(
        self,
        code: ErrorCode,
        detail: str = "",
        *,
        backend_detail: Mapping[str, Any] | None = None,
    ) -> None:
        super().__init__(f"{code.value}: {detail}" if detail else code.value)
        self.code = code
        self.detail = detail
        self.backend_detail: dict[str, Any] = dict(backend_detail or {})
