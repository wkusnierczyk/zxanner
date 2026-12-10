"""Pages: the master, and what recipes make of it."""

from __future__ import annotations

import asyncio
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Header, Query, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from zxanner_core.color.cgats import read_reference
from zxanner_core.color.profile import ProfileReport, make_profile
from zxanner_core.color.target import Corners, likeness_of, locate
from zxanner_core.recipe import Recipe, RecipeChoice
from zxanner_core.records import Document, PageRecord
from zxanner_core.stages import StageReport
from zxanner_core.workflows import Photo, find_photos, split_photos
from zxanner_core.workflows.photos import page_raster

from zxanner_service.state import Shared

router = APIRouter(tags=["pages"])

IMAGE: dict[int | str, dict[str, Any]] = {
    200: {"content": {"image/png": {}}, "description": "The page as PNG"}
}
Longest = Annotated[
    int | None,
    Query(ge=16, le=8000, description="A reduced proxy: no side longer than this many pixels"),
]


class Render(BaseModel):
    """A recipe that is not saved yet, to try on a page."""

    recipe: RecipeChoice = None
    rotate: Literal[0, 90, 180, 270] = 0
    longest: int | None = Field(default=None, ge=16, le=8000)


class RenderReport(BaseModel):
    reports: list[StageReport]
    #: Where the image is, under the same API.
    image: str


class Split(BaseModel):
    name: str = ""
    photos: list[Photo] | None = None


@router.get("/pages/{id}")
async def get_page(id: str, state: Shared) -> PageRecord:
    return state.app.storage.page(id)


@router.get(
    "/pages/{id}/master",
    response_class=Response,
    responses={200: {"content": {"*/*": {}}, "description": "Exactly what the device delivered"}},
)
async def get_master(id: str, state: Shared) -> Response:
    page = state.app.storage.page(id)
    data = await asyncio.to_thread(state.app.storage.master, page)
    headers = {"ETag": f'"{page.sha256}"', "Cache-Control": "private, max-age=31536000, immutable"}
    return Response(data, media_type=page.mime, headers=headers)


@router.get("/pages/{id}/render", response_class=FileResponse, responses=IMAGE)
async def render_page(
    id: str,
    state: Shared,
    recipe: Annotated[str | None, Query(description="As name or name@version")] = None,
    rotate: Annotated[int, Query(ge=0, le=270, multiple_of=90, description="Clockwise")] = 0,
    longest: Longest = None,
    if_none_match: Annotated[str | None, Header()] = None,
) -> Response:
    """The page through a recipe. The ETag is the hash of the master and the recipe."""
    return await _image(state, id, state.app.recipes.get(recipe), rotate, longest, if_none_match)


@router.post("/pages/{id}/render")
async def try_recipe(id: str, body: Render, state: Shared) -> RenderReport:
    """Runs a recipe, saved or not, and says what each stage did. The image is fetched apart."""
    page = state.app.storage.page(id)
    recipe = state.app.recipes.get(body.recipe)
    async with state.heavy:
        path, reports = await asyncio.to_thread(
            state.app.renderer.png, page, recipe, rotate=body.rotate, longest=body.longest
        )
    return RenderReport(reports=list(reports), image=f"/api/renders/{path.stem}")


@router.get("/renders/{digest}", response_class=FileResponse, responses=IMAGE)
async def get_render(digest: str, state: Shared) -> Response:
    """An image that `POST /pages/{id}/render` made. The cache may have been emptied since."""
    path = state.app.renderer.cached(digest)
    headers = {"ETag": f'"{digest}"', "Cache-Control": "private, max-age=31536000, immutable"}
    return FileResponse(path, media_type="image/png", headers=headers)


@router.get("/pages/{id}/photos")
async def detect_photos(id: str, state: Shared) -> list[Photo]:
    """Where photos lie on a page, for a person to check before it is split."""
    page = state.app.storage.page(id)
    async with state.heavy:
        raster = await asyncio.to_thread(page_raster, state.app.storage, page)
        return await asyncio.to_thread(find_photos, raster)


@router.post("/pages/{id}/split", status_code=201)
async def split_page(id: str, body: Split, state: Shared) -> Document:
    """A document with a page for each photo, found on the page or given."""
    page = state.app.storage.page(id)
    async with state.heavy:
        return await asyncio.to_thread(
            split_photos, state.app.storage, page, name=body.name, photos=body.photos
        )


class Target(BaseModel):
    """`reference` is the text of the CGATS file that came with the IT8.7/2 target."""

    reference: str = Field(max_length=1_000_000)
    corners: Corners | None = Field(
        default=None, description="Where the colour patches lie; looked for when left out"
    )


class Located(BaseModel):
    corners: Corners
    #: How alike the patches and the reference look: 1 is perfectly.
    likeness: float


@router.post("/pages/{id}/target", tags=["colour"])
async def find_target(id: str, body: Target, state: Shared) -> Located:
    """Where a colour target lies on a page, or how well given corners fit, to check before profiling."""
    page = state.app.storage.page(id)

    def find() -> Located:
        reference = read_reference(body.reference)
        raster = page_raster(state.app.storage, page)
        if body.corners:
            fits = likeness_of(raster, body.corners, reference)
            return Located(corners=body.corners, likeness=round(fits, 4))
        corners, likeness = locate(raster, reference)
        return Located(corners=corners, likeness=round(likeness, 4))

    async with state.heavy:
        return await asyncio.to_thread(find)


@router.post("/pages/{id}/profile", status_code=201, tags=["colour"])
async def profile_device(id: str, body: Target, state: Shared) -> ProfileReport:
    """Makes the colour profile of the device and source the page came from, in place of any before."""
    page = state.app.storage.page(id)
    async with state.heavy:
        return await asyncio.to_thread(
            make_profile, state.app.storage, page, body.reference, body.corners
        )


async def _image(
    state: Shared, id: str, recipe: Recipe, rotate: int, longest: int | None, known: str | None
) -> Response:
    page = state.app.storage.page(id)
    digest = state.app.renderer.digest(page, recipe, rotate=rotate, longest=longest)
    tag = f'"{digest}"'
    # A recipe named without its version may mean another one tomorrow, so it is asked for each time.
    headers = {"ETag": tag, "Cache-Control": "private, no-cache"}
    if known and tag in known:
        return Response(status_code=304, headers=headers)
    async with state.heavy:
        path, _ = await asyncio.to_thread(
            state.app.renderer.png, page, recipe, rotate=rotate, longest=longest
        )
    return FileResponse(path, media_type="image/png", headers=headers)
