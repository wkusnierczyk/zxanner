"""The eSCL backend."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import uuid
from collections import defaultdict
from collections.abc import AsyncGenerator, Awaitable, Callable
from dataclasses import dataclass
from typing import ClassVar

import httpx
from zxanner_device.backend import (
    DeliveredPage,
    DeviceDescriptor,
    DeviceId,
    DeviceStatus,
    FeederState,
    JobHandle,
)
from zxanner_device.capabilities import Capabilities
from zxanner_device.delivery import deliver
from zxanner_device.errors import ErrorCode, ScannerError
from zxanner_device.quirks import DeviceQuirks, QuirkBook
from zxanner_device.validate import ValidatedRequest

from zxanner_escl.client import GONE, EsclClient, Timeouts, base_url, protocol_error
from zxanner_escl.discovery import Service, browse
from zxanner_escl.mapping import make_and_model, to_capabilities, to_settings, to_status
from zxanner_escl.xml import ScannerCapabilities, ScannerStatus, XmlError

log = logging.getLogger(__name__)

FEEDER_ERRORS = {
    FeederState.EMPTY: ErrorCode.FEEDER_EMPTY,
    FeederState.JAM: ErrorCode.JAM,
    FeederState.COVER_OPEN: ErrorCode.COVER_OPEN,
}


@dataclass
class _Device:
    descriptor: DeviceDescriptor
    client: EsclClient
    quirks: DeviceQuirks
    version: str


@dataclass
class _Job:
    device: _Device
    validated: ValidatedRequest
    cancelled: bool = False


class EsclBackend:
    name: ClassVar[str] = "escl"

    def __init__(
        self,
        quirks: QuirkBook,
        *,
        timeouts: Timeouts | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        browse: Callable[[float], Awaitable[list[Service]]] = browse,
    ) -> None:
        self._quirks = quirks
        self._timeouts = timeouts
        self._transport = transport
        self._browse = browse
        self._devices: dict[DeviceId, _Device] = {}
        self._jobs: dict[str, _Job] = {}
        #: One for each address, so that it is reached once at a time.
        self._reaching: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
        #: Of devices that have moved. Requests may still be under way, so they are closed at the end.
        self._left: list[EsclClient] = []

    async def discover(self, timeout: float) -> list[DeviceDescriptor]:
        services = await self._browse(timeout)
        results = await asyncio.gather(
            *(self._reach(s.url, s) for s in services), return_exceptions=True
        )
        found: list[DeviceDescriptor] = []
        for service, result in zip(services, results, strict=True):
            if isinstance(result, DeviceDescriptor):
                found.append(result)
            elif isinstance(result, Exception):
                # Whatever it is, it is about this one: the others are there all the same.
                what = result if isinstance(result, ScannerError) else repr(result)
                log.warning("%s announces itself at %s but: %s", service.name, service.url, what)
            else:
                raise result
        return found

    async def connect(self, address: str) -> DeviceDescriptor:
        return await self._reach(base_url(address))

    async def capabilities(self, device: DeviceId) -> Capabilities:
        known = self._device(device)
        return _map(await known.client.capabilities(known.quirks), known.quirks)

    async def status(self, device: DeviceId) -> DeviceStatus:
        known = self._device(device)
        return to_status(await known.client.status(known.quirks))

    async def start(self, device: DeviceId, request: ValidatedRequest) -> JobHandle:
        known = self._device(device)
        if request.source.multi_page:
            # Asked first, because devices answer a job on an empty feeder in many ways.
            status = to_status(await known.client.status(known.quirks))
            if status.feeder in FEEDER_ERRORS:
                raise _feeder_error(status)
        settings = to_settings(request, known.version)
        try:
            url = await known.client.create_job(settings, known.quirks)
        except ScannerError as error:
            if error.code is ErrorCode.PROTOCOL_ERROR and request.source.multi_page:
                await self._raise_feeder_error(known)
            raise
        handle = JobHandle(
            id=uuid.uuid4().hex,
            device=device,
            backend=self.name,
            request=request.request,
            reference=url,
            quirks=known.quirks.ids,
        )
        self._jobs[handle.id] = _Job(known, request)
        return handle

    async def pages(self, job: JobHandle) -> AsyncGenerator[DeliveredPage]:
        running = self._job(job)
        device, client = running.device, running.device.client
        number = 0
        finished = False
        due = None if running.validated.source.multi_page else len(job.request.regions)
        try:
            while True:
                complete = number == due
                try:
                    answer = await client.next_document(job.reference, wait=not complete)
                except ScannerError as error:
                    if complete and not running.cancelled:
                        log.info("after the last page: %s", error)
                        return
                    raise
                if running.cancelled:
                    raise ScannerError(ErrorCode.CANCELLED, "the job was cancelled")
                if isinstance(answer, httpx.Response):
                    if complete:
                        # Everything asked of the glass is here. Devices end such a job in many ways,
                        # and none of them takes the page back.
                        finished = answer.status_code in GONE
                        return
                    await self._raise_unless_complete(running, job, answer, number)
                    finished = True
                    return
                number += 1
                region = (number - 1) % len(running.validated.request.regions)
                yield deliver(running.validated, number, answer.data, answer.mime, region=region)
        finally:
            self._jobs.pop(job.id, None)
            if not running.cancelled and (not finished or device.quirks.delete_after_last_page):
                # The job must not be left on the device, whatever became of it here. A failure to
                # delete it must not hide the error that brought us here either.
                with contextlib.suppress(ScannerError):
                    await asyncio.shield(client.delete_job(job.reference))

    async def cancel(self, job: JobHandle) -> None:
        running = self._job(job)
        running.cancelled = True
        await running.device.client.delete_job(job.reference)

    async def close(self) -> None:
        for device in self._devices.values():
            await device.client.close()
        for client in self._left:
            await client.close()
        self._left.clear()
        self._devices.clear()
        self._jobs.clear()

    async def _reach(self, url: str, service: Service | None = None) -> DeviceDescriptor:
        async with self._reaching[url]:
            # The connection that others may be using stays, if the device is where it was.
            known = next((d.client for d in self._devices.values() if d.client.url == url), None)
            client = known or EsclClient(url, timeouts=self._timeouts, transport=self._transport)
            try:
                caps = await client.capabilities(DeviceQuirks())
                make, model = make_and_model(caps)
                descriptor = DeviceDescriptor(
                    backend=self.name,
                    make=make,
                    model=model,
                    serial=caps.serial,
                    uuid=caps.uuid or (service.uuid if service else ""),
                    address=url,
                    name=service.name if service else caps.make_and_model,
                )
                quirks = self._quirks.for_device(descriptor)
                _map(caps, quirks)  # a device whose capabilities make no sense is not offered
            except BaseException:
                if not known:
                    await client.close()
                raise
            replaced = self._devices.get(descriptor.id)
            self._devices[descriptor.id] = _Device(descriptor, client, quirks, caps.version)
            if replaced and replaced.client is not client:
                self._left.append(replaced.client)
            return descriptor

    def _device(self, device: DeviceId) -> _Device:
        try:
            return self._devices[device]
        except KeyError:
            raise ScannerError(
                ErrorCode.DEVICE_UNKNOWN, f"{device} has not been discovered or connected to"
            ) from None

    def _job(self, job: JobHandle) -> _Job:
        try:
            return self._jobs[job.id]
        except KeyError:
            raise ScannerError(ErrorCode.DEVICE_ERROR, f"job {job.id} is not running") from None

    async def _raise_feeder_error(self, device: _Device) -> None:
        try:
            status = to_status(await device.client.status(device.quirks))
        except ScannerError:
            return  # the error already at hand says more than this one
        if status.feeder in FEEDER_ERRORS:
            raise _feeder_error(status)

    async def _raise_unless_complete(
        self, running: _Job, job: JobHandle, answer: httpx.Response, pages: int
    ) -> None:
        """Tells the end of a job from a failure; both can look like "no more pages"."""
        status = await running.device.client.status(running.device.quirks)
        neutral = to_status(status)
        if running.validated.source.multi_page:
            if neutral.feeder in (FeederState.JAM, FeederState.COVER_OPEN):
                raise _feeder_error(neutral)
            if pages == 0 and neutral.feeder is FeederState.EMPTY:
                raise _feeder_error(neutral)
        if answer.status_code not in GONE:
            raise protocol_error(answer, "fetching the next page")
        state, reasons = _job_state(status, job.reference)
        if state == "Canceled":
            raise ScannerError(ErrorCode.CANCELLED, f"cancelled at the device {reasons}".strip())
        if state == "Aborted" or pages == 0:
            detail = f"the device ended the job after {pages} page(s) {reasons}".strip()
            raise ScannerError(ErrorCode.DEVICE_ERROR, detail)


def _map(caps: ScannerCapabilities, quirks: DeviceQuirks) -> Capabilities:
    try:
        return quirks.correct(to_capabilities(caps))
    except (XmlError, ValueError, ArithmeticError) as error:
        raise ScannerError(ErrorCode.PROTOCOL_ERROR, f"unusable capabilities: {error}") from error


def _feeder_error(status: DeviceStatus) -> ScannerError:
    assert status.feeder is not None
    details = {
        FeederState.EMPTY: "the feeder is empty",
        FeederState.JAM: "paper is jammed in the feeder",
        FeederState.COVER_OPEN: "the feeder's cover is open",
    }
    return ScannerError(
        FEEDER_ERRORS[status.feeder],
        details[status.feeder],
        backend_detail={"status": status.detail},
    )


def _job_state(status: ScannerStatus, reference: str) -> tuple[str, str]:
    tail = reference.rstrip("/").rpartition("/")[2]
    for job in status.jobs:
        if job.uri.rstrip("/").rpartition("/")[2] == tail:
            return job.state, f"({', '.join(job.reasons)})" if job.reasons else ""
    return "", ""
