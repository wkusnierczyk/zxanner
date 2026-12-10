import asyncio
import threading
import time
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pytest
from core_samples import add_page
from fake_scanner import FakeScanner, Faults, blank_sheet, load_fixture, photo_sheet, text_sheet
from pages import raster
from PIL import Image
from zxanner_core.records import Duplex, JobRecord, JobState
from zxanner_core.render import Renderer
from zxanner_core.runner import Event, Runner
from zxanner_core.storage import Storage
from zxanner_core.workflows import (
    DuplexCountMismatch,
    find_photos,
    finish_duplex,
    interleave,
    preview_request,
    split_jobs,
    split_photos,
    workflows,
)
from zxanner_core.workflows.duplex import NotDuplex, turn_over
from zxanner_core.workflows.photos import NoPhotos
from zxanner_device.backend import DeviceDescriptor, ScanRequest
from zxanner_device.capabilities import Capabilities, Resolution
from zxanner_device.manager import DeviceManager
from zxanner_device.suggest import suggest


@dataclass
class Bench:
    """A fake scanner with everything needed to run jobs on it."""

    scanner: FakeScanner
    runner: Runner
    device: DeviceDescriptor
    capabilities: Capabilities
    events: list[Event] = field(default_factory=list)

    @property
    def storage(self) -> Storage:
        return self.runner.storage

    def request(self, source: str, dpi: int = 150) -> ScanRequest:
        return suggest(self.capabilities, source=source, resolution=Resolution.square(dpi))

    async def scan(self, source: str, dpi: int = 150, **more: str) -> JobRecord:
        job = self.runner.prepare(self.device, self.request(source, dpi), **more)  # type: ignore[arg-type]
        return await self.runner.run(job)


Make = Callable[..., "asyncio.Future[Bench]"]


@pytest.fixture
async def bench(storage: Storage) -> AsyncIterator[Make]:
    opened: list[tuple[FakeScanner, DeviceManager]] = []

    async def make(name: str = "flatbed-adf", **more: object) -> Bench:
        scanner = FakeScanner(load_fixture(f"synthetic/{name}"), **more)  # type: ignore[arg-type]
        manager = DeviceManager.installed()
        opened.append((scanner.start(), manager))
        device = await manager.connect(scanner.address)
        made = Bench(
            scanner, Runner(manager, storage), device, await manager.capabilities(device.id)
        )
        made.runner._listener = made.events.append
        return made

    yield make  # type: ignore[misc]
    for scanner, manager in opened:
        await manager.close()
        scanner.stop()


def titles(bench: Bench, document: str) -> list[int]:
    """Which sheet side each page shows, told by the sum of its pixels."""
    renderer = Renderer(bench.storage)
    recipes = bench.storage.document(document).pages
    from zxanner_core.recipe import Recipe

    return [
        int(renderer.render(bench.storage.page(p.page), Recipe()).raster.pixels.sum())
        for p in recipes
    ]


async def test_a_scan_ends_completed_with_its_pages_stored(bench: Make) -> None:
    b = await bench()
    job = await b.scan("flatbed")
    assert (job.state, len(job.pages)) == (JobState.COMPLETED, 1)
    assert b.storage.job(job.id) == job
    page = b.storage.page(job.pages[0])
    assert (page.job, page.device.id, page.lossless) == (job.id, b.device.id, True)
    assert b.storage.devices() == [b.device]
    kinds = [(e.kind, e.data.get("state")) for e in b.events]
    assert kinds == [
        ("state_changed", "requested"),
        ("state_changed", "validated"),
        ("state_changed", "submitted"),
        ("state_changed", "receiving"),
        ("page_received", None),
        ("state_changed", "completed"),
    ]
    assert [id for id, _, _ in b.storage.events(job.id)] == [e.id for e in b.events]


async def test_a_rejected_request_never_reaches_the_device(bench: Make) -> None:
    b = await bench()
    job = await b.scan("flatbed", 200)
    assert job.state is JobState.REJECTED
    assert b.scanner.jobs == []
    (rejected,) = [e for e in b.events if e.kind == "rejected"]
    assert rejected.data["problems"][0]["code"] == "resolution_unsupported"


async def test_a_delivery_warning_is_an_event(bench: Make) -> None:
    b = await bench(faults=Faults(deliver_dpi=300))
    await b.scan("flatbed", 150)
    (event,) = [e for e in b.events if e.kind == "delivery_warning"]
    assert event.data["warning"]["code"] == "delivered_resolution_mismatch"


