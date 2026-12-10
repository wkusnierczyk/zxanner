"""Several scans of the same thing, made one page.

The scans stay as they are. The page points to the first, and its recipe begins with the stage that
averages the others into it.
"""

from __future__ import annotations

from typing import Final

from zxanner_core.recipe import Recipe, RecipeBook
from zxanner_core.records import Document
from zxanner_core.stages.repair import Average
from zxanner_core.storage import Storage, StorageError

#: More takes longer than it is worth: the noise goes down by the square root of the number.
MOST_PASSES: Final = 16


class PassesDiffer(StorageError):
    def __init__(self, document: str, why: str) -> None:
        super().__init__(
            "passes_differ", f"the pages of {document} are not scans of one thing: {why}"
        )


def combine(
    storage: Storage, recipes: RecipeBook, document: str, *, deep: bool = False
) -> Document:
    """Turns a document of repeated scans into one of a single page."""
    current = storage.document(document)
    entries = current.pages
    if len(entries) < 2:
        raise PassesDiffer(document, "it takes two at least")
    pages = [storage.page(entry.page) for entry in entries]
    first = pages[0]
    if any(page.device.id != first.device.id for page in pages):
        raise PassesDiffer(document, "they come from different devices")
    if any(page.request != first.request for page in pages):
        raise PassesDiffer(document, "they were scanned with different settings")
    begun = recipes.get(entries[0].recipe if entries[0].recipe is not None else current.recipe)
    average = Average(pages=tuple(page.id for page in pages[1:]), deep=deep)
    recipe = Recipe(name="averaged", description=begun.description, stages=(average, *begun.stages))
    entry = entries[0].model_copy(update={"recipe": recipe, "blank": False})
    return storage.update_document(current.model_copy(update={"pages": (entry,)}))
