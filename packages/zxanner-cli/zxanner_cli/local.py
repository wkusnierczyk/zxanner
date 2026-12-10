"""What the commands ask of zxanner, answered in this process.

`Session` is the whole of it; a command knows nothing else. The same questions can be put to a service.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator
from pathlib import Path
from typing import Literal, Protocol, Self

from zxanner_core.app import Application
from zxanner_core.color.profile import ProfileReport, delete_profile, make_profile, profiles
from zxanner_core.export import Note, OutputSettings
from zxanner_core.preset import Preset, Resolved, Unresolvable
from zxanner_core.raster import encode_png
from zxanner_core.recipe import Recipe, RecipeChoice
from zxanner_core.records import Document, Duplex, JobRecord, PageRecord
from zxanner_core.runner import Event
from zxanner_core.stages import StageReport
from zxanner_core.workflows import combine, finish_duplex, split_photos
from zxanner_core.workflows.duplex import turn_over
from zxanner_device.backend import DeviceDescriptor, DeviceStatus, ScanRequest
from zxanner_device.capabilities import Capabilities

Order = Literal["interleave", "as_scanned"]


class Session(Protocol):
    async def __aenter__(self) -> Self: ...
    async def __aexit__(self, *_: object) -> None: ...

    async def devices(self, hosts: list[str], timeout: float) -> list[DeviceDescriptor]: ...
    async def problems(self) -> dict[str, str]: ...
    async def device(self, text: str, timeout: float) -> DeviceDescriptor: ...
    async def capabilities(self, device: str) -> Capabilities: ...
    async def status(self, device: str) -> DeviceStatus: ...

    async def presets(self) -> list[Preset]: ...
    async def preset(self, name: str) -> Preset: ...
    async def resolve(self, preset: str, device: DeviceDescriptor) -> Resolved | Unresolvable: ...
    async def recipes(self) -> list[Recipe]: ...
    async def recipe(self, reference: str) -> Recipe: ...

    def scan(
        self,
        device: DeviceDescriptor,
        request: ScanRequest,
        *,
        workflow: str,
        document: str,
        preset: str | None,
    ) -> AsyncGenerator[Event | JobRecord]:
        """The job's events, and at the end the job. Leaving early cancels it on the device."""
        ...

    async def page(self, id: str) -> PageRecord: ...
    async def master(self, page: PageRecord) -> bytes: ...
    async def render(
        self, page: PageRecord, recipe: RecipeChoice, rotate: int
    ) -> tuple[bytes, tuple[StageReport, ...]]: ...

    async def documents(self) -> list[Document]: ...
    async def document(self, id: str) -> Document: ...
    async def create_document(
        self, *, name: str, recipe: RecipeChoice, preset: str | None, duplex: bool
    ) -> Document: ...
    async def turn_over(self, document: str) -> Document: ...
    async def finish_duplex(self, document: str, order: Order) -> Document: ...
    async def split(self, page: str, name: str) -> Document: ...
    async def combine(self, document: str, deep: bool) -> Document: ...
    async def make_profile(self, page: str, reference: str) -> ProfileReport: ...
    async def profiles(self, device: str) -> list[ProfileReport]: ...
    async def delete_profile(self, device: str, source: str) -> None: ...
    async def export(
        self, document: str, settings: OutputSettings, destination: str, folder: Path | None
    ) -> tuple[list[str], list[Note]]:
        """Writes the files to `folder` here, or to a named destination, and returns their paths."""
        ...


