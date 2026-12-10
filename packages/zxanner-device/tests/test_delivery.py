import struct
import zlib

import pytest
from zxanner_device.backend import DeliveredPage, ScanRequest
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
from zxanner_device.delivery import deliver
from zxanner_device.imageinfo import read_info
from zxanner_device.validate import require

FORMATS = tuple(Format(mime=m) for m in ("image/png", "image/jpeg", "application/pdf"))
PROFILE = SettingProfile(
    colors=(
        Color(mode=ColorMode.BW, bits=1),
        Color(mode=ColorMode.GREY, bits=8),
        Color(mode=ColorMode.COLOR, bits=8),
    ),
    formats=FORMATS,
    resolutions=DiscreteResolutions(values=(Resolution.square(300), Resolution.square(600))),
)
CAPS = Capabilities(
    make="Acme",
    model="One",
    backend="x",
    sources=tuple(
        SourceCapabilities(
            name=name,
            multi_page=name == "feeder",
            maximum=Size(width=254, height=254),
            minimum=Size(width=1, height=1),
            profiles=(PROFILE,),
        )
        for name in ("flatbed", "feeder")
    ),
)  # a full page at 300 dpi is 3000 x 3000 pixels


def png(width: int, height: int, kind: int = 0, bits: int = 8, dpi: int | None = None) -> bytes:
    def chunk(name: bytes, body: bytes) -> bytes:
        return (
            struct.pack(">I", len(body)) + name + body + struct.pack(">I", zlib.crc32(name + body))
        )

    out = b"\x89PNG\r\n\x1a\n" + chunk(
        b"IHDR", struct.pack(">IIBBBBB", width, height, bits, kind, 0, 0, 0)
    )
    if dpi:
        out += chunk(b"pHYs", struct.pack(">IIB", round(dpi / 0.0254), round(dpi / 0.0254), 1))
    return out + chunk(b"IDAT", b"")


def jpeg(width: int, height: int, channels: int = 1, dpi: int = 300) -> bytes:
    app0 = (
        b"\xff\xe0"
        + struct.pack(">H", 16)
        + b"JFIF\0\x01\x02"
        + struct.pack(">BHHBB", 1, dpi, dpi, 0, 0)
    )
    sof = (
        b"\xff\xc0"
        + struct.pack(">HBHHB", 8 + 3 * channels, 8, height, width, channels)
        + b"\0" * (3 * channels)
    )
    return b"\xff\xd8" + app0 + sof


def page(
    data: bytes, source: str = "flatbed", color: str = "grey", mime: str = "image/png"
) -> DeliveredPage:
    request = ScanRequest.model_validate(
        {"source": source, "color": color, "resolution": {"x": 300, "y": 300}, "format": mime}
    )
    return deliver(require(request, CAPS), 1, data, mime)


def codes(page: DeliveredPage) -> list[str]:
    return [w.code for w in page.warnings]


def test_a_page_as_requested_has_no_warnings() -> None:
    result = page(png(3000, 3000))
    assert (result.width, result.height, result.channels, result.bits) == (3000, 3000, 1, 8)
    assert codes(result) == []
    assert codes(page(png(3008, 2992))) == []


def test_the_bytes_are_untouched() -> None:
    data = png(3000, 3000)
    assert page(data).data == data


def test_wrong_resolution() -> None:
    result = page(png(6000, 6000))
    assert codes(result) == ["delivered_resolution_mismatch"]
    assert result.warnings[0].delivered == {"x": 600, "y": 600}


def test_wrong_size() -> None:
    assert codes(page(png(3000, 2000))) == ["delivered_size_mismatch"]


def test_a_feeder_page_may_be_shorter_but_not_longer() -> None:
    assert codes(page(png(3000, 2000), source="feeder")) == []
    assert codes(page(png(3000, 4000), source="feeder")) == ["delivered_size_mismatch"]


def test_a_short_feeder_page_at_the_wrong_resolution_is_told_by_its_stated_density() -> None:
    # Half the width at a stated 150 dpi; the height alone cannot tell, since the sheet is short.
    result = page(jpeg(1500, 1500, dpi=150), source="feeder", mime="image/jpeg")
    assert codes(result) == ["delivered_resolution_mismatch"]


