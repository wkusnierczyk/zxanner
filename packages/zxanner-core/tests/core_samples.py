"""Made-up devices and pages that the tests of this package share."""

import io

from PIL import Image
from zxanner_core.records import JobRecord, PageRecord
from zxanner_core.storage import Storage
from zxanner_device.backend import DeliveredPage, DeviceDescriptor, ScanRequest
from zxanner_device.capabilities import (
    Capabilities,
    Color,
    ColorMode,
    DiscreteResolutions,
    Format,
    Resolution,
    SettingProfile,
    Size,
    SourceCapabilities,
)

DEVICE = DeviceDescriptor(backend="x", make="Acme", model="One", uuid="u1")


def capabilities(model: str = "One") -> Capabilities:
    profile = SettingProfile(
        colors=tuple(Color(mode=m, bits=8) for m in (ColorMode.GREY, ColorMode.COLOR)),
        formats=(
            Format(mime="image/png", lossless=True),
            Format(mime="image/jpeg", lossless=False),
        ),
        resolutions=DiscreteResolutions(values=tuple(Resolution.square(d) for d in (75, 150, 300))),
    )
    size = Size(width=210, height=297)
    source = SourceCapabilities(
        name="flatbed",
        multi_page=False,
        maximum=size,
        minimum=Size(width=1, height=1),
        profiles=(profile,),
    )
    return Capabilities(make="Acme", model=model, backend="x", sources=(source,))


def request(dpi: int = 75) -> ScanRequest:
    return ScanRequest(
        source="flatbed",
        color=ColorMode.COLOR,
        bits=8,
        resolution=Resolution.square(dpi),
        format="image/png",
    )


def png(image: Image.Image) -> bytes:
    out = io.BytesIO()
    image.save(out, "PNG")
    return out.getvalue()


def add_page(
    storage: Storage,
    image: Image.Image | None = None,
    *,
    data: bytes | None = None,
    mime: str = "image/png",
    dpi: int = 75,
) -> PageRecord:
    image = image or Image.new("RGB", (40, 60), "white")
    job = JobRecord(id="job1", device=DEVICE.id, request=request(dpi))
    page = DeliveredPage(
        number=1, mime=mime, data=data or png(image), width=image.width, height=image.height
    )
    return storage.store_page(page, job=job, device=DEVICE, capabilities=capabilities())
