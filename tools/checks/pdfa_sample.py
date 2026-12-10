"""Writes PDF/A files of every kind of page, for CI to check with veraPDF.

python tools/checks/pdfa_sample.py <directory>
"""

from __future__ import annotations

import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont
from zxanner_core import ocr, xmp
from zxanner_core.pdf import PdfPage, jpeg_bytes, write_pdf
from zxanner_core.raster import Raster


def main(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    image = Image.new("RGB", (1240, 1754), "white")
    draw = ImageDraw.Draw(image)
    draw.text(
        (100, 100), "Zażółć gęślą jaźń. A page to archive.", "black", ImageFont.load_default(40)
    )
    color = Raster(np.asarray(image).copy(), (150, 150))
    grey = Raster(color.grey(), color.dpi)
    bilevel = Raster(np.where(grey.pixels > 128, 255, 0).astype(np.uint8), color.dpi, bilevel=True)
    deep = Raster(color.pixels.astype(np.uint16) * 257, color.dpi)
    text = ocr.text_layer(color, ("pol", "eng"), Path(tempfile.mkdtemp()))
    created = datetime(2026, 1, 1, tzinfo=UTC)
    samples = {
        "jpeg": PdfPage(color, jpeg=jpeg_bytes(color, 85)),
        "lossless": PdfPage(color),
        "grey": PdfPage(grey, quality=85),
        "bilevel": PdfPage(bilevel),
        "sixteen": PdfPage(deep),
        "wide": PdfPage(Raster(color.pixels, color.dpi, space="display-p3")),
        "text": PdfPage(color, quality=85, text=text),
    }
    own = dict.fromkeys(xmp.PROPERTIES, "a value with <marks> & signs")
    for name, page in samples.items():
        packet = xmp.packet(title="Próbka", created=created, tool="zxanner", own=own, archival=True)
        data = write_pdf([page, page], xmp=packet, title="Próbka", created=created, archival=True)
        (folder / f"{name}.pdf").write_bytes(data)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