def test_wrong_colour_mode() -> None:
    assert codes(page(png(3000, 3000, kind=2))) == ["delivered_color_mode_mismatch"]
    assert codes(page(png(3000, 3000), color="bw")) == ["delivered_color_mode_mismatch"]
    assert codes(page(jpeg(3000, 3000), color="bw", mime="image/jpeg")) == []


def test_wrong_format_and_unreadable_data() -> None:
    result = page(jpeg(3000, 3000))
    assert (result.mime, codes(result)) == ("image/jpeg", ["delivered_format_mismatch"])
    assert codes(page(b"not an image")) == ["delivered_unreadable"]


def test_a_pdf_is_not_measured() -> None:
    assert codes(page(b"%PDF-1.7\n", mime="application/pdf")) == []


def test_headers() -> None:
    info = read_info(jpeg(10, 20, channels=3, dpi=200))
    assert info is not None
    assert (info.width, info.height, info.channels, info.dpi) == (10, 20, 3, (200, 200))
    info = read_info(png(5, 6, dpi=300))
    assert info is not None
    assert info.dpi == pytest.approx((300, 300), abs=0.02)
    bmp = b"BM" + b"\0" * 12 + struct.pack("<IiiHHIIii", 40, 7, -8, 1, 24, 0, 0, 11811, 11811)
    info = read_info(bmp)
    assert info is not None
    assert (info.width, info.height, info.channels, info.bits) == (7, 8, 3, 8)


@pytest.mark.parametrize("order", ["<", ">"])
def test_tiff_header(order: str) -> None:
    entries = [
        (256, 3, 1, struct.pack(f"{order}HH", 11, 0)),
        (257, 4, 1, struct.pack(f"{order}I", 12)),
        (258, 3, 3, struct.pack(f"{order}I", 200)),
        (277, 3, 1, struct.pack(f"{order}HH", 3, 0)),
        (282, 5, 1, struct.pack(f"{order}I", 208)),
        (283, 5, 1, struct.pack(f"{order}I", 208)),
    ]
    data = (b"II*\0" if order == "<" else b"MM\0*") + struct.pack(f"{order}IH", 8, len(entries))
    for tag, kind, count, value in entries:
        data += struct.pack(f"{order}HHI", tag, kind, count) + value
    data = data.ljust(200, b"\0") + struct.pack(f"{order}HHH", 8, 8, 8) + b"\0\0"
    data += struct.pack(f"{order}II", 600, 2)
    info = read_info(data)
    assert info is not None
    assert (info.width, info.height, info.channels, info.bits, info.dpi) == (
        11,
        12,
        3,
        8,
        (300, 300),
    )


def test_a_cut_header_is_unreadable_rather_than_a_crash() -> None:
    for data in (png(10, 10), jpeg(10, 10)):
        assert all(read_info(data[:n]) is None or n > 20 for n in range(len(data)))


def test_a_feeder_at_another_resolution_is_told_from_a_narrow_sheet() -> None:
    """A sheet shorter than the region says nothing by its height; its width and its own word do."""
    request = ScanRequest(
        source="feeder",
        color=ColorMode.GREY,
        resolution=Resolution.square(300),
        format="image/png",
    )
    validated = require(request, CAPS)
    (half,) = deliver(validated, 1, png(1500, 1100, dpi=150)).warnings
    assert (half.code, half.delivered) == ("delivered_resolution_mismatch", {"x": 150, "y": 150})
    (narrow,) = deliver(validated, 1, png(1500, 1100, dpi=300)).warnings
    assert narrow.code == "delivered_size_mismatch"


def test_a_stack_in_one_pdf_is_said_to_be_one() -> None:
    request = ScanRequest(
        source="feeder",
        color=ColorMode.GREY,
        resolution=Resolution.square(300),
        format="application/pdf",
    )
    validated = require(request, CAPS)
    page = b"<< /Type /Page /Parent 1 0 R >>\n"
    pages = b"%PDF-1.4\n<< /Type /Pages /Kids [] >>\n"
    assert deliver(validated, 1, pages + page).warnings == ()
    (several,) = deliver(validated, 1, pages + page * 3).warnings
    assert (several.code, several.delivered) == ("delivered_several_pages", 3)
