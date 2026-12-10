"""Against the real `scanimage` and SANE's own `test` driver, where they are installed.

The fake one shows that the backend does what its author thinks SANE does; this one, what SANE does.
"""

import asyncio
import shutil
from collections.abc import AsyncIterator
from contextlib import aclosing
from pathlib import Path
from typing import Any

import pytest
from zxanner_device.backend import DeliveredPage, DeviceDescriptor
from zxanner_device.capabilities import ColorMode, Region, Resolution
from zxanner_device.errors import ErrorCode, ScannerError
from zxanner_device.quirks import QuirkBook
from zxanner_device.suggest import suggest
from zxanner_device.validate import ValidatedRequest, require
from zxanner_sane.backend import SaneBackend

pytestmark = pytest.mark.skipif(
    shutil.which("scanimage") is None, reason="SANE's command line tools are not installed"
)

INCH = Region(width=25, height=25)


class Real:
    def __init__(self, backend: SaneBackend, device: DeviceDescriptor) -> None:
        self.backend, self.device = backend, device

    async def request(self, source: str = "flatbed", **more: Any) -> ValidatedRequest:
        caps = await self.backend.capabilities(self.device.id)
        low = suggest(caps, source=source, resolution=Resolution.square(100))
        return require(low.model_copy(update={"regions": (INCH,)} | more), caps)

    async def scan(self, source: str = "flatbed", **more: Any) -> list[DeliveredPage]:
        job = await self.backend.start(self.device.id, await self.request(source, **more))
        return [page async for page in self.backend.pages(job)]


@pytest.fixture
async def real(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[Real]:
    (tmp_path / "dll.conf").write_text("test\n")
    monkeypatch.setenv("SANE_CONFIG_DIR", str(tmp_path))
    monkeypatch.delenv("ZXANNER_SCANIMAGE")  # see the conftest at the root
    backend = SaneBackend(QuirkBook())
    found = await backend.discover(1)
    yield Real(backend, next(d for d in found if d.address.startswith("test:")))
    await backend.close()


async def test_what_the_test_device_declares(real: Real) -> None:
    caps = await real.backend.capabilities(real.device.id)
    assert (caps.make, caps.model) == ("Noname", "frontend-tester")
    assert [s.name for s in caps.sources] == ["flatbed", "feeder"]
    flatbed = caps.sources[0]
    assert (flatbed.maximum.width, flatbed.maximum.height) == (200, 200)
    assert {(c.mode.value, c.bits) for c in flatbed.colors} == {
        ("grey", 8), ("grey", 16), ("color", 8), ("color", 16),
    }  # fmt: skip
    assert flatbed.profiles[0].resolutions.accepts(Resolution.square(1200))
    assert "sane.test-picture" in {e.name for e in caps.extras}


@pytest.mark.parametrize("color", [ColorMode.GREY, ColorMode.COLOR])
@pytest.mark.parametrize("bits", [8, 16])
@pytest.mark.parametrize("format", ["image/png", "image/tiff"])
async def test_pages_come_as_asked_for(
    real: Real, color: ColorMode, bits: int, format: str
) -> None:
    (page,) = await real.scan(color=color, bits=bits, format=format)
    assert page.warnings == ()
    assert (page.channels, page.bits, page.mime) == (color.channels, bits, format)
    assert page.width == pytest.approx(25 / 25.4 * 100, abs=2)


async def test_the_feeder_runs_empty_after_ten(real: Real) -> None:
    pages = await real.scan("feeder")
    assert [p.number for p in pages] == list(range(1, 11))


async def test_an_extra_reaches_the_device(real: Real) -> None:
    black, white = [
        (await real.scan(extras={"sane.test-picture": picture}))[0].data
        for picture in ("Solid black", "Solid white")
    ]
    assert black != white


@pytest.mark.parametrize(
    ("status", "code"),
    [
        ("DEVICE_BUSY", ErrorCode.BUSY),
        ("JAMMED", ErrorCode.JAM),
        ("COVER_OPEN", ErrorCode.COVER_OPEN),
        ("NO_DOCS", ErrorCode.FEEDER_EMPTY),
        ("IO_ERROR", ErrorCode.DEVICE_ERROR),
        ("ACCESS_DENIED", ErrorCode.UNREACHABLE),
    ],
)
async def test_every_way_to_fail_has_its_code(real: Real, status: str, code: ErrorCode) -> None:
    with pytest.raises(ScannerError) as caught:
        await real.scan(extras={"sane.read-return-value": f"SANE_STATUS_{status}"})
    assert caught.value.code is code, caught.value.backend_detail


async def test_stopping_a_scan_leaves_the_device_free(real: Real) -> None:
    # Ten pages of 270 MB each: far more than it can be through with.
    size = {"regions": (Region(width=200, height=200),), "resolution": Resolution.square(1200)}
    slow = await real.request(
        "feeder", color=ColorMode.COLOR, extras={"sane.read-delay": True}, **size
    )
    job = await real.backend.start(real.device.id, slow)

    async def collect() -> None:
        async with aclosing(real.backend.pages(job)) as pages:
            async for _ in pages:
                pass

    task = asyncio.create_task(collect())
    await asyncio.sleep(0.5)
    await real.backend.cancel(job)
    with pytest.raises(ScannerError) as caught:
        await task
    assert caught.value.code is ErrorCode.CANCELLED
    assert len(await real.scan()) == 1


async def test_a_device_that_is_not_there(real: Real) -> None:
    with pytest.raises(ScannerError) as caught:
        await real.backend.connect("test:no-such-device")
    assert caught.value.code is ErrorCode.UNREACHABLE
