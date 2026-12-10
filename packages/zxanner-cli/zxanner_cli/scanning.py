"""The commands that scan."""

from __future__ import annotations

from contextlib import aclosing
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import typer
from zxanner_core.export import Note
from zxanner_core.preset import Preset, PresetOutput, Unresolvable
from zxanner_core.records import Document, JobRecord, JobState
from zxanner_core.runner import Event
from zxanner_core.storage import SUFFIXES
from zxanner_core.workflows import DuplexCountMismatch, split_jobs
from zxanner_device.backend import DeviceDescriptor, ScanRequest
from zxanner_device.errors import ErrorCode, ScannerError
from zxanner_device.suggest import suggest
from zxanner_device.validate import require

from zxanner_cli.local import Session
from zxanner_cli.output import Refused, describe_request, emit_json


@dataclass(frozen=True)
class Wish:
    """What was asked for on the command line. `None` leaves it to the preset or the device."""

    source: str | None = None
    color: Any = None
    resolution: Any = None
    format: str | None = None
    regions: tuple[Any, ...] = ()
    settings: dict[str, Any] | None = None
    preset: str | None = None
    recipe: str | None = None
    name: str = ""


class Scanning:
    """One document's worth of scanning, with the person at the scanner in the loop."""

    def __init__(
        self, session: Session, *, json: bool, interactive: bool, out: Path | None
    ) -> None:
        self.session = session
        self.json = json
        self.interactive = interactive and not json
        self.out = out
        self.jobs: list[JobRecord] = []
        self.files: list[str] = []
        self._stem = datetime.now().strftime("scan-%Y%m%d-%H%M%S")
        self._count = 0

    async def plan(
        self, device: DeviceDescriptor, wish: Wish, workflow: str | None = None
    ) -> tuple[list[ScanRequest], str, Preset | None]:
        """The requests and the way of working, from the preset if there is one.

        There are several only for several regions on a device that takes one at a time.
        """
        capabilities = await self.session.capabilities(device.id)
        preset = None
        if wish.preset:
            preset = await self.session.preset(wish.preset)
            resolved = await self.session.resolve(wish.preset, device)
            if isinstance(resolved, Unresolvable):
                raise Refused(resolved)
            request, found = resolved.request, resolved.workflow
        else:
            request = suggest(
                capabilities,
                source=wish.source,
                color=wish.color,
                resolution=wish.resolution,
                format=wish.format,
            )
            source = capabilities.source(request.source)
            found = "scan"
            if source and source.multi_page:
                found = "duplex" if source.duplex else "batch"
        settings = wish.settings or {}
        changes: dict[str, Any] = {
            "regions": wish.regions or request.regions,
            "adjustments": request.adjustments
            | {k: v for k, v in settings.items() if "." not in k},
            "extras": request.extras | {k: v for k, v in settings.items() if "." in k},
        }
        if wish.preset:
            given = {"source": wish.source, "resolution": wish.resolution, "format": wish.format}
            changes |= {k: v for k, v in given.items() if v is not None}
            if wish.color is not None:
                changes |= {"color": wish.color, "bits": None}
        requests = split_jobs(request.model_copy(update=changes), capabilities)
        checked = [require(each, capabilities).request for each in requests]
        return checked, workflow or found, preset

    async def document(self, wish: Wish, preset: Preset | None, *, duplex: bool) -> Document:
        recipe = wish.recipe or (preset.recipe if preset else None)
        return await self.session.create_document(
            name=wish.name, recipe=recipe, preset=wish.preset, duplex=duplex
        )

    async def run(
        self, device: DeviceDescriptor, wish: Wish, workflow: str | None = None, passes: int = 1
    ) -> Document:
        requests, way, preset = await self.plan(device, wish, workflow)
        self.say(describe_request(requests[0]))
        document = await self.document(wish, preset, duplex=way == "manual_duplex")
        for request in [each for each in requests for _ in range(passes)]:
            await self.batch(device, request, way, document.id, wish.preset)
        if way == "manual_duplex":
            return await self.backs(device, requests[0], document.id, wish.preset)
        return await self.session.document(document.id)

    async def batch(
        self,
        device: DeviceDescriptor,
        request: ScanRequest,
        workflow: str,
        document: str,
        preset: str | None,
    ) -> None:
        """Scans into a document. When the paper gives trouble, the person can put it right and go on."""
        while True:
            job = await self._job(device, request, workflow, document, preset)
            self.jobs.append(job)
            if job.state is JobState.COMPLETED:
                return
            kept = f" ({len(job.pages)} page(s) kept in {document})" if job.pages else ""
            if not (job.state.resumable and self.interactive):
                raise _failure(job, kept)
            self.say(f"{job.state.value}: {job.detail}{kept}")
            if not typer.confirm("Put it right, then go on?", default=True, err=True):
                raise _failure(job, kept)

    async def backs(
        self, device: DeviceDescriptor, request: ScanRequest, document: str, preset: str | None
    ) -> Document:
        if not self.interactive:
            self.say(f"turn the stack over, then: zx duplex --continue {document}")
            return await self.session.document(document)
        while True:
            typer.confirm(
                "Turn the stack over as it is and put it back in. Ready?",
                default=True,
                abort=True,
                err=True,
            )
            await self.session.turn_over(document)
            await self.batch(device, request, "manual_duplex", document, preset)
            try:
                return await self.session.finish_duplex(document, "interleave")
            except DuplexCountMismatch as mismatch:
                self.say(f"{mismatch.code}: {mismatch}")
                if not typer.confirm("Scan the backs again?", default=True, err=True):
                    raise

    async def _job(
        self,
        device: DeviceDescriptor,
        request: ScanRequest,
        workflow: str,
        document: str,
        preset: str | None,
    ) -> JobRecord:
        events = self.session.scan(
            device, request, workflow=workflow, document=document, preset=preset
        )
        async with aclosing(events):
            async for event in events:
                if isinstance(event, JobRecord):
                    if event.quirks:
                        self.say(f"quirks applied: {', '.join(event.quirks)}")
                    return event
                await self._show(event)
        raise AssertionError("a job ends with its record")

    async def _show(self, event: Event) -> None:
        if event.kind == "page_received":
            page = await self.session.page(event.data["page"])
            line = page.id
            if self.out:
                path = _write(
                    self.out, self._stem, self._number(), page.mime, await self.session.master(page)
                )
                self.files.append(str(path))
                line = str(path)
            if not self.json:
                typer.echo(line)
            if event.data.get("blank"):
                self.warn("  looks blank")
        elif event.kind == "delivery_warning":
            warning = event.data["warning"]
            self.warn(f"  {warning['code']}: {warning['detail']}")

    def failed(self, error: ScannerError) -> None:
        """What there is, in JSON, when the device failed: the pages before that are kept."""
        problem = {"code": error.code.value, "detail": error.detail}
        document = self.jobs[-1].document
        emit_json({"document": document, "jobs": self.jobs, "files": self.files, "error": problem})

    def _number(self) -> int:
        self._count += 1
        return self._count

    def say(self, text: str) -> None:
        if not self.json:
            typer.echo(text, err=True)

    def warn(self, text: str) -> None:
        if not self.json:
            typer.secho(text, fg="yellow", err=True)

    async def finish(
        self, document: Document, export: PresetOutput | None, folder: Path | None
    ) -> None:
        exported: list[str] = []
        notes: list[Note] = []
        if export is not None:
            exported, notes = await self.session.export(
                document.id, export, export.destination, folder
            )
        if self.json:
            emit_json({"document": document, "jobs": self.jobs, "files": self.files, "exported": exported, "notes": notes})  # fmt: skip
            return
        self.say(f"document {document.id}, {len(document.pages)} page(s)")
        for path in exported:
            typer.echo(path)
        for note in notes:
            where = f"page {note.page}: " if note.page else ""
            self.warn(f"  {where}{note.code}: {note.detail}")


def _failure(job: JobRecord, kept: str) -> ScannerError:
    if job.state is JobState.REJECTED:
        return ScannerError(ErrorCode.DEVICE_ERROR, job.detail)
    try:
        code = ErrorCode(job.state.value)
    except ValueError:
        code = ErrorCode.CANCELLED
    return ScannerError(code, f"{job.detail}{kept}")


def _write(folder: Path, stem: str, number: int, mime: str, data: bytes) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{stem}-{number:03}{SUFFIXES.get(mime, '.bin')}"
    attempt = 1
    while True:
        try:
            with path.open("xb") as file:  # never over an existing file
                file.write(data)
            return path
        except FileExistsError:
            attempt += 1
            path = folder / f"{stem}-{number:03}-{attempt}{SUFFIXES.get(mime, '.bin')}"


__all__ = ["Scanning", "Wish"]
