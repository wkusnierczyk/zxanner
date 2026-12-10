"""Takes out of everything written what would identify one unit or the network it is on.

It works by the shape of things, so it is a help and no promise: someone has to read the files as well.
"""

from __future__ import annotations

import ipaddress
import re
from collections.abc import Iterable
from typing import Any

_HEX = "[0-9a-f]"
_UUID = re.compile(rf"\b{_HEX}{{8}}-(?:{_HEX}{{4}}-){{3}}{_HEX}{{12}}\b", re.IGNORECASE)
_BARE_UUID = re.compile(rf"(?<!{_HEX}){_HEX}{{32}}(?!{_HEX})", re.IGNORECASE)
_MAC = re.compile(rf"\b(?:{_HEX}{{2}}[:-]){{5}}{_HEX}{{2}}\b", re.IGNORECASE)
_BARE_MAC = re.compile(rf"(?<!{_HEX}){_HEX}{{12}}(?!{_HEX})", re.IGNORECASE)
_IPV4 = re.compile(r"\b(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)\b")
#: Whatever could be one; `ipaddress` decides, since a time of day looks much the same.
_IPV6 = re.compile(rf"(?<![\w:.]){_HEX}*:[0-9a-f:]*:{_HEX}*(?:%[\w.]+)?(?![\w:])", re.IGNORECASE)
#: Names that only mean something at home.
_LOCAL_NAME = re.compile(
    r"\b[\w-]+(?:\.[\w-]+)*\.(?:local|localdomain|lan|home|internal|intranet|corp|box|arpa)\b",
    re.IGNORECASE,
)
#: As devices name themselves: a few capitals and the end of their hardware address.
_OWN_NAME = re.compile(r"\b[A-Z]{2,5}(?=[0-9A-F]*\d)[0-9A-F]{6}\b")
_URL_HOST = re.compile(r"(?<=://)[^/:\s\"'<>\[\]]+")
#: The namespaces of the protocol, which are written like addresses.
_PUBLIC = re.compile(r"(?:[\w-]+\.)*(?:pwg\.org|w3\.org|xmlsoap\.org|hp\.com)", re.IGNORECASE)


class Scrubber:
    """Equal identifiers stay equal and different ones different, so a recording still adds up."""

    def __init__(self, secrets: Iterable[str] = ()) -> None:
        self._secrets = sorted({s for s in secrets if len(s) >= 3}, key=len, reverse=True)
        self._uuids: dict[str, str] = {}

    def text(self, text: str) -> str:
        text = _UUID.sub(self._uuid, text)
        text = _BARE_UUID.sub(lambda m: self._uuid(m).replace("-", ""), text)
        for secret in self._secrets:
            if not _UUID.fullmatch(secret):
                text = re.sub(re.escape(secret), "SCRUBBED", text, flags=re.IGNORECASE)
        text = _MAC.sub("02:00:00:00:00:00", text)
        # The end of a UUID made up here has the length of a hardware address too.
        text = _BARE_MAC.sub(lambda m: m[0] if m[0].startswith("0000000") else "020000000000", text)
        text = _IPV6.sub(_ipv6, text)
        text = _IPV4.sub("192.0.2.1", text)  # the block reserved for documentation
        text = _LOCAL_NAME.sub("device.local", text)
        text = _OWN_NAME.sub("DEVICE", text)
        return _URL_HOST.sub(_host, text)

    def value(self, value: Any) -> Any:
        if isinstance(value, str):
            return self.text(value)
        if isinstance(value, dict):
            return {key: self.value(item) for key, item in value.items()}
        if isinstance(value, (list, tuple)):
            return [self.value(item) for item in value]
        return value

    def _uuid(self, match: re.Match[str]) -> str:
        found = match[0].lower().replace("-", "")
        number = len(self._uuids) + 1
        return self._uuids.setdefault(found, f"00000000-0000-4000-8000-{number:012}")


def _ipv6(match: re.Match[str]) -> str:
    try:
        ipaddress.IPv6Address(match[0].partition("%")[0])
    except ValueError:
        return match[0]
    return "2001:db8::1"


def _host(match: re.Match[str]) -> str:
    host = match[0]
    known = host in ("192.0.2.1", "device.local", "SCRUBBED", "DEVICE", "localhost")
    return host if known or _PUBLIC.fullmatch(host) else "device.local"
