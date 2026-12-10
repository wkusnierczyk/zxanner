"""Documents: pages in order, how they are processed, and the files they become."""

from __future__ import annotations

import asyncio
import secrets
import shutil
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from zxanner_core.export import Note, OutputSettings, write_export
from zxanner_core.recipe import RecipeChoice
from zxanner_core.records import Document, DocumentPage, Duplex
from zxanner_core.storage import NotFound, StorageError
from zxanner_core.workflows import combine, finish_duplex
from zxanner_core.workflows.duplex import turn_over

from zxanner_service.state import Shared

router = APIRouter(tags=["documents"])

#: Finished exports kept for download. Older ones go when a new one is made.
KEPT_EXPORTS = 20
#: In a document, as one request may give them. Scans add to it without this limit.
MOST_PAGES = 5000


class NewDocument(BaseModel):
    name: str = Field(default="", max_length=200)
    pages: list[DocumentPage] = Field(default=[], max_length=MOST_PAGES)
    recipe: RecipeChoice = None
    preset: str | None = None
    duplex: bool = Field(
        default=False, description="Takes the fronts of a stack first, and then its backs"
    )


class DocumentChange(BaseModel):
    """What is left out stays. `pages` is the whole new list: in its order, without those taken out.

    `revision` is the one the change was made on; if someone else has changed the document since, the
    answer is `document_conflict`.
    """

    revision: int
    name: str | None = Field(default=None, max_length=200)
    pages: list[DocumentPage] | None = Field(default=None, max_length=MOST_PAGES)
    recipe: RecipeChoice = None


class FinishDuplex(BaseModel):
    order: Literal["interleave", "as_scanned"] = Field(
        default="interleave",
        description="as_scanned accepts unequal counts: all fronts, then backs",
    )


class Combine(BaseModel):
    deep: bool = Field(
        default=False, description="Keep the finer levels that averaging makes, in 16 bits"
    )


class ExportRequest(BaseModel):
    settings: OutputSettings = Field(default_factory=OutputSettings)
    destination: str | None = Field(
        default=None,
        description="Also write the files to this destination; empty for the first configured",
    )


class ExportedFile(BaseModel):
    name: str
    mime: str
    bytes: int
    #: Where it can be downloaded, under the same API.
    url: str


class Exported(BaseModel):
    id: str
    files: list[ExportedFile]
    notes: list[Note]
    #: The paths written at the destination, if one was asked for.
    written: list[str]


@router.get("/documents")
async def list_documents(state: Shared) -> list[Document]:
    """The last changed first."""
    return state.app.storage.documents()


@router.post("/documents", status_code=201)
async def create_document(body: NewDocument, state: Shared) -> Document:
    state.app.recipes.get(body.recipe)
    return state.app.storage.create_document(
        tuple(body.pages),
        name=body.name,
        recipe=body.recipe,
        preset=body.preset,
        duplex=Duplex() if body.duplex else None,
    )


@router.get("/documents/{id}")
async def get_document(id: str, state: Shared) -> Document:
    return state.app.storage.document(id)


@router.patch("/documents/{id}")
async def change_document(id: str, body: DocumentChange, state: Shared) -> Document:
    """Reorders, turns, removes or renames. The masters are never touched."""
    document = state.app.storage.document(id)
    given = body.model_fields_set
    changes: dict[str, object] = {"revision": body.revision}
    if body.name is not None:
        changes["name"] = body.name
    if body.pages is not None:
        for page in body.pages:
            state.app.recipes.get(page.recipe)
        changes["pages"] = tuple(body.pages)
    if "recipe" in given:
        state.app.recipes.get(body.recipe)
        changes["recipe"] = body.recipe
    return state.app.storage.update_document(document.model_copy(update=changes))


@router.delete("/documents/{id}", status_code=204)
async def delete_document(id: str, state: Shared) -> None:
    """Forgets the document. Its pages' masters stay until `zx maintenance delete-unused`."""
    state.app.storage.delete_document(id)


@router.post("/documents/{id}/turn-over", tags=["duplex"])
async def stack_turned(id: str, state: Shared) -> Document:
    """The stack has been turned over: the next scan into this document is its backs. Backs scanned
    before are forgotten."""
    return turn_over(state.app.storage, id)


@router.post("/documents/{id}/finish-duplex", tags=["duplex"])
async def put_sides_together(id: str, body: FinishDuplex, state: Shared) -> Document:
    """Puts fronts and backs together, or answers `duplex_count_mismatch` with both counts."""
    return finish_duplex(state.app.storage, id, body.order)


@router.post("/documents/{id}/combine", tags=["multi-pass"])
async def combine_passes(id: str, body: Combine, state: Shared) -> Document:
    """Makes one page of a document whose pages are scans of the same thing. The scans stay as they are;
    the page's recipe begins with averaging them."""
    return combine(state.app.storage, state.app.recipes, id, deep=body.deep)


@router.post("/documents/{id}/export")
async def export_document(id: str, body: ExportRequest, state: Shared) -> Exported:
    """Makes the files, to download and, if a destination is given, to leave there."""
    app = state.app
    document = app.storage.document(id)
    target = app.destination(body.destination) if body.destination is not None else None
    async with state.heavy:
        result = await asyncio.to_thread(app.exporter.export, document, body.settings)
        export_id = secrets.token_hex(8)
        folder = _exports(state) / export_id
        kept = await asyncio.to_thread(write_export, result, folder)
        written = []
        if target:
            try:
                written = await asyncio.to_thread(write_export, result, target)
            except OSError as error:
                raise StorageError(
                    "destination_unwritable", f"{target}: {error.strerror}"
                ) from error
    _forget_old(_exports(state))
    return Exported(
        id=export_id,
        files=[
            ExportedFile(
                name=path.name,
                mime=file.mime,
                bytes=len(file.data),
                url=f"/api/exports/{export_id}/{number}",
            )
            for number, (file, path) in enumerate(zip(result.files, kept, strict=True))
        ],
        notes=list(result.notes),
        written=[str(path) for path in written],
    )


@router.get("/exports/{id}/{number}", response_class=FileResponse)
async def download(
    id: str,
    number: int,
    state: Shared,
    inline: Annotated[bool, Query(description="Show it rather than save it")] = False,
) -> FileResponse:
    folder = _exports(state) / id
    if not id.isalnum() or not folder.is_dir():
        raise NotFound("export", id)
    files = sorted(folder.iterdir())
    if not 0 <= number < len(files):
        raise NotFound("export", f"{id}/{number}")
    disposition = "inline" if inline else "attachment"
    return FileResponse(
        files[number], filename=files[number].name, content_disposition_type=disposition
    )


@router.get("/destinations")
async def list_destinations(state: Shared) -> list[str]:
    """The configured destinations, the default first."""
    return list(state.app.config.destinations)


def _exports(state: Shared) -> Path:
    return state.app.storage.root / "derived" / "exports"


def _forget_old(folder: Path) -> None:
    made = sorted(folder.iterdir(), key=lambda path: path.stat().st_mtime, reverse=True)
    for old in made[KEPT_EXPORTS:]:
        shutil.rmtree(old, ignore_errors=True)