class LocalSession:
    def __init__(self, data: Path | None = None) -> None:
        self.app = Application(data)
        self._events: asyncio.Queue[Event] = asyncio.Queue()
        self.app.runner.listen(self._events.put_nowait)

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.app.__aexit__()

    async def devices(self, hosts: list[str], timeout: float) -> list[DeviceDescriptor]:
        for host in hosts:
            await self.app.manager.connect(host)
        return await self.app.discover(timeout)

    async def problems(self) -> dict[str, str]:
        return {name: str(error) for name, error in self.app.manager.problems.items()}

    async def device(self, text: str, timeout: float) -> DeviceDescriptor:
        return await self.app.manager.resolve(text, timeout)

    async def capabilities(self, device: str) -> Capabilities:
        return await self.app.manager.capabilities(device)

    async def status(self, device: str) -> DeviceStatus:
        return await self.app.manager.status(device)

    async def presets(self) -> list[Preset]:
        return self.app.presets.all()

    async def preset(self, name: str) -> Preset:
        return self.app.presets.get(name)

    async def resolve(self, preset: str, device: DeviceDescriptor) -> Resolved | Unresolvable:
        return await self.app.resolve_preset(preset, device)

    async def recipes(self) -> list[Recipe]:
        return self.app.recipes.all()

    async def recipe(self, reference: str) -> Recipe:
        return self.app.recipes.get(reference)

    async def scan(
        self,
        device: DeviceDescriptor,
        request: ScanRequest,
        *,
        workflow: str,
        document: str,
        preset: str | None,
    ) -> AsyncGenerator[Event | JobRecord]:
        job = self.app.runner.prepare(
            device, request, workflow=workflow, document=document, preset=preset
        )
        running = asyncio.create_task(self.app.runner.run(job))
        running.add_done_callback(lambda _: self._events.put_nowait(_END))
        try:
            while (event := await self._events.get()) is not _END:
                yield event
            yield await running
        finally:
            if not running.done():
                running.cancel()
            # Waits until the device has let go of the job.
            await asyncio.gather(running, return_exceptions=True)

    async def page(self, id: str) -> PageRecord:
        return self.app.storage.page(id)

    async def master(self, page: PageRecord) -> bytes:
        return self.app.storage.master(page)

    async def render(
        self, page: PageRecord, recipe: RecipeChoice, rotate: int
    ) -> tuple[bytes, tuple[StageReport, ...]]:
        found = self.app.recipes.get(recipe)
        rendered = await asyncio.to_thread(self.app.renderer.render, page, found, rotate=rotate)
        return encode_png(rendered.raster), rendered.reports

    async def documents(self) -> list[Document]:
        return self.app.storage.documents()

    async def document(self, id: str) -> Document:
        return self.app.storage.document(id)

    async def create_document(
        self, *, name: str, recipe: RecipeChoice, preset: str | None, duplex: bool
    ) -> Document:
        self.app.recipes.get(recipe)  # an unknown one is told now rather than after the scan
        waiting = Duplex() if duplex else None
        return self.app.storage.create_document(
            name=name, recipe=recipe, preset=preset, duplex=waiting
        )

    async def turn_over(self, document: str) -> Document:
        return turn_over(self.app.storage, document)

    async def finish_duplex(self, document: str, order: Order) -> Document:
        return finish_duplex(self.app.storage, document, order)

    async def split(self, page: str, name: str) -> Document:
        record = self.app.storage.page(page)
        return await asyncio.to_thread(split_photos, self.app.storage, record, name=name)

    async def combine(self, document: str, deep: bool) -> Document:
        return combine(self.app.storage, self.app.recipes, document, deep=deep)

    async def make_profile(self, page: str, reference: str) -> ProfileReport:
        record = self.app.storage.page(page)
        return await asyncio.to_thread(make_profile, self.app.storage, record, reference)

    async def profiles(self, device: str) -> list[ProfileReport]:
        return profiles(self.app.storage, device)

    async def delete_profile(self, device: str, source: str) -> None:
        delete_profile(self.app.storage, device, source)

    async def export(
        self, document: str, settings: OutputSettings, destination: str, folder: Path | None
    ) -> tuple[list[str], list[Note]]:
        target = folder or self.app.destination(destination)
        result, paths = await asyncio.to_thread(self.app.export, document, settings, target)
        return [str(path) for path in paths], list(result.notes)


_END = Event(0, "", "end", {})
