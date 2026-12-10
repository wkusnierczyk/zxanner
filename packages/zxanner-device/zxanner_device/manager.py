"""All devices through all installed backends, as one."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncGenerator, Iterable, Mapping
from typing import Self
from urllib.parse import urlsplit

from zxanner_device import registry
from zxanner_device.backend import (
    DeliveredPage,
    DeviceDescriptor,
    DeviceId,
    DeviceStatus,
    JobHandle,
    ScannerBackend,
)
from zxanner_device.capabilities import Capabilities
from zxanner_device.errors import ErrorCode, ScannerError
from zxanner_device.quirks import QuirkBook
from zxanner_device.validate import ValidatedRequest

log = logging.getLogger(__name__)


def looks_like_address(text: str) -> bool:
    return any(mark in text for mark in ".:/") or text == "localhost"


def find_device(devices: Iterable[DeviceDescriptor], text: str) -> DeviceDescriptor | None:
    """A device by its id, the start of it, its address, or part of its name."""
    known = list(devices)
    for device in known:
        if device.id == text:
            return device
    wanted = text.casefold()
    matches = [
        d
        for d in known
        if d.id.startswith(wanted)
        or _same_address(d.address, text)
        or wanted in f"{d.make} {d.model} {d.name}".casefold()
    ]
    if len(matches) > 1:
        ids = ", ".join(d.id for d in matches)
        raise ScannerError(ErrorCode.DEVICE_UNKNOWN, f"{text!r} could be any of {ids}")
    return matches[0] if matches else None


def _same_address(known: str, text: str) -> bool:
    """An address as it was given, or the host and port within a URL."""
    return known == text or ("://" in known and urlsplit(known).netloc == text)


class DeviceManager:
    """Use it as an async context manager. `problems` says why a backend is missing or failed."""

    def __init__(self, backends: Mapping[str, ScannerBackend]) -> None:
        self.backends = dict(backends)
        self.devices: dict[DeviceId, DeviceDescriptor] = {}
        self.problems: dict[str, ScannerError] = {}

    @classmethod
    def installed(cls, quirks: QuirkBook | None = None) -> Self:
        loaded, failed = registry.load_all(quirks if quirks is not None else QuirkBook.load())
        manager = cls(loaded)
        manager.problems.update(failed)
        return manager

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.close()

    async def close(self) -> None:
        for backend in self.backends.values():
            await backend.close()

    async def discover(self, timeout: float) -> list[DeviceDescriptor]:
        """What every backend finds. One that fails is noted in `problems` and the rest go on."""
        names = list(self.backends)
        results = await asyncio.gather(
            *(self.backends[name].discover(timeout) for name in names), return_exceptions=True
        )
        found: list[DeviceDescriptor] = []
        for name, result in zip(names, results, strict=True):
            if isinstance(result, ScannerError):
                log.warning("discovery through %s failed: %s", name, result)
                self.problems[name] = result
            elif isinstance(result, Exception):
                log.error("discovery through %s failed", name, exc_info=result)
                detail = f"{type(result).__name__}: {result}"
                self.problems[name] = ScannerError(ErrorCode.DEVICE_ERROR, detail)
            elif isinstance(result, BaseException):
                raise result
            else:
                self.problems.pop(name, None)
                found.extend(result)
        self.devices.update({d.id: d for d in found})
        return found

    async def connect(self, address: str, backend: str | None = None) -> DeviceDescriptor:
        """Tries each backend in turn, or the one named."""
        if backend is not None and backend not in self.backends:
            raise ScannerError(ErrorCode.BACKEND_MISSING, f"no backend {backend!r}")
        errors: dict[str, ScannerError] = {}
        for name in [backend] if backend else list(self.backends):
            try:
                device = await self.backends[name].connect(address)
            except ScannerError as error:
                errors[name] = error
                continue
            self.devices[device.id] = device
            return device
        if len(errors) == 1:
            raise next(iter(errors.values()))
        detail = "; ".join(f"{name}: {error}" for name, error in errors.items())
        raise ScannerError(
            ErrorCode.UNREACHABLE if errors else ErrorCode.BACKEND_MISSING,
            detail or "no backend is installed",
        )

    def find(self, text: str) -> DeviceDescriptor | None:
        """A known device by its id, the start of it, its address, or part of its name."""
        return find_device(self.devices.values(), text)

    async def resolve(self, text: str, timeout: float = 3) -> DeviceDescriptor:
        """`find`, then the text as an address if it can be one, then discovery."""
        if known := self.find(text):
            return known
        if looks_like_address(text):
            return await self.connect(text)
        await self.discover(timeout)
        if found := self.find(text):
            return found
        raise ScannerError(ErrorCode.DEVICE_UNKNOWN, f"no device {text!r} was found")

    async def capabilities(self, device: DeviceId) -> Capabilities:
        return await self._backend(device).capabilities(device)

    async def status(self, device: DeviceId) -> DeviceStatus:
        return await self._backend(device).status(device)

    async def start(self, device: DeviceId, request: ValidatedRequest) -> JobHandle:
        return await self._backend(device).start(device, request)

    def pages(self, job: JobHandle) -> AsyncGenerator[DeliveredPage]:
        return self._backend(job.device).pages(job)

    async def cancel(self, job: JobHandle) -> None:
        await self._backend(job.device).cancel(job)

    def _backend(self, device: DeviceId) -> ScannerBackend:
        known = self.devices.get(device)
        if known is None:
            raise ScannerError(ErrorCode.DEVICE_UNKNOWN, f"no device {device!r} is known")
        return self.backends[known.backend]
