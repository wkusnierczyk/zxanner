"""The SANE backend."""

from __future__ import annotations

import asyncio
import tempfile
import time
import uuid
from collections.abc import AsyncGenerator, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import ClassVar, Final

from zxanner_device.backend import (
    DeliveredPage,
    DeviceDescriptor,
    DeviceId,
    DeviceState,
    DeviceStatus,
    JobHandle,
)
from zxanner_device.capabilities import Capabilities
from zxanner_device.delivery import deliver
from zxanner_device.errors import ErrorCode, ScannerError
from zxanner_device.quirks import DeviceQuirks, QuirkBook
from zxanner_device.validate import ValidatedRequest

from zxanner_sane.command import (
    Finished,
    Witness,
    error_of,
    gone,
    pour,
    run,
    scanimage,
    settle,
    spawn,
    stop,
)
from zxanner_sane.mapping import Unusable, source_names, to_arguments, to_capabilities
from zxanner_sane.options import SaneOption, parse_options

#: Reached by the eSCL backend without a detour.
ELSEWHERE: Final = ("airscan:", "escl:")
LIST_FORMAT: Final = "%d\t%v\t%m\t%t%n"


@dataclass(frozen=True)
class Timeouts:
    """Seconds. A page at a high resolution over USB 1 takes minutes."""

    ask: float = 60
    look: float = 15
    page: float = 600


@dataclass
class _Device:
    descriptor: DeviceDescriptor
    quirks: DeviceQuirks
    #: Neutral source names with the device's own, and the options under each.
    own: dict[str, str | None]
    options: dict[str, dict[str, SaneOption]]


@dataclass
class _Job:
    device: _Device
    validated: ValidatedRequest
    process: asyncio.subprocess.Process | None = None
    cancelled: bool = False
    folder: tempfile.TemporaryDirectory[str] | None = field(default=None, repr=False)


