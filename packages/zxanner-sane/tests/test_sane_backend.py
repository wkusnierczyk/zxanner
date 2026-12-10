import asyncio
from contextlib import aclosing
from pathlib import Path

import pytest
from sane_bench import COMMAND, FakeSane
from zxanner_device.backend import DeliveredPage, ScannerBackend
from zxanner_device.errors import ErrorCode, ScannerError
from zxanner_device.quirks import Match, Quirk, QuirkBook, QuirkFile
from zxanner_device.recording import recorders
from zxanner_device.registry import available
from zxanner_device.suggest import suggest
from zxanner_device.validate import require
from zxanner_sane.backend import SaneBackend, Timeouts
from zxanner_sane.command import Finished, error_of


async def scan(
    backend: ScannerBackend, address: str, source: str, **changes: object
) -> list[DeliveredPage]:
    device = await backend.connect(address)
    caps = await backend.capabilities(device.id)
    low = {"resolution": caps.sources[0].profiles[0].resolutions.nearest(_dpi(100))[0]}
    request = suggest(caps, source=source, **low).model_copy(update=changes)  # type: ignore[arg-type]
    job = await backend.start(device.id, require(request, caps))
    return [page async for page in backend.pages(job)]


def _dpi(value: int):  # type: ignore[no-untyped-def]
    from zxanner_device.capabilities import Resolution

    return Resolution.square(value)


async def failure(backend: ScannerBackend, address: str, source: str) -> ScannerError:
    with pytest.raises(ScannerError) as caught:
        await scan(backend, address, source)
    return caught.value


async def test_discovery_leaves_network_scanners_to_the_backend_that_reaches_them(
    sane: FakeSane,
) -> None:
    backend = sane.backend(QuirkBook())
    (found,) = await backend.discover(1)
    assert (found.make, found.model) == ("Synthetic", "USB Flatbed ADF")
    assert found.id.startswith("sane-synthetic-usb-flatbed-adf-")


async def test_a_usb_device_keeps_its_id_when_it_is_plugged_in_again(sane: FakeSane) -> None:
    one = await sane.backend(QuirkBook()).connect(sane.address)
    moved = one.model_copy(update={"address": "synthetic:libusb:003:017"})
    assert moved.id == one.id
    assert "libusb" not in one.serial


async def test_extras_and_adjustments_reach_the_device(sane: FakeSane) -> None:
    changes = {"adjustments": {"brightness": 5}, "extras": {"sane.lamp-off-time": "15"}}
    assert len(await scan(sane.backend(QuirkBook()), sane.address, "flatbed", **changes)) == 1


async def test_old_versions_end_every_batch_with_the_feeders_status(sane: FakeSane) -> None:
    sane.change(old_exit=True, sheets=2)
    assert len(await scan(sane.backend(QuirkBook()), sane.address, "feeder")) == 2
    assert (
        await failure(sane.backend(QuirkBook()), sane.address, "feeder")
    ).code is ErrorCode.FEEDER_EMPTY


async def test_a_busy_device_is_asked_again_only_if_a_quirk_says_so(sane: FakeSane) -> None:
    sane.change(busy=2)
    assert (
        await failure(sane.backend(QuirkBook()), sane.address, "flatbed")
    ).code is ErrorCode.BUSY
    sane.change(busy=2)
    quirk = Quirk.model_validate(
        {"id": "grace", "effect": {"retry_busy_after_ms": 1, "max_retries": 2}, "evidence": "x"}
    )
    book = QuirkBook(
        [QuirkFile(version=1, match=Match(make="Synthetic", model="*"), quirks=(quirk,))]
    )
    assert len(await scan(sane.backend(book), sane.address, "flatbed")) == 1


async def test_a_second_job_is_refused_while_one_runs(sane: FakeSane) -> None:
    backend = sane.backend(QuirkBook())
    device = await backend.connect(sane.address)
    caps = await backend.capabilities(device.id)
    request = require(suggest(caps, source="flatbed"), caps)
    job = await backend.start(device.id, request)
    with pytest.raises(ScannerError) as caught:
        await backend.start(device.id, request)
    assert caught.value.code is ErrorCode.BUSY
    assert (await backend.status(device.id)).active_jobs == 1
    await backend.cancel(job)


