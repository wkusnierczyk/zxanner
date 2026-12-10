"""The suite is worth something only if a backend that falls short fails it."""

from collections.abc import AsyncGenerator, Callable

import pytest
from fake_scanner import FakeScanner, load_fixture
from test_escl_conformance import FakeEscl
from zxanner_device.backend import DeliveredPage, DeviceDescriptor, JobHandle, ScannerBackend
from zxanner_device.conformance import CHECKS, checks, run
from zxanner_device.errors import ErrorCode, ScannerError
from zxanner_device.quirks import QuirkBook
from zxanner_device.validate import ValidatedRequest
from zxanner_escl.backend import EsclBackend


class SwallowsJams(EsclBackend):
    async def pages(self, job: JobHandle) -> AsyncGenerator[DeliveredPage]:
        try:
            async for page in super().pages(job):
                yield page
        except ScannerError as error:
            if error.code is not ErrorCode.JAM:
                raise


class HidesWarnings(EsclBackend):
    async def pages(self, job: JobHandle) -> AsyncGenerator[DeliveredPage]:
        async for page in super().pages(job):
            yield page.model_copy(update={"warnings": ()})


class LeavesJobs(EsclBackend):
    async def cancel(self, job: JobHandle) -> None:
        self._job(job).cancelled = True


class ForgetsQuirks(EsclBackend):
    async def start(self, device: str, request: ValidatedRequest) -> JobHandle:
        job = await super().start(device, request)
        return job.model_copy(update={"quirks": ()})


class ChangesItsMind(EsclBackend):
    calls = 0

    async def connect(self, address: str) -> DeviceDescriptor:
        self.calls += 1
        found = await super().connect(address)
        return found.model_copy(update={"uuid": str(self.calls)}) if self.calls > 1 else found


class NeverEnds(EsclBackend):
    async def pages(self, job: JobHandle) -> AsyncGenerator[DeliveredPage]:
        import asyncio

        await asyncio.sleep(3600)
        yield  # type: ignore[misc]


@pytest.mark.parametrize(
    ("broken", "check"),
    [
        (SwallowsJams, "a_jam_keeps_the_pages_before_it"),
        (HidesWarnings, "a_wrong_resolution_is_warned_about"),
        (LeavesJobs, "cancelling_frees_the_device"),
        (ForgetsQuirks, "quirks_in_force_are_reported"),
        (ChangesItsMind, "describes_the_device"),
        (NeverEnds, "a_whole_page_scans"),
    ],
)
async def test_a_broken_backend_fails(
    broken: Callable[[QuirkBook], ScannerBackend], check: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Broken(FakeEscl):
        def backend(self, quirks: QuirkBook) -> ScannerBackend:
            return broken(quirks)

    if broken is NeverEnds:
        monkeypatch.setattr(checks, "LIMIT", 0.5)
    with FakeScanner(load_fixture("synthetic/flatbed-adf")) as scanner:
        with pytest.raises(AssertionError):
            await run(CHECKS[check], Broken(scanner))
