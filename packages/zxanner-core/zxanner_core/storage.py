"""Plain files under one data directory, and a SQLite index over them.

The files are what counts; `reindex` builds the index from them again. A master is written once:
nothing here changes or deletes one. Deleting is `zxanner_core.maintenance`, on explicit request.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import secrets
import shutil
import sqlite3
import tempfile
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Final, Self

from pydantic import ValidationError
from zxanner_device.backend import DeliveredPage, DeviceDescriptor, DeviceId
from zxanner_device.capabilities import Capabilities, Model

from zxanner_core.recipe import RecipeChoice
from zxanner_core.records import (
    Document,
    DocumentPage,
    Duplex,
    JobRecord,
    JobState,
    PageRecord,
    now,
)

log = logging.getLogger(__name__)

SUFFIXES: Final = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/tiff": ".tif",
    "image/bmp": ".bmp",
    "application/pdf": ".pdf",
}

#: Bytes below which the next pages may not fit.
LEAST_FREE: Final = 200_000_000

SCHEMA: Final = """
CREATE TABLE IF NOT EXISTS devices (id TEXT PRIMARY KEY, body TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS jobs (
  id TEXT PRIMARY KEY, device TEXT NOT NULL, state TEXT NOT NULL, created TEXT NOT NULL,
  body TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS pages (
  id TEXT PRIMARY KEY, job TEXT NOT NULL, device TEXT NOT NULL, received TEXT NOT NULL,
  body TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS documents (
  id TEXT PRIMARY KEY, name TEXT NOT NULL, modified TEXT NOT NULL, body TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY AUTOINCREMENT, job TEXT NOT NULL, at TEXT NOT NULL, kind TEXT NOT NULL,
  body TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS events_by_job ON events (job, id);
"""


class StorageError(Exception):
    """`code` is stable; the message is for people."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class NotFound(StorageError):
    def __init__(self, what: str, id: str) -> None:
        super().__init__(f"{what}_not_found", f"there is no {what} {id!r}")


class Conflict(StorageError):
    def __init__(self, document: str, expected: int, found: int) -> None:
        message = f"{document} is at revision {found}, not {expected}: someone else changed it"
        super().__init__("document_conflict", message)


class Damaged(StorageError):
    def __init__(self, page: str) -> None:
        super().__init__("master_damaged", f"the master of {page} is not what was stored")


class Unusable(StorageError):
    def __init__(self, message: str) -> None:
        super().__init__("storage_unusable", message)


class Storage:
    """Safe to use from several threads, and the index from several processes."""

    def __init__(self, root: Path) -> None:
        self.root = root.expanduser().resolve()
        for name in ("devices", "masters", "documents", "jobs", "presets", "recipes", "derived"):
            (self.root / name).mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._index = sqlite3.connect(
            self.root / "zxanner.sqlite", timeout=30, check_same_thread=False
        )
        self._index.execute("PRAGMA journal_mode = WAL")
        self._index.executescript(SCHEMA)

    def close(self) -> None:
        with self._lock:
            self._index.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def check(self) -> None:
        """Raises `Unusable` when nothing could be kept here, or found again."""
        try:
            for table in ("devices", "jobs", "pages", "documents", "events"):
                self._one(f"SELECT 1 FROM {table} LIMIT 1")
        except sqlite3.Error as error:
            raise Unusable(f"the index cannot be read: {error}") from error
        if not os.access(self.root / "masters", os.W_OK):
            raise Unusable(f"{self.root} cannot be written to")
        if (free := shutil.disk_usage(self.root).free) < LEAST_FREE:
            raise Unusable(f"{self.root} has {free // 1_000_000} MB left")

    # Devices

    def store_device(self, device: DeviceDescriptor, capabilities: Capabilities) -> None:
        """Keeps the latest capabilities, and the earlier ones when they change."""
        folder = self.device_folder(device.id)
        latest = folder / "capabilities.json"
        text = _json(capabilities)
        with self._lock:
            if latest.is_file() and (old := latest.read_text(encoding="utf-8")) != text:
                stamp = datetime.fromtimestamp(latest.stat().st_mtime).strftime("%Y%m%d-%H%M%S")
                digest = hashlib.sha256(old.encode()).hexdigest()[:8]
                _write(folder / "history" / f"{stamp}-{digest}.json", old)
            _write(latest, text)
            _write(folder / "device.json", _json(device))
            self._put("devices", id=device.id, body=device.model_dump_json())

    def devices(self) -> list[DeviceDescriptor]:
        rows = self._all("SELECT body FROM devices ORDER BY id")
        return _readable(DeviceDescriptor, rows)

    def capabilities(self, device: DeviceId) -> Capabilities:
        path = self.device_folder(device) / "capabilities.json"
        if not path.is_file():
            raise NotFound("device", device)
        return Capabilities.model_validate_json(path.read_text(encoding="utf-8"))

    def device_folder(self, device: DeviceId) -> Path:
        """Where everything that belongs to one device is, ICC profiles and measurements included."""
        return self.root / "devices" / _safe("device", device)

    # Pages

    def store_page(
        self,
        page: DeliveredPage,
        *,
        job: JobRecord,
        device: DeviceDescriptor,
        capabilities: Capabilities,
    ) -> PageRecord:
        if job.request is None:
            raise ValueError("a page comes from a job with a request")
        id = new_id()
        file = id + SUFFIXES.get(page.mime, ".bin")
        source = capabilities.source(job.request.source)
        formats = {f.mime: f.lossless for f in source.formats} if source else {}
        record = PageRecord(
            id=id,
            file=file,
            sha256=hashlib.sha256(page.data).hexdigest(),
            bytes=len(page.data),
            mime=page.mime,
            number=page.number,
            width=page.width,
            height=page.height,
            channels=page.channels,
            bits=page.bits,
            lossless=formats.get(page.mime),
            received=now(),
            job=job.id,
            device=device,
            request=job.request,
            capabilities=capabilities,
            quirks=job.quirks,
            warnings=page.warnings,
        )
        # The record goes last, so a page with a record always has its master.
        _write(self.root / "masters" / file, page.data, read_only=True)
        _write(self.root / "masters" / f"{id}.json", _json(record), read_only=True)
        self._index_page(record)
        return record

    def page(self, id: str) -> PageRecord:
        row = self._one("SELECT body FROM pages WHERE id = ?", id)
        if row is None:
            raise NotFound("page", id)
        return PageRecord.model_validate_json(row[0])

    def pages(self, job: str | None = None) -> list[PageRecord]:
        query = "SELECT body FROM pages {} ORDER BY received, id"
        if job is None:
            rows = self._all(query.format(""))
        else:
            rows = self._all(query.format("WHERE job = ?"), job)
        return _readable(PageRecord, rows)

    def master(self, page: PageRecord) -> bytes:
        """The master's bytes, checked against the hash taken when it was stored."""
        path = self.root / "masters" / page.file
        if not path.is_file():
            raise NotFound("page", page.id)
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != page.sha256:
            raise Damaged(page.id)
        return data

    # Jobs and their events

    def store_job(self, job: JobRecord) -> JobRecord:
        job = job.model_copy(update={"modified": now()})
        _write(self.root / "jobs" / f"{_safe('job', job.id)}.json", _json(job))
        self._index_job(job)
        return job

    def job(self, id: str) -> JobRecord:
        row = self._one("SELECT body FROM jobs WHERE id = ?", id)
        if row is None:
            raise NotFound("job", id)
        return JobRecord.model_validate_json(row[0])

    def jobs(self, limit: int = 100) -> list[JobRecord]:
        """The latest first."""
        rows = self._all("SELECT body FROM jobs ORDER BY created DESC, id LIMIT ?", limit)
        return _readable(JobRecord, rows)

    def close_interrupted_jobs(self) -> list[JobRecord]:
        """Jobs left running by a process that is gone. To be called before any new one starts."""
        closed = []
        for job in self.jobs(limit=-1):
            if not job.state.terminal:
                changes = {"state": JobState.INTERRUPTED, "detail": "the service stopped"}
                closed.append(self.store_job(job.model_copy(update=changes)))
                self.add_event(job.id, "state_changed", json.dumps(changes))
        return closed

    def add_event(self, job: str, kind: str, body: str) -> int:
        with self._lock, self._index:
            cursor = self._index.execute(
                "INSERT INTO events (job, at, kind, body) VALUES (?, ?, ?, ?)",
                (job, now().isoformat(), kind, body),
            )
            assert cursor.lastrowid is not None
            return cursor.lastrowid

    def events(self, job: str, after: int = 0) -> list[tuple[int, str, str]]:
        """Id, kind and body of a job's events. Only the index has them; `reindex` drops them."""
        query = "SELECT id, kind, body FROM events WHERE job = ? AND id > ? ORDER BY id"
        return [(row[0], row[1], row[2]) for row in self._all(query, job, after)]

    # Documents

    def create_document(
        self,
        pages: tuple[DocumentPage, ...] = (),
        *,
        name: str = "",
        recipe: RecipeChoice = None,
        preset: str | None = None,
        duplex: Duplex | None = None,
    ) -> Document:
        document = Document(
            id=new_id(), name=name, pages=pages, recipe=recipe, preset=preset, duplex=duplex
        )
        self._check_pages(document)
        self._write_document(document)
        return document

    def document(self, id: str) -> Document:
        row = self._one("SELECT body FROM documents WHERE id = ?", id)
        if row is None:
            raise NotFound("document", id)
        return Document.model_validate_json(row[0])

    def documents(self) -> list[Document]:
        """The last changed first."""
        rows = self._all("SELECT body FROM documents ORDER BY modified DESC, id")
        return _readable(Document, rows)

    def update_document(self, document: Document) -> Document:
        """Stores a changed document. It must be a change of the latest revision."""
        self._check_pages(document)
        with self._lock:
            # Immediately, so that another process cannot read the same revision meanwhile.
            self._index.execute("BEGIN IMMEDIATE")
            with self._index:
                current = self.document(document.id)
                if current.revision != document.revision:
                    raise Conflict(document.id, document.revision, current.revision)
                changes = {"revision": document.revision + 1, "modified": now()}
                changed = document.model_copy(update=changes)
                self._write_document(changed)
            return changed

    def append_pages(self, id: str, pages: tuple[DocumentPage, ...]) -> Document:
        with self._lock:
            document = self.document(id)
            return self.update_document(
                document.model_copy(update={"pages": document.pages + pages})
            )

    def delete_document(self, id: str) -> None:
        """Forgets the document. Its pages' masters stay."""
        with self._lock, self._index:
            self.document(id)
            (self.root / "documents" / f"{id}.json").unlink(missing_ok=True)
            self._index.execute("DELETE FROM documents WHERE id = ?", (id,))

    # The index

    def reindex(self) -> list[str]:
        """Builds the index from the files. Returns what could not be read."""
        problems: list[str] = []

        def read[M: Model](model: type[M], paths: Iterator[Path]) -> Iterator[M]:
            for path in paths:
                try:
                    yield model.model_validate_json(path.read_text(encoding="utf-8"))
                except (OSError, ValidationError) as error:
                    problems.append(f"{path.relative_to(self.root)}: {error}")

        with self._lock, self._index:
            for table in ("devices", "jobs", "pages", "documents", "events"):
                self._index.execute(f"DELETE FROM {table}")
            for device in read(DeviceDescriptor, self.root.glob("devices/*/device.json")):
                self._put("devices", id=device.id, body=device.model_dump_json())
            for page in read(PageRecord, self.root.glob("masters/*.json")):
                if (self.root / "masters" / page.file).is_file():
                    self._index_page(page)
                else:
                    problems.append(f"masters/{page.id}.json: {page.file} is missing")
            for job in read(JobRecord, self.root.glob("jobs/*.json")):
                self._index_job(job)
            for document in read(Document, self.root.glob("documents/*.json")):
                self._index_document(document)
        return problems

    # Inside

    def _check_pages(self, document: Document) -> None:
        waiting = document.duplex.fronts + document.duplex.backs if document.duplex else ()
        for entry in document.pages + waiting:
            self.page(entry.page)

    def _write_document(self, document: Document) -> None:
        _write(self.root / "documents" / f"{document.id}.json", _json(document))
        self._index_document(document)

    def _index_page(self, page: PageRecord) -> None:
        received = page.received.isoformat()
        body = page.model_dump_json()
        self._put(
            "pages", id=page.id, job=page.job, device=page.device.id, received=received, body=body
        )

    def _index_job(self, job: JobRecord) -> None:
        created, body = job.created.isoformat(), job.model_dump_json()
        self._put("jobs", id=job.id, device=job.device, state=job.state, created=created, body=body)

    def _index_document(self, document: Document) -> None:
        modified, body = document.modified.isoformat(), document.model_dump_json()
        self._put("documents", id=document.id, name=document.name, modified=modified, body=body)

    def _put(self, table: str, **values: str) -> None:
        names = ", ".join(values)
        marks = ", ".join("?" * len(values))
        with self._transaction():
            self._index.execute(
                f"INSERT OR REPLACE INTO {table} ({names}) VALUES ({marks})", tuple(values.values())
            )

    @contextmanager
    def _transaction(self) -> Iterator[None]:
        """A transaction, or a part of the one already open."""
        with self._lock:
            if self._index.in_transaction:
                yield
            else:
                with self._index:
                    yield

    def _one(self, query: str, *values: Any) -> tuple[Any, ...] | None:
        with self._lock:
            row: tuple[Any, ...] | None = self._index.execute(query, values).fetchone()
            return row

    def _all(self, query: str, *values: Any) -> list[tuple[Any, ...]]:
        with self._lock:
            return self._index.execute(query, values).fetchall()


def _readable[M: Model](model: type[M], rows: list[tuple[Any, ...]]) -> list[M]:
    found = []
    for (body,) in rows:
        try:
            found.append(model.model_validate_json(body))
        except ValidationError as error:
            log.error("left out of a list, since it cannot be read: %s: %.200s", error, body)
    return found


def new_id() -> str:
    """Sorts by time, and is safe in a file name and a URL."""
    return f"{now():%Y%m%d%H%M%S}-{secrets.token_hex(4)}"


def _safe(what: str, id: str) -> str:
    """An id that comes from outside must not lead out of the data directory."""
    if not id or not all(c.isascii() and (c.isalnum() or c in "-_") for c in id):
        raise NotFound(what, id)
    return id


def _json(model: Model) -> str:
    return model.model_dump_json(indent=1) + "\n"


def _write(path: Path, data: bytes | str, *, read_only: bool = False) -> None:
    """Whole or not at all: a reader never sees half a file, nor does one stay after a crash."""
    path.parent.mkdir(parents=True, exist_ok=True)
    content = data.encode() if isinstance(data, str) else data
    handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=".", suffix=".part")
    try:
        with os.fdopen(handle, "wb") as file:
            file.write(content)
            file.flush()
            os.fsync(file.fileno())
        Path(temporary).chmod(0o444 if read_only else 0o644)
        if read_only and path.exists():
            raise FileExistsError(path)
        Path(temporary).replace(path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise
