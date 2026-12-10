"""Both sides of a stack through a feeder that reads one.

The fronts are scanned, the stack is turned over, the backs are scanned, and the two are put together.
When the counts differ nothing is padded or dropped: the person at the scanner knows what happened.
"""

from __future__ import annotations

from typing import Literal

from zxanner_core.records import Document, Duplex
from zxanner_core.storage import Storage, StorageError


class DuplexCountMismatch(StorageError):
    def __init__(self, fronts: int, backs: int) -> None:
        message = f"{fronts} fronts but {backs} backs: a sheet was missed or taken double"
        super().__init__("duplex_count_mismatch", message)
        self.fronts = fronts
        self.backs = backs


class NotDuplex(StorageError):
    def __init__(self, document: str) -> None:
        super().__init__("document_not_duplex", f"{document} is not waiting for its other side")


def interleave[T](fronts: tuple[T, ...], backs: tuple[T, ...], *, reversed: bool) -> tuple[T, ...]:
    if len(fronts) != len(backs):
        raise DuplexCountMismatch(len(fronts), len(backs))
    ordered = backs[::-1] if reversed else backs
    return tuple(side for sheet in zip(fronts, ordered, strict=True) for side in sheet)


def turn_over(storage: Storage, document: str) -> Document:
    """The stack has been turned: what comes now are backs. Any scanned before are forgotten, so that
    this is also how to scan them again."""
    current, duplex = _duplex(storage, document)
    changed = duplex.model_copy(update={"side": "backs", "backs": ()})
    return storage.update_document(current.model_copy(update={"duplex": changed}))


def finish_duplex(
    storage: Storage, document: str, order: Literal["interleave", "as_scanned"] = "interleave"
) -> Document:
    """Puts the sides together. `as_scanned` accepts unequal counts: all fronts, then all backs."""
    current, duplex = _duplex(storage, document)
    if order == "interleave":
        pages = interleave(duplex.fronts, duplex.backs, reversed=duplex.reversed)
    else:
        pages = duplex.fronts + duplex.backs
    return storage.update_document(current.model_copy(update={"pages": pages, "duplex": None}))


def _duplex(storage: Storage, id: str) -> tuple[Document, Duplex]:
    document = storage.document(id)
    if document.duplex is None:
        raise NotDuplex(id)
    return document, document.duplex