class SaneBackend:
    name: ClassVar[str] = "sane"

    def __init__(
        self,
        quirks: QuirkBook,
        *,
        command: Sequence[str] | None = None,
        timeouts: Timeouts | None = None,
        witness: Witness | None = None,
    ) -> None:
        self._quirks = quirks
        self._command = tuple(command or scanimage())
        self._timeouts = timeouts or Timeouts()
        self._witness = witness
        self._devices: dict[DeviceId, _Device] = {}
        self._jobs: dict[str, _Job] = {}

    async def discover(self, timeout: float) -> list[DeviceDescriptor]:
        """SANE looks in its own time, which no option shortens: with drivers for the network it takes
        some seconds whatever `timeout` says, so it gets `look` seconds beyond that."""
        listed = await self._list(timeout + self._timeouts.look)
        found = []
        for device in listed:
            if device.address.startswith(ELSEWHERE):
                continue
            try:
                found.append(await self._reach(device))
            except ScannerError as error:
                # One that is listed and cannot be opened must not hide the others.
                if error.code is ErrorCode.BACKEND_MISSING:
                    raise
        return found

    async def connect(self, address: str) -> DeviceDescriptor:
        """`address` is SANE's own name for a device."""
        if not address.strip():
            raise ScannerError(ErrorCode.UNREACHABLE, "no device name was given")
        listed = await self._list(self._timeouts.ask)
        for device in listed:
            if device.address == address:
                return await self._reach(device)
        # Not listed, as with one that is configured only by name: whether it opens is what counts.
        driver = address.partition(":")[0]
        unknown = DeviceDescriptor(backend=self.name, make=driver, model=address, address=address)
        return await self._reach(unknown)

    async def capabilities(self, device: DeviceId) -> Capabilities:
        known = self._device(device)
        await self._ask(known)
        return self._capabilities(known)

    async def status(self, device: DeviceId) -> DeviceStatus:
        """SANE has no word for what a device is doing, so this is only what is being done with it here."""
        self._device(device)
        active = sum(job.device.descriptor.id == device for job in self._jobs.values())
        state = DeviceState.PROCESSING if active else DeviceState.IDLE
        return DeviceStatus(state=state, active_jobs=active, detail="SANE reports no status")

    async def start(self, device: DeviceId, request: ValidatedRequest) -> JobHandle:
        known = self._device(device)
        if any(job.device is known for job in self._jobs.values()):
            raise ScannerError(ErrorCode.BUSY, "a job is running on the device")
        handle = JobHandle(
            id=uuid.uuid4().hex,
            device=device,
            backend=self.name,
            request=request.request,
            reference=known.descriptor.address,
            quirks=known.quirks.ids,
        )
        self._jobs[handle.id] = _Job(known, request)
        return handle

    async def pages(self, job: JobHandle) -> AsyncGenerator[DeliveredPage]:
        running = self._job(job)
        retry = running.device.quirks.busy_retry
        attempt = number = 0
        try:
            while True:
                try:
                    async for data in self._scan(running):
                        number += 1
                        yield deliver(running.validated, number, data)
                    return
                except ScannerError as error:
                    if running.cancelled:
                        raise ScannerError(ErrorCode.CANCELLED, "the job was cancelled") from error
                    if error.code is not ErrorCode.BUSY or number or attempt >= retry.max_retries:
                        raise
                attempt += 1
                await asyncio.sleep(retry.after_ms / 1000)
        finally:
            self._jobs.pop(job.id, None)
            if running.process:
                await asyncio.shield(stop(running.process))
            if running.folder:
                running.folder.cleanup()

    async def cancel(self, job: JobHandle) -> None:
        running = self._job(job)
        running.cancelled = True
        if running.process:
            await stop(running.process)

    async def close(self) -> None:
        for job in list(self._jobs.values()):
            job.cancelled = True
            if job.process:
                await stop(job.process)
        self._devices.clear()

    # Inside

    async def _scan(self, job: _Job) -> AsyncGenerator[bytes]:
        """One run of `scanimage`, page by page. It names each file once the page is complete."""
        if job.cancelled:
            raise ScannerError(ErrorCode.CANCELLED, "the job was cancelled")
        source = job.validated.source
        device = job.device
        job.folder = job.folder or tempfile.TemporaryDirectory(prefix="zxanner-sane-")
        arguments = [
            f"--device-name={device.descriptor.address}",
            *to_arguments(job.validated, device.own[source.name], device.options[source.name]),
            f"--batch={job.folder.name}/%d.page",
            "--batch-print",
        ]
        if not source.multi_page:
            arguments.append("--batch-count=1")
        started = time.monotonic()
        process = job.process = await spawn(self._command, arguments)
        assert process.stdout
        assert process.stderr
        said_so_far = bytearray()
        complaining = asyncio.create_task(pour(process.stderr, said_so_far))
        names: list[str] = []
        try:
            while True:
                line = await self._line(process)
                if not line:
                    break
                path = Path(line.decode().strip())
                names.append(path.name)
                data = await asyncio.to_thread(_take, path)
                yield data
            await gone(process)
            await settle([complaining])
            status = process.returncode or 0
        finally:
            await settle([complaining], patience=0)
            await asyncio.shield(stop(process))
        said = said_so_far.decode(errors="replace")
        finished = Finished(
            tuple(arguments), status, "\n".join(names), said, time.monotonic() - started
        )
        if self._witness:
            self._witness(finished)
        if job.cancelled:
            raise ScannerError(ErrorCode.CANCELLED, "the job was cancelled")
        error = error_of(finished)
        # A batch always ends by the feeder running out, and older versions exit with that.
        ran_out = error.code is ErrorCode.FEEDER_EMPTY
        if names and (status == 0 or ran_out):
            if status == 0 and not ran_out and error.code in (ErrorCode.JAM, ErrorCode.COVER_OPEN):
                raise error  # said, though it exited as if nothing had happened
            return
        if status == 0 and not ran_out and not said.strip():
            raise ScannerError(ErrorCode.DEVICE_ERROR, "the scan ended without a page")
        raise error

    async def _line(self, process: asyncio.subprocess.Process) -> bytes:
        """The next line it prints, or nothing once it is gone and has no more to say."""
        assert process.stdout
        reading = asyncio.create_task(process.stdout.readline())
        deadline = time.monotonic() + self._timeouts.page
        try:
            while not reading.done():
                over = process.returncode is not None
                await asyncio.wait([reading], timeout=0.5 if over else 0.1)
                if over and not reading.done():
                    return b""
                if time.monotonic() > deadline and not reading.done():
                    detail = f"no page within {self._timeouts.page:g} seconds"
                    raise ScannerError(ErrorCode.TIMEOUT, detail)
            return reading.result()
        finally:
            if not reading.done():
                reading.cancel()
                await asyncio.gather(reading, return_exceptions=True)

    async def _list(self, timeout: float) -> list[DeviceDescriptor]:
        output = await run(self._command, ["-f", LIST_FORMAT], timeout, self._witness)
        found = []
        for line in output.splitlines():
            name, *rest = line.split("\t")
            make, model, *_ = [*rest, "", ""]
            if name.strip():
                found.append(
                    DeviceDescriptor(
                        backend=self.name,
                        make=make or name.partition(":")[0],
                        model=model or name,
                        serial=_steady(name),
                        address=name,
                        name=f"{make} {model}".strip(),
                    )
                )
        return found

    async def _reach(self, descriptor: DeviceDescriptor) -> DeviceDescriptor:
        quirks = self._quirks.for_device(descriptor)
        device = _Device(descriptor, quirks, {}, {})
        await self._ask(device)
        self._capabilities(device)  # a device whose options make no sense is not offered
        known = self._devices.get(descriptor.id)
        if known:
            # Kept as it is for a job that may be running on it.
            known.descriptor, known.quirks = descriptor, quirks
            known.own, known.options = device.own, device.options
        else:
            self._devices[descriptor.id] = device
        return descriptor

    async def _ask(self, device: _Device) -> None:
        """Reads the options, once for each source: what can be set depends on it."""
        name = f"--device-name={device.descriptor.address}"
        timeout = self._timeouts.ask
        first = parse_options(await run(self._command, [name, "-A"], timeout, self._witness))
        own = source_names(first)
        options = {}
        for neutral, theirs in own.items():
            if theirs is None:
                options[neutral] = first
                continue
            arguments = [name, f"--source={theirs}", "-A"]
            text = await run(self._command, arguments, timeout, self._witness)
            options[neutral] = parse_options(text)
        device.own, device.options = own, options

    def _capabilities(self, device: _Device) -> Capabilities:
        make, model = device.descriptor.make, device.descriptor.model
        try:
            return device.quirks.correct(to_capabilities(make, model, device.options, device.own))
        except (Unusable, ValueError) as error:
            detail = f"unusable options: {error}"
            raise ScannerError(ErrorCode.PROTOCOL_ERROR, detail) from error

    def _device(self, device: DeviceId) -> _Device:
        try:
            return self._devices[device]
        except KeyError:
            detail = f"{device} has not been discovered or connected to"
            raise ScannerError(ErrorCode.DEVICE_UNKNOWN, detail) from None

    def _job(self, job: JobHandle) -> _Job:
        try:
            return self._jobs[job.id]
        except KeyError:
            raise ScannerError(ErrorCode.DEVICE_ERROR, f"job {job.id} is not running") from None


def _take(path: Path) -> bytes:
    data = path.read_bytes()
    path.unlink()
    return data


def _steady(name: str) -> str:
    """The part of a device's name that stays the same when it is plugged in again.

    `epson2:libusb:001:004` counts ports and goes up by itself; the serial number that some drivers put
    in the name does not.
    """
    driver, _, rest = name.partition(":")
    return driver if rest.startswith("libusb:") else name
