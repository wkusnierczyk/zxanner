import asyncio
import re
from collections.abc import AsyncIterator, Callable
from contextlib import aclosing

import httpx
import pytest
from escl_samples import CAPABILITIES, status
from zxanner_device.backend import (
    DeliveredPage,
    DeviceState,
    JobHandle,
    ScannerBackend,
    ScanRequest,
)
from zxanner_device.errors import ErrorCode, ScannerError
from zxanner_device.quirks import Match, Quirk, QuirkBook, QuirkFile
from zxanner_device.registry import available
from zxanner_device.validate import ValidatedRequest, require
from zxanner_escl.backend import EsclBackend
from zxanner_escl.client import Timeouts, base_url
from zxanner_escl.discovery import Service, once_each

FAST = Timeouts(request=1, page=0.3, page_poll=0.01)
JOB = "http://elsewhere.invalid:80/eSCL/ScanJobs/42"


class Device(httpx.AsyncBaseTransport):
    """Answers as a device would; `log` is what it was asked, capabilities and status aside."""

    def __init__(self, pages: int = 1) -> None:
        self.pages = pages
        self.status = status()
        self.log: list[str] = []
        self.busy = 0
        self.asleep = 0
        self.created = 201
        self.after = 404
        self.hook: Callable[[], None] = lambda: None
        self.not_ready = 0

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        assert request.url.host == "acme.test"
        if self.asleep:
            self.asleep -= 1
            raise httpx.ConnectError("refused")
        return self.answer(request)

    def answer(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path.removeprefix("/eSCL")
        if path == "/ScannerCapabilities":
            return httpx.Response(200, content=CAPABILITIES)
        if path == "/ScannerStatus":
            return httpx.Response(200, content=self.status)
        self.log.append(f"{request.method} {path}")
        if request.method == "POST":
            if self.busy:
                self.busy -= 1
                return httpx.Response(503)
            return httpx.Response(self.created, headers={"Location": JOB})
        if request.method == "DELETE":
            return httpx.Response(200)
        if self.not_ready:
            self.not_ready -= 1
            return httpx.Response(503)
        if self.pages:
            self.pages -= 1
            self.hook()
            return httpx.Response(200, content=b"data", headers={"Content-Type": "image/jpeg"})
        return httpx.Response(self.after)


def book(*effects: object) -> QuirkBook:
    quirks = tuple(
        Quirk.model_validate({"id": f"q{i}", "effect": e, "evidence": "x"})
        for i, e in enumerate(effects)
    )
    return QuirkBook(
        [QuirkFile(version=1, match=Match(make="Acme", model="*"), quirks=quirks)] if quirks else []
    )


class Session:
    def __init__(self, device: Device, *effects: object) -> None:
        self.device = device
        self.backend = EsclBackend(book(*effects), timeouts=FAST, transport=device)

    async def start(self, source: str = "flatbed") -> JobHandle:
        descriptor = await self.backend.connect("acme.test")
        return await self.backend.start(descriptor.id, await self.request(descriptor.id, source))

    async def request(self, device: str, source: str) -> ValidatedRequest:
        request = ScanRequest.model_validate(
            {
                "source": source,
                "color": "grey",
                "resolution": {"x": 300, "y": 300},
                "format": "image/jpeg",
            }
        )
        return require(request, await self.backend.capabilities(device))

    async def scan(self, source: str = "flatbed") -> list[DeliveredPage]:
        job = await self.start(source)
        return [page async for page in self.backend.pages(job)]


async def fails(session: Session, source: str = "flatbed") -> ScannerError:
    with pytest.raises(ScannerError) as caught:
        await session.scan(source)
    return caught.value


def test_it_is_installed_as_a_plugin() -> None:
    assert "escl" in available()
    assert isinstance(EsclBackend(QuirkBook()), ScannerBackend)


async def test_a_flatbed_scan() -> None:
    session = Session(Device())
    (page,) = await session.scan()
    assert (page.number, page.data) == (1, b"data")
    assert session.device.log == [
        "POST /ScanJobs",
        "GET /ScanJobs/42/NextDocument",
        "GET /ScanJobs/42/NextDocument",
    ]


async def test_a_batch_ends_when_the_feeder_is_empty() -> None:
    device = Device(pages=3)
    device.hook = lambda: setattr(device, "status", status("ScannerAdfEmpty"))
    assert [p.number for p in await Session(device).scan("feeder")] == [1, 2, 3]


async def test_the_feeder_is_empty_from_the_start() -> None:
    device = Device()
    device.status = status("ScannerAdfEmpty")
    assert (await fails(Session(device), "feeder")).code is ErrorCode.FEEDER_EMPTY
    assert device.log == []


async def test_a_jam_is_told_from_the_end_of_the_batch() -> None:
    device = Device(pages=2)
    device.hook = lambda: setattr(device, "status", status("ScannerAdfJam"))
    session = Session(device)
    job = await session.start("feeder")
    pages = []
    with pytest.raises(ScannerError) as caught:
        async for page in session.backend.pages(job):
            pages.append(page)
    assert (caught.value.code, len(pages)) == (ErrorCode.JAM, 2)
    assert device.log[-1] == "DELETE /ScanJobs/42"


async def test_busy_is_reported_unless_a_quirk_says_to_wait() -> None:
    device = Device()
    device.busy = 2
    error = await fails(Session(device))
    assert (error.code, error.backend_detail["http_status"]) == (ErrorCode.BUSY, 503)
    device.busy = 2
    quirk = {"retry_busy_after_ms": 1, "max_retries": 2}
    assert len(await Session(device, quirk).scan()) == 1


async def test_a_sleeping_device_is_given_time() -> None:
    quirk = {"retry_wake_after_ms": 1, "max_retries": 2}
    session = Session(Device(), quirk)
    descriptor = await session.backend.connect("acme.test")
    session.device.asleep = 2
    assert (await session.backend.status(descriptor.id)).state is DeviceState.IDLE
    session.device.asleep = 3
    with pytest.raises(ScannerError) as caught:
        await session.backend.status(descriptor.id)
    assert caught.value.code is ErrorCode.UNREACHABLE


async def test_a_page_not_ready_is_waited_for_but_not_forever() -> None:
    device = Device()
    device.not_ready = 3
    assert len(await Session(device).scan()) == 1
    slow = Device()
    slow.not_ready = 10_000
    assert (await fails(Session(slow))).code is ErrorCode.TIMEOUT
    assert slow.log[-1] == "DELETE /ScanJobs/42"


async def test_cancel() -> None:
    session = Session(Device(pages=5))
    job = await session.start("feeder")
    pages = session.backend.pages(job)
    await anext(pages)
    await session.backend.cancel(job)
    with pytest.raises(ScannerError) as caught:
        await anext(pages)
    assert caught.value.code is ErrorCode.CANCELLED
    assert session.device.log.count("DELETE /ScanJobs/42") == 1


async def test_leaving_early_deletes_the_job() -> None:
    session = Session(Device(pages=5))
    job = await session.start("feeder")
    async with aclosing(session.backend.pages(job)) as pages:
        async for _ in pages:
            break
    assert session.device.log[-1] == "DELETE /ScanJobs/42"


async def test_a_cancelled_task_deletes_the_job() -> None:
    device = Device()
    device.not_ready = 10_000
    session = Session(device)
    task = asyncio.create_task(session.scan())
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert device.log[-1] == "DELETE /ScanJobs/42"


async def test_the_delete_quirk_applies_after_a_complete_job() -> None:
    session = Session(Device(), "always_delete_job_after_last_page")
    job = await session.start()
    assert job.quirks == ("q0",)
    assert len([p async for p in session.backend.pages(job)]) == 1
    assert session.device.log[-1] == "DELETE /ScanJobs/42"


async def test_a_job_the_device_gave_up() -> None:
    device = Device(pages=0)
    device.status = status(job="/eSCL/ScanJobs/42", job_state="Aborted")
    error = await fails(Session(device))
    assert error.code is ErrorCode.DEVICE_ERROR
    assert "SomeReason" in error.detail
    device.status = status(job="/eSCL/ScanJobs/42", job_state="Canceled")
    assert (await fails(Session(device))).code is ErrorCode.CANCELLED


async def test_answers_outside_the_protocol() -> None:
    device = Device()
    device.created = 409
    assert (await fails(Session(device))).code is ErrorCode.PROTOCOL_ERROR
    broken = Device(pages=1)
    broken.after = 500
    assert (await fails(Session(broken), "feeder")).backend_detail["http_status"] == 500


@pytest.mark.parametrize("after", [400, 404, 409, 410, 500, 503])
async def test_a_page_from_the_glass_is_complete_whatever_comes_after_it(after: int) -> None:
    device = Device()
    device.after = after
    assert len(await Session(device).scan()) == 1
    # A device that did not say that the job is gone is told to let it go.
    assert ("DELETE /ScanJobs/42" in device.log) is (after not in (404, 410))


async def test_a_page_from_the_glass_needs_no_status_after_it() -> None:
    device = Device()
    device.hook = lambda: setattr(device, "status", b"<nonsense")
    assert len(await Session(device).scan()) == 1


async def test_reaching_a_device_again_leaves_requests_under_way_alone() -> None:
    class Slow(Device):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            await asyncio.sleep(0.15 if request.url.path.endswith("Status") else 0.01)
            return self.answer(request)

    session = Session(Slow())
    descriptor = await session.backend.connect("acme.test")
    request = await session.request(descriptor.id, "feeder")
    starting = asyncio.create_task(session.backend.start(descriptor.id, request))
    await asyncio.sleep(0.02)
    await session.backend.connect("acme.test")
    assert (await starting).device == descriptor.id


async def test_a_device_reached_several_times_at_once_is_asked_one_after_the_other() -> None:
    class Single(Device):
        def __init__(self) -> None:
            super().__init__()
            self.inside = 0

        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            self.inside += 1
            assert self.inside == 1
            await asyncio.sleep(0.01)
            self.inside -= 1
            return self.answer(request)

    backend = Session(Single()).backend
    found = await asyncio.gather(*(backend.connect("acme.test") for _ in range(3)))
    assert len({d.id for d in found}) == 1


async def test_an_answer_without_end_is_cut_off() -> None:
    class Endless(Device):
        def answer(self, request: httpx.Request) -> httpx.Response:
            async def forever() -> AsyncIterator[bytes]:
                while True:
                    yield b" " * 65536

            return httpx.Response(200, content=forever())

    with pytest.raises(ScannerError) as caught:
        await Session(Endless()).backend.connect("acme.test")
    assert caught.value.code is ErrorCode.PROTOCOL_ERROR
    assert "MB" in caught.value.detail


async def test_one_odd_device_does_not_hide_the_others(caplog: pytest.LogCaptureFixture) -> None:
    class Mixed(Device):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            if request.url.host == "odd.test":
                wide = re.sub(rb"(MaxWidth>)\d+", rb"\g<1>" + b"9" * 400, CAPABILITIES)
                return httpx.Response(200, content=wide)
            return self.answer(request)

    async def all_of_them(timeout: float) -> list[Service]:
        return [
            Service("http://odd.test/eSCL", name="Odd"),
            Service("http://acme.test/eS\x01CL", name="Garbled"),
            Service("http://acme.test/eSCL", name="Here"),
        ]

    backend = EsclBackend(QuirkBook(), timeouts=FAST, transport=Mixed(), browse=all_of_them)
    assert [d.name for d in await backend.discover(0.1)] == ["Here"]
    assert "Odd" in caplog.text
    assert "Garbled" in caplog.text


async def test_an_unknown_device() -> None:
    with pytest.raises(ScannerError) as caught:
        await Session(Device()).backend.status("escl-nobody")
    assert caught.value.code is ErrorCode.DEVICE_UNKNOWN


async def test_discovery_leaves_out_what_does_not_answer(caplog: pytest.LogCaptureFixture) -> None:
    class Partly(Device):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            if request.url.host != "acme.test":
                raise httpx.ConnectError("refused")
            return self.answer(request)

    async def both(timeout: float) -> list[Service]:
        return [
            Service("http://acme.test/eSCL", name="Here"),
            Service("http://gone.test/eSCL", name="Gone"),
        ]

    quick = EsclBackend(QuirkBook(), timeouts=FAST, transport=Partly(), browse=both)
    (found,) = await quick.discover(0.1)
    assert (found.name, found.uuid, found.make) == ("Here", "1111-2222", "Acme")
    assert "Gone" in caplog.text


def test_a_device_announced_twice_is_one_device() -> None:
    plain = Service("http://10.0.0.1:80/eSCL", uuid="A")
    secure = Service("https://10.0.0.1:443/eSCL", uuid="a")
    other = Service("https://10.0.0.2:443/eSCL")
    assert once_each([secure, other, plain]) == [plain, other]


@pytest.mark.parametrize(
    ("address", "url"),
    [
        ("10.0.0.1", "http://10.0.0.1/eSCL"),
        ("scanner.local:8080", "http://scanner.local:8080/eSCL"),
        ("https://s/eSCL/", "https://s/eSCL"),
        ("http://s/other", "http://s/other"),
    ],
)
def test_addresses(address: str, url: str) -> None:
    assert base_url(address) == url


@pytest.mark.parametrize("address", ["ftp://x", "", "epson2:libusb:001:004", "http://[x"])
def test_an_address_that_is_none(address: str) -> None:
    with pytest.raises(ScannerError):
        base_url(address)