async def test_a_batch_with_a_jam_goes_on_in_the_same_document(bench: Make) -> None:
    b = await bench(sheets=4, faults=Faults(jam_after=2))
    document = b.storage.create_document(name="Stack")
    job = await b.scan("feeder", document=document.id, workflow="batch")
    assert (job.state, len(job.pages)) == (JobState.JAM, 2)
    assert job.state.resumable
    b.scanner.clear_jam()
    again = await b.runner.run(await b.runner.resume(job))
    assert (again.state, len(again.pages)) == (JobState.COMPLETED, 2)
    pages = [p.page for p in b.storage.document(document.id).pages]
    assert pages == [*job.pages, *again.pages]
    assert len(set(titles(b, document.id))) == 4


async def test_an_empty_feeder_is_a_state_to_go_on_from(bench: Make) -> None:
    b = await bench(sheets=0)
    job = await b.scan("feeder", document=b.storage.create_document().id)
    assert job.state is JobState.FEEDER_EMPTY
    b.scanner.load(1)
    assert (await b.runner.run(await b.runner.resume(job))).state is JobState.COMPLETED


async def test_blank_pages_are_flagged_and_stay(bench: Make) -> None:
    b = await bench(sheets=[text_sheet("One"), blank_sheet(), text_sheet("Three")])
    document = b.storage.create_document()
    await b.scan("feeder", document=document.id)
    assert [p.blank for p in b.storage.document(document.id).pages] == [False, True, False]


async def test_native_duplex(bench: Make) -> None:
    b = await bench("duplex-adf", sheets=2)
    document = b.storage.create_document()
    job = await b.scan("feeder_duplex", document=document.id, workflow="duplex")
    assert len(job.pages) == 4
    assert len(set(titles(b, document.id))) == 4


async def test_manual_duplex_puts_the_sides_together(bench: Make) -> None:
    sheets = [text_sheet(f"Sheet {n}", back=f"Back {n}") for n in range(1, 4)]
    b = await bench(sheets=sheets)
    document = b.storage.create_document(duplex=Duplex())
    await b.scan("feeder", document=document.id, workflow="manual_duplex")
    assert b.storage.document(document.id).pages == ()
    turn_over(b.storage, document.id)
    turned = [text_sheet(f"Back {n}") for n in (3, 2, 1)]  # the last sheet is on top now
    b.scanner.load(turned)
    await b.scan("feeder", document=document.id, workflow="manual_duplex")
    done = finish_duplex(b.storage, document.id)
    assert done.duplex is None
    expected = b.storage.create_document()
    b.scanner.load([text_sheet(t) for n in (1, 2, 3) for t in (f"Sheet {n}", f"Back {n}")])
    await b.scan("feeder", document=expected.id)
    assert titles(b, document.id) == titles(b, expected.id)
    with pytest.raises(NotDuplex):
        finish_duplex(b.storage, document.id)


async def test_unequal_counts_are_told_and_nothing_is_lost(bench: Make) -> None:
    b = await bench(sheets=3)
    document = b.storage.create_document(duplex=Duplex())
    await b.scan("feeder", document=document.id)
    turn_over(b.storage, document.id)
    b.scanner.load(2)
    await b.scan("feeder", document=document.id)
    with pytest.raises(DuplexCountMismatch) as caught:
        finish_duplex(b.storage, document.id)
    assert (caught.value.fronts, caught.value.backs) == (3, 2)
    assert caught.value.code == "duplex_count_mismatch"
    turn_over(b.storage, document.id)  # scan the backs again
    b.scanner.load(2)
    await b.scan("feeder", document=document.id)
    assert len(finish_duplex(b.storage, document.id, "as_scanned").pages) == 5


def test_interleaving() -> None:
    assert interleave((1, 3, 5), (6, 4, 2), reversed=True) == (1, 2, 3, 4, 5, 6)
    assert interleave((1, 3), (2, 4), reversed=False) == (1, 2, 3, 4)
    assert interleave((), (), reversed=True) == ()


async def test_cancelling(bench: Make) -> None:
    b = await bench(sheets=20, faults=Faults(page_delay=0.05))
    job = b.runner.prepare(b.device, b.request("feeder"))
    task = asyncio.create_task(b.runner.run(job))
    while not any(e.kind == "page_received" for e in b.events):
        await asyncio.sleep(0.01)
    assert await b.runner.cancel(job.id, JobState.CANCELLED_BY_CLIENT)
    ended = await task
    assert ended.state is JobState.CANCELLED_BY_CLIENT
    assert ended.pages
    assert len(b.scanner.deleted) == 1
    assert not await b.runner.cancel(job.id)


async def test_a_stopped_task_leaves_a_job_that_says_so(bench: Make) -> None:
    b = await bench(sheets=20, faults=Faults(page_delay=0.05))
    job = b.runner.prepare(b.device, b.request("feeder"))
    task = asyncio.create_task(b.runner.run(job))
    while not any(e.kind == "page_received" for e in b.events):
        await asyncio.sleep(0.01)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert b.storage.job(job.id).state is JobState.CANCELLED_BY_CLIENT
    assert len(b.scanner.deleted) == 1


