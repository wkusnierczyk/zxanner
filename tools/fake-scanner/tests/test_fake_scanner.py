import json
import shutil
from collections.abc import AsyncIterator, Callable, Iterator
from pathlib import Path

import pytest
from fake_scanner import FakeScanner, Faults, find_fixtures, load_fixture, photo_sheet, text_sheet
from zxanner_device.backend import DeliveredPage, FeederState, ScanRequest
from zxanner_device.errors import ErrorCode, ScannerError
from zxanner_device.quirks import Match, Quirk, QuirkBook, QuirkFile
from zxanner_device.validate import require
from zxanner_escl.backend import EsclBackend
from zxanner_escl.client import Timeouts

ADF, DUPLEX, JPEG = "synthetic/flatbed-adf", "synthetic/duplex-adf", "synthetic/flatbed-jpeg-only"


@pytest.fixture
def fake() -> Iterator[Callable[..., FakeScanner]]:
    running: list[FakeScanner] = []

    def start(name: str = ADF, faults: Faults | None = None, **more: object) -> FakeScanner:
        scanner = FakeScanner(load_fixture(name), faults=faults, **more)  # type: ignore[arg-type]
        running.append(scanner.start())
        return scanner

    yield start
    for scanner in running:
        scanner.stop()


OPEN: list[EsclBackend] = []


@pytest.fixture(autouse=True)
async def close_backends() -> AsyncIterator[None]:
    yield
    while OPEN:
        await OPEN.pop().close()


class Client:
    def __init__(self, scanner: FakeScanner, *effects: object) -> None:
        book = QuirkBook()
        if effects:
            quirks = tuple(
                Quirk.model_validate({"id": f"q{i}", "effect": e, "evidence": "x"})
                for i, e in enumerate(effects)
            )
            match = Match(make="Synthetic", model="*")
            book = QuirkBook([QuirkFile(version=1, match=match, quirks=quirks)])
        self.scanner = scanner
        self.backend = EsclBackend(book, timeouts=Timeouts(request=5, page=5, page_poll=0.02))
        OPEN.append(self.backend)

    async def scan(self, **changes: object) -> list[DeliveredPage]:
        self.pages: list[DeliveredPage] = []
        device = await self.backend.connect(self.scanner.address)
        fields: dict[str, object] = {
            "source": "flatbed",
            "color": "color",
            "resolution": {"x": 75, "y": 75},
            "format": "image/jpeg",
        }
        request = ScanRequest.model_validate(fields | changes)
        validated = require(request, await self.backend.capabilities(device.id))
        job = await self.backend.start(device.id, validated)
        async for page in self.backend.pages(job):
            self.pages.append(page)
        return self.pages


FEEDER = {"source": "feeder", "color": "grey", "resolution": {"x": 150, "y": 150}}
Fake = Callable[..., FakeScanner]


async def failure(client: Client, **changes: object) -> ErrorCode:
    with pytest.raises(ScannerError) as caught:
        await client.scan(**changes)
    return caught.value.code


def test_the_synthetic_fixtures_say_what_they_are() -> None:
    found = {f.name: f for f in find_fixtures("escl")}
    assert {ADF, DUPLEX, JPEG} <= found.keys()
    assert all(found[name].provenance == "synthetic" for name in (ADF, DUPLEX, JPEG))


async def test_a_flatbed_page_has_the_size_asked_for(fake: Fake) -> None:
    (page,) = await Client(fake()).scan()
    assert (page.width, page.height, page.channels, page.warnings) == (638, 877, 3, ())


async def test_a_scan_is_repeatable(fake: Fake) -> None:
    client = Client(fake())
    for mime in ("image/jpeg", "image/png", "application/pdf"):
        (one,), (two,) = await client.scan(format=mime), await client.scan(format=mime)
        assert one.data == two.data


async def test_a_batch_takes_the_sheets_in_order(fake: Fake) -> None:
    client = Client(fake(sheets=4))
    pages = await client.scan(**FEEDER)
    assert len({p.data for p in pages}) == 4
    assert client.scanner.sheets_left == 0
    # An A4 sheet ends before the feeder's longest page does.
    assert pages[0].height == pytest.approx(297 / 25.4 * 150, abs=1)
    assert all(p.warnings == () for p in pages)
    assert await failure(client, **FEEDER) is ErrorCode.FEEDER_EMPTY


