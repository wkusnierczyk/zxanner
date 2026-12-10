"""The checks."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator, Awaitable, Callable, Iterator
from contextlib import aclosing, asynccontextmanager
from dataclasses import dataclass, field
from typing import Final

from zxanner_device.backend import DeliveredPage, DeviceDescriptor, ScannerBackend, ScanRequest
from zxanner_device.capabilities import (
    Capabilities,
    DiscreteResolutions,
    Region,
    Resolution,
    Resolutions,
    SourceCapabilities,
)
from zxanner_device.conformance.harness import Harness
from zxanner_device.delivery import DeliveryWarning
from zxanner_device.errors import ErrorCode, ScannerError
from zxanner_device.quirks import Match, Quirk, QuirkBook, QuirkFile
from zxanner_device.validate import require

#: Seconds a check may take. Reaching it means that a job hung.
LIMIT: Final = 120


@dataclass(frozen=True)
class Check:
    name: str
    run: Callable[[Harness], Awaitable[None]] = field(repr=False)
    #: The scenario the device must be able to show.
    fault: str | None = None


CHECKS: dict[str, Check] = {}


def applicable(harness: Harness) -> list[Check]:
    return [c for c in CHECKS.values() if c.fault is None or c.fault in harness.faults]


async def run(check: Check, harness: Harness) -> None:
    try:
        async with asyncio.timeout(LIMIT):
            await check.run(harness)
    except TimeoutError:
        raise AssertionError(f"{check.name}: still not done after {LIMIT} seconds") from None
    except ScannerError as error:
        raise AssertionError(f"{check.name}: failed with {error}") from error


def _check(fault: str | None = None) -> Callable[[Callable[[Harness], Awaitable[None]]], Check]:
    def register(function: Callable[[Harness], Awaitable[None]]) -> Check:
        name = getattr(function, "__name__", "").removeprefix("_")
        CHECKS[name] = Check(name, function, fault)
        return CHECKS[name]

    return register


@dataclass
class _Session:
    backend: ScannerBackend
    device: DeviceDescriptor
    capabilities: Capabilities

    def feeder(self) -> SourceCapabilities | None:
        return next((s for s in self.capabilities.sources if s.multi_page), None)

    def simplest(self, source: SourceCapabilities) -> ScanRequest:
        """The source's first settings at its lowest resolution, on its whole area."""
        profile = source.profiles[0]
        return ScanRequest(
            source=source.name,
            color=profile.colors[0].mode,
            bits=profile.colors[0].bits,
            resolution=_samples(profile.resolutions)[0],
            format=profile.formats[0].mime,
        )

    async def scan(self, request: ScanRequest) -> list[DeliveredPage]:
        job = await self.backend.start(self.device.id, require(request, self.capabilities))
        return [page async for page in self.backend.pages(job)]


@asynccontextmanager
async def _session(harness: Harness, quirks: QuirkBook | None = None) -> AsyncGenerator[_Session]:
    backend = harness.backend(quirks or QuirkBook())
    try:
        device = await backend.connect(harness.address)
        yield _Session(backend, device, await backend.capabilities(device.id))
    finally:
        await backend.close()


