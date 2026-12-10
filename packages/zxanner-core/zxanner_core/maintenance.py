"""What removes things. Nothing calls this by itself: only a person's explicit command does."""

from __future__ import annotations

from zxanner_core.recipe import Recipe
from zxanner_core.records import Document
from zxanner_core.stages.repair import Average
from zxanner_core.storage import NotFound, Storage, StorageError


class InUse(StorageError):
    def __init__(self, page: str, documents: list[str]) -> None:
        super().__init__("page_in_use", f"{page} is in {', '.join(documents)}")


def _held(document: Document) -> set[str]:
    """The pages a document cannot do without: its own, and those that a recipe averages into them."""
    waiting = document.duplex.fronts + document.duplex.backs if document.duplex else ()
    entries = document.pages + waiting
    held = {entry.page for entry in entries}
    for recipe in (document.recipe, *(entry.recipe for entry in entries)):
        if isinstance(recipe, Recipe):
            held |= {p for s in recipe.stages if isinstance(s, Average) for p in s.pages}
    return held


def delete_master(storage: Storage, page: str) -> None:
    """Deletes a page for good. One that a document still holds is refused."""
    record = storage.page(page)
    holders = [d.id for d in storage.documents() if page in _held(d)]
    if holders:
        raise InUse(page, holders)
    masters = storage.root / "masters"
    # The record first: a master without one is litter, a record without its master is a lie.
    (masters / f"{record.id}.json").unlink(missing_ok=True)
    (masters / record.file).unlink(missing_ok=True)
    with storage._lock, storage._index:
        storage._index.execute("DELETE FROM pages WHERE id = ?", (record.id,))


def unused_pages(storage: Storage) -> list[str]:
    """Pages that no document holds."""
    used = {page for d in storage.documents() for page in _held(d)}
    return [page.id for page in storage.pages() if page.id not in used]


def clear_derived(storage: Storage) -> int:
    """Empties the cache of rendered pages, which are made again when needed. Returns the bytes."""
    freed = 0
    for path in (storage.root / "derived").rglob("*"):
        if path.is_file():
            freed += path.stat().st_size
            path.unlink()
    return freed


def verify(storage: Storage) -> list[str]:
    """The pages whose master is missing or is no longer what was stored."""
    damaged = []
    for page in storage.pages():
        try:
            storage.master(page)
        except (NotFound, StorageError) as error:
            damaged.append(str(error))
    return damaged