async def test_duplex_delivers_both_sides(fake: Fake) -> None:
    client = Client(fake(DUPLEX, sheets=2))
    asked = {"source": "feeder_duplex", "format": "image/png", "resolution": {"x": 100, "y": 100}}
    pages = await client.scan(**asked)
    assert len({p.data for p in pages}) == 4


async def test_several_regions_in_one_job(fake: Fake) -> None:
    client = Client(fake(JPEG, platen=photo_sheet()))
    regions = [{"width": 50.8, "height": 25.4}, {"x": 60, "width": 25.4, "height": 25.4}]
    pages = await client.scan(regions=regions)
    assert [(p.width, p.height) for p in pages] == [(150, 75), (75, 75)]


async def test_a_jam_then_the_rest_of_the_batch(fake: Fake) -> None:
    client = Client(fake(sheets=3, faults=Faults(jam_after=2)))
    assert await failure(client, **FEEDER) is ErrorCode.JAM
    assert len(client.pages) == 2
    assert await failure(client, **FEEDER) is ErrorCode.JAM
    client.scanner.clear_jam()
    assert len(await client.scan(**FEEDER)) == 1


async def test_other_faults(fake: Fake) -> None:
    assert await failure(Client(fake(faults=Faults(busy=1)))) is ErrorCode.BUSY
    assert (
        await failure(Client(fake(faults=Faults(cover_open=True))), **FEEDER)
        is ErrorCode.COVER_OPEN
    )
    assert (
        await failure(Client(fake(faults=Faults(abort_after=1))), **FEEDER)
        is ErrorCode.DEVICE_ERROR
    )


async def test_wrong_deliveries_are_warned_about(fake: Fake) -> None:
    (page,) = await Client(fake(faults=Faults(deliver_dpi=150))).scan()
    assert [w.code for w in page.warnings] == ["delivered_resolution_mismatch"]
    (page,) = await Client(fake(faults=Faults(deliver_mode="grey"))).scan()
    assert [w.code for w in page.warnings] == ["delivered_color_mode_mismatch"]


async def test_a_sleeping_device_wakes_up(fake: Fake) -> None:
    client = Client(fake(), {"retry_wake_after_ms": 50, "max_retries": 40})
    device = await client.backend.connect(client.scanner.address)
    client.scanner.sleep(0.3)
    assert (await client.backend.status(device.id)).feeder is FeederState.LOADED


async def test_a_device_that_keeps_its_job_needs_the_quirk(fake: Fake) -> None:
    client = Client(fake(faults=Faults(keep_job=True)))
    await client.scan()
    assert await failure(client) is ErrorCode.BUSY
    cured = Client(fake(faults=Faults(keep_job=True)), "always_delete_job_after_last_page")
    await cured.scan()
    assert len(await cured.scan()) == 1


async def test_a_recorded_job_gives_its_shape_to_the_page(fake: Fake, tmp_path: Path) -> None:
    folder = tmp_path / "acme" / "one"
    shutil.copytree(load_fixture(ADF).path, folder)
    (folder / "jobs").mkdir()
    job = {
        "settings": {"source": "Platen", "resolution": [75, 75]},
        "pages": [{"mime": "image/png", "width": 100, "height": 200, "channels": 1, "bits": 8}],
    }
    (folder / "jobs" / "one.json").write_text(json.dumps(job))
    (page,) = await Client(fake(str(folder))).scan()
    assert (page.mime, page.width, page.height, page.channels) == ("image/png", 100, 200, 1)
    assert "delivered_format_mismatch" in [w.code for w in page.warnings]


async def test_it_is_controlled_over_http(fake: Fake) -> None:
    import httpx

    scanner = fake(sheets=[text_sheet("Only one")])
    async with httpx.AsyncClient(base_url=f"http://{scanner.address}") as http:
        change = {"load": 5, "glass": "photos", "faults": {"busy": 1}}
        assert (await http.put("/fake", json=change)).status_code == 200
        state = (await http.get("/fake")).json()
        assert (state["sheets"], state["faults"]["busy"]) == (5, 1)
        assert (await http.put("/fake", json={"faults": {"fire": 1}})).status_code == 400


async def test_what_was_not_declared_is_refused(fake: Fake) -> None:
    import httpx

    scanner = fake()
    async with httpx.AsyncClient(base_url=f"http://{scanner.address}") as http:
        assert (await http.post("/eSCL/ScanJobs", content=b"<a/>")).status_code == 409
        assert (await http.post("/eSCL/ScanJobs", content=b"<a")).status_code == 400
