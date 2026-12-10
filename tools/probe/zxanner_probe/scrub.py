"""Takes out of everything written what would identify one unit or the network it is on."""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any

_UUID = re.compile(r"\b[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}\b", re.IGNORECASE)
_MAC = re.compile(r"\b(?:[0-9a-f]{2}[:-]){5}[0-9a-f]{2}\b", re.IGNORECASE)
_IPV4 = re.compile(r"\b(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)\b")
_IPV6 = re.compile(r"\[[0-9a-f:]*:[0-9a-f:]*(?:%[\w.]+)?\]", re.IGNORECASE)
_LOCAL_NAME = re.compile(r"\b[\w-]+\.local\b", re.IGNORECASE)


class Scrubber:
    """Equal identifiers stay equal and different ones different, so a recording still adds up."""

    def __init__(self, secrets: Iterable[str] = ()) -> None:
        self._secrets = sorted({s for s in secrets if len(s) >= 3}, key=len, reverse=True)
        self._uuids: dict[str, str] = {}

    def text(self, text: str) -> str:
        text = _UUID.sub(self._uuid, text)
        for secret in self._secrets:
            if not _UUID.fullmatch(secret):
                text = re.sub(re.escape(secret), "SCRUBBED", text, flags=re.IGNORECASE)
        text = _MAC.sub("02:00:00:00:00:00", text)
        text = _IPV6.sub("[2001:db8::1]", text)
        text = _IPV4.sub("192.0.2.1", text)  # the block reserved for documentation
        return _LOCAL_NAME.sub("device.local", text)

    def value(self, value: Any) -> Any:
        if isinstance(value, str):
            return self.text(value)
        if isinstance(value, dict):
            return {key: self.value(item) for key, item in value.items()}
        if isinstance(value, (list, tuple)):
            return [self.value(item) for item in value]
        return value

    def _uuid(self, match: re.Match[str]) -> str:
        found = match[0].lower()
        number = len(self._uuids) + 1
        return self._uuids.setdefault(found, f"00000000-0000-4000-8000-{number:012}")
