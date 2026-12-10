"""Runs a scan job from request to stored pages, whoever asked for it.

Whatever happens ends in a state of the job, never in an exception: that state, the pages that came
before it and the events on the way are all stored.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Callable
from contextlib import aclosing
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel
from zxanner_device.backend import DeliveredPage, DeviceDescriptor, JobHandle, ScanRequest
from zxanner_device.capabilities import Capabilities
from zxanner_device.errors import ErrorCode, ScannerError
from zxanner_device.manager import DeviceManager
from zxanner_device.validate import Problem, Rejected, validate

from zxanner_core.raster import Undecodable, decode
from zxanner_core.records import DocumentPage, JobRecord, JobState, PageRecord
from zxanner_core.render import page_dpi
from zxanner_core.stages.document import BlankPage, ink
from zxanner_core.storage import Conflict, Storage, new_id

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Event:
    """`id` grows with every event, so a listener that was away can ask for what it missed."""

    id: int
    job: str
    kind: str
    data: dict[str, Any]


type Listener = Callable[[Event], None]


@dataclass
class _Running:
    handle: JobHandle | None = None
    #: The state to end in once the device has let go.
    stop: JobState | None = None


class Runner:
    def __init__(
        self, manager: DeviceManager, storage: Storage, listener: Listener | None = None
    ) -> None:
        self.manager = manager
        self.storage = storage
        self._listener = listener
        self._running: dict[str, _Running] = {}

    def listen(self, listener: Listener) -> None:
        self._listener = listener

    def prepare(
        self,
        device: DeviceDescriptor,
        request: ScanRequest,
        *,
        workflow: str = "scan",
        document: str | None = None,
        preset: str | None = None,
    ) -> JobRecord:
        """A job on record that has not begun. `document` is where its pages go."""
        job = JobRecord(
            id=new_id(),
            device=device.id,
            request=request,
            workflow=workflow,
            document=document,
            preset=preset,
        )
        return self._change(job)

    async def run(self, job: JobRecord) -> JobRecord:
        running = self._running[job.id] = _Running()
        try:
            return await self._run(job, running)
        except ScannerError as error:
            job = self.storage.job(job.id)
            state = running.stop or JobState.after(error.code)
            return self._change(
                job, state=state, detail=error.detail, backend_detail=error.backend_detail
            )
        except asyncio.CancelledError:
            # The task itself is being stopped: the command was interrupted or the service shuts down.
            job = self.storage.job(job.id)
            stopped = running.stop or JobState.CANCELLED_BY_CLIENT
            self._change(job, state=stopped, detail="stopped from outside")
            raise
        except Exception as error:
            job = self.storage.job(job.id)
            self._change(
                job, state=JobState.DEVICE_ERROR, detail=f"{type(error).__name__}: {error}"
            )
            raise
        finally:
            self._running.pop(job.id, None)

    async def cancel(self, job: str, state: JobState = JobState.CANCELLED) -> bool:
        """Stops a running job on the device too. False when it is not running."""
        running = self._running.get(job)
        if running is None:
            return False
        running.stop = running.stop or state
        if running.handle:
            await self.manager.cancel(running.handle)
        return True

    def end(self, job: JobRecord, state: JobState, detail: str) -> JobRecord:
        """Ends a job that has not begun."""
        return self._change(job, state=state, detail=detail)

    async def resume(self, job: JobRecord) -> JobRecord:
        """A new job that goes on where a batch stopped, with the sheets still in the feeder."""
        if not job.state.resumable or job.request is None:
            raise ScannerError(
                ErrorCode.DEVICE_ERROR, f"a job that ended {job.state.value} cannot go on"
            )
        device = self.manager.devices.get(job.device)
        if device is None:
            raise ScannerError(ErrorCode.DEVICE_UNKNOWN, f"no device {job.device!r} is known")
        return self.prepare(
            device, job.request, workflow=job.workflow, document=job.document, preset=job.preset
        )

    async def _run(self, job: JobRecord, running: _Running) -> JobRecord:
        assert job.request is not None
        capabilities = await self.manager.capabilities(job.device)
        device = self.manager.devices[job.device]
        self.storage.store_device(device, capabilities)
        checked = validate(job.request, capabilities)
        if isinstance(checked, Rejected):
            self._emit(job, "rejected", {"problems": checked.problems})
            return self._change(job, state=JobState.REJECTED, detail=_first(checked.problems))
        job = self._change(job, state=JobState.VALIDATED, request=checked.request)
        self._stop_if_asked(running)
        handle = await self.manager.start(job.device, checked)
        running.handle = handle
        job = self._change(job, state=JobState.SUBMITTED, quirks=handle.quirks)
        async with aclosing(self.manager.pages(handle)) as pages:
            if running.stop:  # asked while the device was taking the job
                await self.manager.cancel(handle)
            async for page in pages:
                job = await self._keep(job, page, device, capabilities)
        self._stop_if_asked(running)
        return self._change(job, state=JobState.COMPLETED)

    def _stop_if_asked(self, running: _Running) -> None:
        if running.stop:
            raise ScannerError(ErrorCode.CANCELLED, "the job was cancelled")

    async def _keep(
        self,
        job: JobRecord,
        page: DeliveredPage,
        device: DeviceDescriptor,
        capabilities: Capabilities,
    ) -> JobRecord:
        # Shielded: a page that has arrived is kept even when the job is being stopped.
        storing = asyncio.ensure_future(
            asyncio.to_thread(self._store, job, page, device, capabilities)
        )
        try:
            record, blank = await asyncio.shield(storing)
        except asyncio.CancelledError:
            record, blank = await storing
            self._arrived(job, record, blank)
            raise
        return self._arrived(job, record, blank)

    def _arrived(self, job: JobRecord, record: PageRecord, blank: bool) -> JobRecord:
        job = self._change(job, state=JobState.RECEIVING, pages=(*job.pages, record.id))
        self._emit(
            job,
            "page_received",
            {
                "page": record.id,
                "number": record.number,
                "width": record.width,
                "height": record.height,
                "blank": blank,
                "document": job.document,
            },
        )
        for warning in record.warnings:
            self._emit(job, "delivery_warning", {"page": record.id, "warning": warning})
        return job

    def _store(
        self,
        job: JobRecord,
        page: DeliveredPage,
        device: DeviceDescriptor,
        capabilities: Capabilities,
    ) -> tuple[PageRecord, bool]:
        record = self.storage.store_page(page, job=job, device=device, capabilities=capabilities)
        blank = job.document is not None and _is_blank(page, record)
        if job.document:
            add_to_document(self.storage, job.document, DocumentPage(page=record.id, blank=blank))
        return record, blank

    def _change(self, job: JobRecord, **changes: Any) -> JobRecord:
        before = job.state
        job = self.storage.store_job(job.model_copy(update=changes))
        if job.state is not before or job.state is JobState.REQUESTED:
            self._emit(job, "state_changed", {"state": job.state, "detail": job.detail})
            if job.state.terminal:
                _log_end(job)
        return job

    def _emit(self, job: JobRecord, kind: str, data: dict[str, Any]) -> None:
        body = json.dumps(data, default=_plain)
        id = self.storage.add_event(job.id, kind, body)
        if self._listener:
            self._listener(Event(id, job.id, kind, json.loads(body)))


def add_to_document(storage: Storage, id: str, entry: DocumentPage) -> None:
    """Appends a page where the document expects it, however often someone edits it meanwhile."""
    while True:
        document = storage.document(id)
        if document.duplex is None:
            changes: dict[str, Any] = {"pages": (*document.pages, entry)}
        else:
            duplex = document.duplex
            side: dict[str, Any] = {duplex.side: (*getattr(duplex, duplex.side), entry)}
            changes = {"duplex": duplex.model_copy(update=side)}
        try:
            storage.update_document(document.model_copy(update=changes))
            return
        except Conflict:
            continue


def _is_blank(page: DeliveredPage, record: PageRecord) -> bool:
    try:
        raster = decode(page.data, page.mime, page_dpi(record))
    except Undecodable:
        return False
    return ink(raster) < BlankPage().threshold


def _log_end(job: JobRecord) -> None:
    good = job.state is JobState.COMPLETED or job.state.value.startswith("cancelled")
    log.log(
        logging.INFO if good else logging.WARNING,
        "job %s on %s: %s after %.1f s, %d page(s)%s%s",
        job.id,
        job.device,
        job.state.value,
        (job.modified - job.created).total_seconds(),
        len(job.pages),
        f": {job.detail}" if job.detail else "",
        f" {job.backend_detail}" if job.backend_detail else "",
    )


def _first(problems: tuple[Problem, ...]) -> str:
    return "; ".join(problem.detail for problem in problems)


def _plain(value: Any) -> Any:
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    raise TypeError(type(value).__name__)