async def test_a_stopped_task_stops_the_scan_and_leaves_no_files(
    sane: FakeSane, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import tempfile

    (tmp_path / "t").mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "t"))
    sane.change(sheets=50, page_delay=0.1)
    backend = sane.backend(QuirkBook())
    device = await backend.connect(sane.address)
    caps = await backend.capabilities(device.id)
    seen = asyncio.Event()

    async def collect() -> None:
        job = await backend.start(device.id, require(suggest(caps, source="feeder"), caps))
        async with aclosing(backend.pages(job)) as pages:
            async for _ in pages:
                seen.set()

    task = asyncio.create_task(collect())
    await seen.wait()
    assert sane.active_jobs() == 1
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert sane.active_jobs() == 0
    assert list((tmp_path / "t").iterdir()) == []


async def test_without_scanimage(sane: FakeSane) -> None:
    backend = SaneBackend(QuirkBook(), command=["/no/such/scanimage"])
    with pytest.raises(ScannerError) as caught:
        await backend.discover(1)
    assert caught.value.code is ErrorCode.BACKEND_MISSING
    assert "sane-utils" in caught.value.detail


async def test_a_scanimage_that_hangs_is_stopped(sane: FakeSane) -> None:
    hangs = ["sh", "-c", "sleep 60; true", "x"]
    backend = SaneBackend(QuirkBook(), command=hangs, timeouts=Timeouts(ask=0.2))
    with pytest.raises(ScannerError) as caught:
        await backend.connect("x")
    assert caught.value.code is ErrorCode.TIMEOUT


async def test_a_name_that_looks_like_an_option_stays_a_name(sane: FakeSane) -> None:
    with pytest.raises(ScannerError) as caught:
        await sane.backend(QuirkBook()).connect("--help")
    assert caught.value.code is ErrorCode.UNREACHABLE


@pytest.mark.parametrize(
    ("status", "said", "code"),
    [
        (7, "scanimage: sane_start: Document feeder out of documents", ErrorCode.FEEDER_EMPTY),
        (1, "scanimage: sane_start: Document feeder jammed", ErrorCode.JAM),
        (8, "", ErrorCode.COVER_OPEN),
        (
            11,
            "scanimage: open of device x failed: Access to resource has been denied",
            ErrorCode.UNREACHABLE,
        ),
        (1, "scanimage: something new", ErrorCode.PROTOCOL_ERROR),
    ],
)
def test_how_it_ended(status: int, said: str, code: ErrorCode) -> None:
    error = error_of(Finished((), status, "", said, 0))
    assert error.code is code
    assert error.backend_detail["exit_status"] == status


async def test_it_is_installed_as_a_plugin_and_can_be_probed(
    sane: FakeSane, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from zxanner_probe.__main__ import main

    assert "sane" in available()
    assert "sane" in recorders()
    script = tmp_path / "scanimage"
    script.write_text(f'#!/bin/sh\nexec {COMMAND[0]} {COMMAND[1]} "$@"\n')
    script.chmod(0o755)
    monkeypatch.setenv("ZXANNER_SCANIMAGE", str(script))
    out = tmp_path / "out"
    only = [
        "--only",
        "color=grey",
        "--only",
        "format=png",
        "--only",
        "source=flatbed",
        "--limit",
        "2",
    ]
    arguments = [sane.address, "--backend", "sane", "--root", str(out), "--as", "acme/usb", *only]
    assert await asyncio.to_thread(main, arguments) == 0
    written = {
        p.relative_to(out / "fixtures/acme/usb").as_posix() for p in (out / "fixtures").rglob("*.*")
    }
    assert {
        "meta.yaml",
        "list.txt",
        "options.txt",
        "options-flatbed.txt",
        "options-feeder.txt",
    } <= written
    assert "jobs/flatbed-grey8-75-png.json" in written


async def test_a_helper_that_outlives_scanimage_does_not_hold_anything_up(sane: FakeSane) -> None:
    sane.change(helper=True, sheets=2)
    backend = sane.backend(QuirkBook())
    async with asyncio.timeout(25):  # the helper stays for 30 seconds
        assert len(await scan(backend, sane.address, "feeder")) == 2
        assert len(await scan(backend, sane.address, "flatbed")) == 1
        sane.change(sheets=0)
        error = await failure(backend, sane.address, "feeder")
    assert error.code is ErrorCode.FEEDER_EMPTY


async def test_cancelling_with_such_a_helper(sane: FakeSane) -> None:
    sane.change(helper=True, sheets=50, page_delay=0.2)
    backend = sane.backend(QuirkBook())
    device = await backend.connect(sane.address)
    caps = await backend.capabilities(device.id)
    job = await backend.start(device.id, require(suggest(caps, source="feeder"), caps))
    async with asyncio.timeout(10):
        with pytest.raises(ScannerError) as caught:
            async for _ in backend.pages(job):
                await backend.cancel(job)
    assert caught.value.code is ErrorCode.CANCELLED
    assert sane.active_jobs() == 0