async def test_photos_on_the_glass_become_pages(bench: Make) -> None:
    b = await bench(platen=photo_sheet(3))
    job = await b.scan("flatbed", 150, workflow="photo_split")
    document = split_photos(b.storage, b.storage.page(job.pages[0]), name="Holiday")
    assert len(document.pages) == 3
    assert {p.page for p in document.pages} == {job.pages[0]}
    renderer = Renderer(b.storage)
    for entry in document.pages:
        from zxanner_core.recipe import RecipeBook

        cut = renderer.render(b.storage.page(entry.page), RecipeBook().get(entry.recipe)).raster
        # No paper left at the rim: the photos are darker than it everywhere.
        rim = np.concatenate([cut.pixels[0], cut.pixels[-1], cut.pixels[:, 0], cut.pixels[:, -1]])
        assert (rim.min(axis=1) < 235).mean() > 0.97


def test_photos_are_found_where_they_lie() -> None:
    glass = Image.new("RGB", (1240, 1754), (250, 250, 250))
    placed = [
        ((100, 100), (600, 400), 5.0),
        ((750, 150), (300, 420), -3.0),
        ((200, 900), (800, 500), 0.0),
    ]
    for (left, top), size, angle in placed:
        photo = Image.new("RGBA", size, (90, 120, 60, 255)).rotate(-angle, expand=True, resample=3)
        glass.paste(photo, (left, top), photo)
    found = find_photos(raster(glass), trim=0)
    assert len(found) == 3
    for photo, (_, (width, height), angle) in zip(found, placed, strict=True):
        assert photo.angle == pytest.approx(angle, abs=0.3)
        assert photo.width == pytest.approx(width / 150 * 25.4, abs=0.6)
        assert photo.height == pytest.approx(height / 150 * 25.4, abs=0.6)


def test_no_photos(storage: Storage) -> None:
    page = add_page(storage, Image.new("RGB", (620, 877), "white"))
    with pytest.raises(NoPhotos):
        split_photos(storage, page)


async def test_preview_and_regions(bench: Make) -> None:
    b = await bench()
    preview = preview_request(b.capabilities)
    assert preview is not None
    assert (preview.source, preview.resolution) == ("flatbed", Resolution.square(75))
    two = preview.model_copy(
        update={"regions": ScanRequest.model_validate(preview.model_dump() | {"regions": [
            {"width": 50, "height": 50}, {"x": 60, "width": 50, "height": 50}]}).regions}
    )  # fmt: skip
    assert len(split_jobs(two, b.capabilities)) == 2
    several = await bench("flatbed-jpeg-only")
    assert split_jobs(two, several.capabilities) == [two]
    assert preview_request((await bench("duplex-adf")).capabilities) is None


async def test_workflows_follow_the_capabilities(bench: Make) -> None:
    def offered(capabilities: Capabilities) -> set[str]:
        return {w.name for w in workflows(capabilities) if w.available}

    glass = {"scan", "preview", "photo_split", "multi_pass"}
    assert offered((await bench()).capabilities) == glass | {"batch", "manual_duplex"}
    assert offered((await bench("duplex-adf")).capabilities) == {"batch", "duplex"}
    assert offered((await bench("flatbed-jpeg-only")).capabilities) == glass
    assert all(
        w.needs for w in workflows((await bench("duplex-adf")).capabilities) if not w.available
    )


async def test_what_the_device_said_stays_with_a_failed_job(
    bench: Make, caplog: pytest.LogCaptureFixture
) -> None:
    b = await bench(faults=Faults(busy=5))
    job = await b.scan("flatbed")
    assert job.state is JobState.BUSY
    assert job.backend_detail["http_status"] == 503
    assert b.runner.storage.job(job.id).backend_detail == job.backend_detail
    assert f"job {job.id}" in caplog.text
    assert "503" in caplog.text


async def test_a_page_that_is_being_stored_when_the_scan_is_stopped_is_kept(
    bench: Make, monkeypatch: pytest.MonkeyPatch
) -> None:
    b = await bench(sheets=3)
    storing = threading.Event()
    store = b.runner._store

    def slowly(*args: Any) -> Any:
        storing.set()
        time.sleep(0.3)
        return store(*args)

    monkeypatch.setattr(b.runner, "_store", slowly)
    document = b.storage.create_document().id
    task = asyncio.create_task(b.scan("feeder", document=document))
    await asyncio.to_thread(storing.wait)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    (job,) = b.storage.jobs()
    (page,) = b.storage.pages()
    assert job.state.terminal
    assert job.pages == (page.id,)
    assert [entry.page for entry in b.storage.document(document).pages] == [page.id]
