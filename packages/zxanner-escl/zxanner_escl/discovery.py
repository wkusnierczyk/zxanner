"""Finds eSCL devices over mDNS."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Final
from urllib.parse import quote

from zeroconf import IPVersion, ServiceStateChange, Zeroconf
from zeroconf.asyncio import AsyncServiceBrowser, AsyncServiceInfo, AsyncZeroconf

#: Plain http first, so a device that announces both is reached without its self-signed certificate.
SERVICES: Final = {"_uscan._tcp.local.": "http", "_uscans._tcp.local.": "https"}


@dataclass(frozen=True)
class Service:
    """What a device announces. `uuid` may be empty; `url` is its eSCL base."""

    url: str
    uuid: str = ""
    name: str = ""


async def browse(timeout: float) -> list[Service]:
    """The devices that answer within `timeout` seconds, each once."""
    found: dict[str, Service] = {}
    async with AsyncZeroconf(ip_version=IPVersion.V4Only) as zeroconf:
        pending: set[asyncio.Task[None]] = set()

        async def resolve(kind: str, name: str) -> None:
            info = AsyncServiceInfo(kind, name)
            if await info.async_request(zeroconf.zeroconf, timeout * 1000):
                service = describe(kind, name, info)
                if service:
                    found[name] = service

        def changed(
            zeroconf: Zeroconf, service_type: str, name: str, state_change: ServiceStateChange
        ) -> None:
            if state_change is ServiceStateChange.Added:
                task = asyncio.ensure_future(resolve(service_type, name))
                pending.add(task)
                task.add_done_callback(pending.discard)

        browser = AsyncServiceBrowser(zeroconf.zeroconf, list(SERVICES), handlers=[changed])
        await asyncio.sleep(timeout)
        await browser.async_cancel()
        for task in list(pending):
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
    return once_each(list(found.values()))


def describe(kind: str, name: str, info: AsyncServiceInfo) -> Service | None:
    addresses = info.parsed_addresses(IPVersion.V4Only)
    if not addresses or not info.port:
        return None
    properties = {
        key.decode(errors="replace").lower(): (value or b"").decode(errors="replace")
        for key, value in info.properties.items()
    }
    # `rs` is the base path, announced with or without slashes around it.
    # Anyone on the network writes it, so it is a path and nothing more: no query, no odd characters.
    path = quote(properties.get("rs", "eSCL").strip("/"), safe="/%:@!$&'()*+,;=~") or "eSCL"
    return Service(
        url=f"{SERVICES[kind]}://{addresses[0]}:{info.port}/{path}",
        uuid=properties.get("uuid", ""),
        name=properties.get("ty", "") or name.removesuffix("." + kind),
    )


def once_each(services: list[Service]) -> list[Service]:
    kept: dict[str, Service] = {}
    for service in sorted(services, key=lambda s: (not s.url.startswith("http://"), s.url)):
        kept.setdefault(service.uuid.lower() or service.url, service)
    return list(kept.values())