def _samples(resolutions: Resolutions) -> list[Resolution]:
    if isinstance(resolutions, DiscreteResolutions):
        return sorted(resolutions.values, key=lambda r: (r.x, r.y))
    x, y = resolutions.x, resolutions.y
    middle = Resolution(
        x=x.nearest((x.minimum + x.maximum) // 2), y=y.nearest((y.minimum + y.maximum) // 2)
    )
    return [Resolution(x=x.minimum, y=y.minimum), middle, Resolution(x=x.maximum, y=y.maximum)]


def _small(source: SourceCapabilities) -> Region:
    """An inch square, or the least the source takes: enough to check every combination quickly."""
    return Region(
        width=min(max(source.minimum.width, 25.4), source.maximum.width),
        height=min(max(source.minimum.height, 25.4), source.maximum.height),
    )


def _combinations(source: SourceCapabilities) -> Iterator[ScanRequest]:
    for profile in source.profiles:
        for color in profile.colors:
            for format in profile.formats:
                for resolution in _samples(profile.resolutions):
                    yield ScanRequest(
                        source=source.name,
                        color=color.mode,
                        bits=color.bits,
                        resolution=resolution,
                        format=format.mime,
                        regions=(_small(source),),
                    )


def _describe(request: ScanRequest) -> str:
    return (
        f"{request.source} {request.color.value} {request.bits}-bit "
        f"{request.resolution} dpi {request.format}"
    )


async def _expect(code: ErrorCode, action: Awaitable[object], what: str) -> None:
    try:
        await action
    except ScannerError as error:
        assert error.code is code, f"{what}: expected {code.value}, got {error}"
    else:
        raise AssertionError(f"{what}: expected {code.value}, but it succeeded")


@_check()
async def _describes_the_device(harness: Harness) -> None:
    async with _session(harness) as session:
        device, caps = session.device, session.capabilities
        assert device.backend == caps.backend == session.backend.name
        assert (device.make, device.model) == (caps.make, caps.model)
        assert Capabilities.model_validate_json(caps.model_dump_json()) == caps
        again = await session.backend.connect(harness.address)
        assert again.id == device.id, "the same device got another id"
        await session.backend.status(device.id)


@_check()
async def _unknown_devices_are_refused(harness: Harness) -> None:
    async with _session(harness) as session:
        await _expect(
            ErrorCode.DEVICE_UNKNOWN,
            session.backend.capabilities("nobody-knows-this-one"),
            "an unknown device",
        )


@_check()
async def _every_declared_combination_scans(harness: Harness) -> None:
    async with _session(harness) as session:
        for source in session.capabilities.sources:
            for request in _combinations(source):
                harness.load(1)
                pages = await session.scan(request)
                what = _describe(request)
                expected = 2 if source.duplex else 1
                assert len(pages) == expected, f"{what}: {len(pages)} pages, not {expected}"
                codes = {w.code for page in pages for w in page.warnings}
                assert codes <= harness.warnings, f"{what}: {codes - harness.warnings}"


@_check()
async def _a_whole_page_scans(harness: Harness) -> None:
    async with _session(harness) as session:
        for source in session.capabilities.sources:
            harness.load(1)
            pages = await session.scan(session.simplest(source))
            assert pages, f"{source.name}: no page"
            codes = {w.code for page in pages for w in page.warnings}
            assert codes <= harness.warnings, f"{source.name}: {codes - harness.warnings}"


@_check()
async def _a_batch_arrives_whole_and_in_order(harness: Harness) -> None:
    async with _session(harness) as session:
        for source in session.capabilities.sources:
            if not source.multi_page:
                continue
            harness.load(3)
            pages = await session.scan(session.simplest(source))
            expected = 6 if source.duplex else 3
            numbers = [page.number for page in pages]
            assert numbers == list(range(1, expected + 1)), f"{source.name}: pages {numbers}"
            assert harness.active_jobs() == 0, f"{source.name}: the job is still running"


@_check("feeder_empty")
async def _an_empty_feeder_is_told(harness: Harness) -> None:
    async with _session(harness) as session:
        feeder = session.feeder()
        assert feeder, "the fixture claims a feeder fault but has no feeder"
        harness.inject("feeder_empty")
        request = session.simplest(feeder)
        await _expect(ErrorCode.FEEDER_EMPTY, session.scan(request), "an empty feeder")


@_check("jam")
async def _a_jam_keeps_the_pages_before_it(harness: Harness) -> None:
    async with _session(harness) as session:
        feeder = session.feeder()
        assert feeder, "the fixture claims a feeder fault but has no feeder"
        harness.load(3)
        harness.inject("jam")
        request = require(session.simplest(feeder), session.capabilities)
        job = await session.backend.start(session.device.id, request)
        pages: list[DeliveredPage] = []

        async def collect() -> None:
            async for page in session.backend.pages(job):
                pages.append(page)

        await _expect(ErrorCode.JAM, collect(), "a jam")
        assert len(pages) == 1, f"{len(pages)} pages before the jam, not 1"
        assert harness.active_jobs() == 0, "the jammed job is still running"


@_check("cover_open")
async def _an_open_cover_is_told(harness: Harness) -> None:
    async with _session(harness) as session:
        feeder = session.feeder()
        assert feeder, "the fixture claims a feeder fault but has no feeder"
        harness.inject("cover_open")
        request = session.simplest(feeder)
        await _expect(ErrorCode.COVER_OPEN, session.scan(request), "an open cover")


@_check("busy")
async def _a_busy_device_is_told_and_recovers(harness: Harness) -> None:
    async with _session(harness) as session:
        request = session.simplest(session.capabilities.sources[0])
        harness.load(1)
        harness.inject("busy")
        await _expect(ErrorCode.BUSY, session.scan(request), "a busy device")
        assert await session.scan(request), "the device did not scan once free"


@_check("asleep")
async def _a_sleeping_device_is_woken(harness: Harness) -> None:
    async with _session(harness) as session:
        request = session.simplest(session.capabilities.sources[0])
        harness.load(1)
        harness.inject("asleep")
        assert await session.scan(request), "no page from a device that woke up"


@_check("abort")
async def _an_aborted_job_is_told(harness: Harness) -> None:
    async with _session(harness) as session:
        harness.load(1)
        harness.inject("abort")
        request = session.simplest(session.capabilities.sources[0])
        await _expect(ErrorCode.DEVICE_ERROR, session.scan(request), "an aborted job")


@_check("wrong_resolution")
async def _a_wrong_resolution_is_warned_about(harness: Harness) -> None:
    async with _session(harness) as session:
        harness.load(1)
        harness.inject("wrong_resolution")
        pages = await session.scan(session.simplest(session.capabilities.sources[0]))
        codes = {w.code for page in pages for w in page.warnings}
        assert DeliveryWarning.RESOLUTION_MISMATCH in codes, f"only {codes or 'no warning'}"


@_check("cancel")
async def _cancelling_frees_the_device(harness: Harness) -> None:
    async with _session(harness) as session:
        source = session.feeder() or session.capabilities.sources[0]
        request = require(session.simplest(source), session.capabilities)
        harness.load(3)
        job = await session.backend.start(session.device.id, request)
        await session.backend.cancel(job)

        async def collect() -> None:
            async for _ in session.backend.pages(job):
                pass

        await _expect(ErrorCode.CANCELLED, collect(), "a cancelled job")
        assert harness.active_jobs() == 0, "the cancelled job is still running"
        harness.load(1)
        assert await session.scan(session.simplest(source)), "no scan after cancelling"


@_check("cancel")
async def _leaving_early_frees_the_device(harness: Harness) -> None:
    async with _session(harness) as session:
        source = session.feeder() or session.capabilities.sources[0]
        request = require(session.simplest(source), session.capabilities)
        harness.load(3)
        job = await session.backend.start(session.device.id, request)
        async with aclosing(session.backend.pages(job)) as pages:
            async for _ in pages:
                break
        assert harness.active_jobs() == 0, "the job left behind is still running"


@_check()
async def _quirks_in_force_are_reported(harness: Harness) -> None:
    async with _session(harness) as session:
        make = session.device.make
    quirk = Quirk.model_validate(
        {"id": "listed", "effect": "always_delete_job_after_last_page", "evidence": "none"}
    )
    match = Match(make=make, model="*")
    book = QuirkBook([QuirkFile(version=1, match=match, quirks=(quirk,))])
    async with _session(harness, book) as session:
        harness.load(1)
        request = require(session.simplest(session.capabilities.sources[0]), session.capabilities)
        job = await session.backend.start(session.device.id, request)
        assert "listed" in job.quirks, "the job does not name the quirk in force"
        assert [page async for page in session.backend.pages(job)]
