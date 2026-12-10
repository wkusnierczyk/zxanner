"""Several photos on the glass, found and cut out.

Nothing is cut for good: each photo becomes a page that points to the same master, with a recipe that
extracts it.
"""

from __future__ import annotations

import cv2
import numpy as np
from zxanner_device.capabilities import Model

from zxanner_core.raster import Pixels, Raster, decode
from zxanner_core.recipe import Recipe
from zxanner_core.records import Document, DocumentPage, PageRecord
from zxanner_core.render import page_dpi
from zxanner_core.stages.geometry import Extract, border_color
from zxanner_core.storage import Storage, StorageError


class NoPhotos(StorageError):
    def __init__(self, page: str) -> None:
        super().__init__("no_photos_found", f"nothing on {page} stands out from the background")


class Photo(Model):
    """Where a photo lies: its centre, size and clockwise angle, in mm and degrees."""

    x: float
    y: float
    width: float
    height: float
    angle: float


def find_photos(
    raster: Raster, *, smallest: float = 20, contrast: int = 14, trim: float = 0.4
) -> list[Photo]:
    """Photos no side of which is under `smallest` mm, from the top down and left to right.

    `trim` mm are taken off each side, so that no rim of the background is left.
    """
    small = raster.scaled(1600)
    pixels = small.pixels.reshape(small.height, small.width, -1).astype(np.float32)
    pixels *= 255 / small.maximum
    background = np.array(border_color(small), np.float32) * 255 / small.maximum
    distance = np.abs(pixels - background).max(axis=2)
    mask: Pixels = (cv2.medianBlur(distance, 3) > contrast).astype(np.uint8)
    # Closes cracks under a millimetre, less than lies between two photos, and opens dust away.
    # What is light inside a photo does not matter: only its outline is used.
    reach = max(round(small.px(0.5)), 1)
    kernel = np.ones((2 * reach + 1, 2 * reach + 1), np.uint8)
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel)
    outlines, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    per_mm = small.px(1), small.px(1, "y")
    found: list[Photo] = []
    for outline in outlines:
        (x, y), (width, height), angle = cv2.minAreaRect(cv2.convexHull(outline))
        while angle > 45:
            angle, width, height = angle - 90, height, width
        while angle <= -45:
            angle, width, height = angle + 90, height, width
        # The outline runs through the middle of the outermost pixels.
        across, down = (width + 1) / per_mm[0] - 2 * trim, (height + 1) / per_mm[1] - 2 * trim
        if min(across, down) < smallest:
            continue
        found.append(
            Photo(
                x=round((x + 0.5) / per_mm[0], 2),
                y=round((y + 0.5) / per_mm[1], 2),
                width=round(across, 2),
                height=round(down, 2),
                angle=round(angle, 2),
            )
        )
    return _in_reading_order(found)


def _in_reading_order(photos: list[Photo]) -> list[Photo]:
    """By rows: a photo whose centre lies above another's lower half belongs to the same row."""
    rest = sorted(photos, key=lambda p: p.y)
    ordered: list[Photo] = []
    while rest:
        first = rest[0]
        row = [p for p in rest if p.y - first.y < min(first.height, p.height) / 2]
        ordered += sorted(row, key=lambda p: p.x)
        rest = [p for p in rest if p not in row]
    return ordered


def photo_recipe(photo: Photo) -> Recipe:
    stage = Extract.model_validate(photo.model_dump())
    return Recipe(name="photo-cut", description="One photo of several", stages=(stage,))


def page_raster(storage: Storage, page: PageRecord) -> Raster:
    return decode(storage.master(page), page.mime, page_dpi(page))


def split_photos(
    storage: Storage, page: PageRecord, *, name: str = "", photos: list[Photo] | None = None
) -> Document:
    """A document with a page for each photo, found here or given by a person."""
    if photos is None:
        photos = find_photos(page_raster(storage, page))
    if not photos:
        raise NoPhotos(page.id)
    entries = tuple(DocumentPage(page=page.id, recipe=photo_recipe(photo)) for photo in photos)
    return storage.create_document(entries, name=name)
