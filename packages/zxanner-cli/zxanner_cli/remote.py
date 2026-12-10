"""What the commands ask of zxanner, answered by a service elsewhere."""

from __future__ import annotations

import json
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Self

import httpx
from pydantic import BaseModel, TypeAdapter
from zxanner_core.color.profile import ProfileReport
from zxanner_core.export import Export, ExportFile, Note, OutputSettings, write_export
from zxanner_core.preset import Preset, Resolved, Unresolvable
from zxanner_core.recipe import Recipe, RecipeChoice, find_recipe
from zxanner_core.records import Document, JobRecord, PageRecord
from zxanner_core.runner import Event
from zxanner_core.stages import StageReport
from zxanner_core.storage import StorageError
from zxanner_core.workflows import DuplexCountMismatch
from zxanner_device.backend import DeviceDescriptor, DeviceStatus, ScanRequest
from zxanner_device.capabilities import Capabilities
from zxanner_device.errors import ErrorCode, ScannerError
from zxanner_device.manager import find_device, looks_like_address
from zxanner_device.validate import Problem, Rejected, RequestRejected

from zxanner_cli.local import Order


class ServiceError(StorageError):
    """The service cannot be reached, or does not answer like one."""


class RemoteSession:
    def __init__(self, url: str) -> None:
        self.url = url.rstrip("/").removesuffix("/api")
        # Scanning, rendering and reading text take their time; only connecting should be quick.
        self._http = httpx.AsyncClient(
            base_url=f"{self.url}/api", timeout=httpx.Timeout(600, connect=10)
        )
        self._problems: dict[str, str] = {}

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *_: object) -> None:
        await self._http.aclose()

    # Devices

    async def devices(self, hosts: list[str], timeout: float) -> list[DeviceDescriptor]:
        for host in hosts:
            await self._ask("POST", "/devices/connect", {"address": host})
        return self._listed(await self._ask("POST", "/devices/discover", {"timeout": timeout}))

    async def problems(self) -> dict[str, str]:
        return self._problems

    async def device(self, text: str, timeout: float) -> DeviceDescriptor:
        known = self._listed(await self._ask("GET", "/devices"))
        if found := find_device(known, text):
            return found
        if looks_like_address(text):
            return DeviceDescriptor.model_validate(
                await self._ask("POST", "/devices/connect", {"address": text})
            )
        found = find_device(await self.devices([], timeout), text)
        if found is None:
            raise ScannerError(ErrorCode.DEVICE_UNKNOWN, f"no device {text!r} was found")
        return found

    async def capabilities(self, device: str) -> Capabilities:
        return Capabilities.model_validate(
            await self._ask("GET", f"/devices/{device}/capabilities")
        )

    async def status(self, device: str) -> DeviceStatus:
        return DeviceStatus.model_validate(await self._ask("GET", f"/devices/{device}/status"))

    def _listed(self, answer: Any) -> list[DeviceDescriptor]:
        self._problems = answer["problems"]
        return [DeviceDescriptor.model_validate(entry["device"]) for entry in answer["devices"]]

    # Presets and recipes

    async def presets(self) -> list[Preset]:
        answer = await self._ask("GET", "/presets")
        return [Preset.model_validate(entry["preset"]) for entry in answer]

    async def preset(self, name: str) -> Preset:
        return Preset.model_validate((await self._ask("GET", f"/presets/{name}"))["preset"])

    async def resolve(self, preset: str, device: DeviceDescriptor) -> Resolved | Unresolvable:
        answer = await self._ask("POST", f"/presets/{preset}/resolve", params={"device": device.id})
        either: TypeAdapter[Resolved | Unresolvable] = TypeAdapter(Resolved | Unresolvable)
        return either.validate_python(answer)

    async def recipes(self) -> list[Recipe]:
        return [Recipe.model_validate(entry) for entry in await self._ask("GET", "/recipes")]

    async def recipe(self, reference: str) -> Recipe:
        return find_recipe(await self.recipes(), reference)

    # Scanning

    async def scan(
        self,
        device: DeviceDescriptor,
        request: ScanRequest,
        *,
        workflow: str,
        document: str,
        preset: str | None,
    ) -> AsyncGenerator[Event | JobRecord]:
        body = {
            "device": device.id,
            "request": request,
            "workflow": workflow,
            "document": document,
            "preset": preset,
        }
        accepted = await self._ask("POST", "/scans", body)
        job = accepted["jobs"][0]["id"]
        ended = False
        try:
            # As the owner: should this process vanish, the service cancels the job by itself.
            async for event in self._events(job):
                yield event
            ended = True
            yield JobRecord.model_validate((await self._ask("GET", f"/jobs/{job}"))["job"])
        finally:
            if not ended:
                await self._ask("DELETE", f"/jobs/{job}")

    async def _events(self, job: str) -> AsyncGenerator[Event]:
        last = 0
        while True:
            headers = {"Last-Event-ID": str(last)}
            path, owner = f"/jobs/{job}/events", {"owner": "true"}
            try:
                async with self._http.stream("GET", path, params=owner, headers=headers) as answer:
                    if not answer.is_success:
                        await answer.aread()
                        raise _error(answer)
                    fields: dict[str, str] = {}
                    async for line in answer.aiter_lines():
                        if line:
                            key, _, value = line.partition(": ")
                            fields[key] = value
                        elif "id" in fields:
                            last = int(fields["id"])
                            yield Event(last, job, fields["event"], json.loads(fields["data"]))
                            fields = {}
                return
            except httpx.ReadError:
                continue  # the connection broke: pick the events up where they stopped

    # Pages and documents

    async def page(self, id: str) -> PageRecord:
        return PageRecord.model_validate(await self._ask("GET", f"/pages/{id}"))

    async def master(self, page: PageRecord) -> bytes:
        return await self._download(f"/pages/{page.id}/master")

    async def render(
        self, page: PageRecord, recipe: RecipeChoice, rotate: int
    ) -> tuple[bytes, tuple[StageReport, ...]]:
        body = {"recipe": recipe, "rotate": rotate}
        answer = await self._ask("POST", f"/pages/{page.id}/render", body)
        reports = tuple(StageReport.model_validate(report) for report in answer["reports"])
        return await self._download(answer["image"].removeprefix("/api")), reports

    async def documents(self) -> list[Document]:
        return [Document.model_validate(entry) for entry in await self._ask("GET", "/documents")]

    async def document(self, id: str) -> Document:
        return Document.model_validate(await self._ask("GET", f"/documents/{id}"))

    async def create_document(
        self, *, name: str, recipe: RecipeChoice, preset: str | None, duplex: bool
    ) -> Document:
        body = {"name": name, "recipe": recipe, "preset": preset, "duplex": duplex}
        return Document.model_validate(await self._ask("POST", "/documents", body))

    async def turn_over(self, document: str) -> Document:
        answer = await self._ask("POST", f"/documents/{document}/turn-over")
        return Document.model_validate(answer)

    async def finish_duplex(self, document: str, order: Order) -> Document:
        path = f"/documents/{document}/finish-duplex"
        return Document.model_validate(await self._ask("POST", path, {"order": order}))

    async def split(self, page: str, name: str) -> Document:
        return Document.model_validate(
            await self._ask("POST", f"/pages/{page}/split", {"name": name})
        )

    async def combine(self, document: str, deep: bool) -> Document:
        answer = await self._ask("POST", f"/documents/{document}/combine", {"deep": deep})
        return Document.model_validate(answer)

    async def make_profile(self, page: str, reference: str) -> ProfileReport:
        answer = await self._ask("POST", f"/pages/{page}/profile", {"reference": reference})
        return ProfileReport.model_validate(answer)

    async def profiles(self, device: str) -> list[ProfileReport]:
        answer = await self._ask("GET", f"/devices/{device}/profiles")
        return [ProfileReport.model_validate(entry) for entry in answer]

    async def delete_profile(self, device: str, source: str) -> None:
        await self._ask("DELETE", f"/devices/{device}/profiles/{source}")

    async def export(
        self, document: str, settings: OutputSettings, destination: str, folder: Path | None
    ) -> tuple[list[str], list[Note]]:
        """To a folder on this machine, or to a destination on the service's."""
        plain = settings.model_dump(mode="json", include=set(OutputSettings.model_fields))
        body = {"settings": plain, "destination": destination if folder is None else None}
        answer = await self._ask("POST", f"/documents/{document}/export", body)
        notes = [Note.model_validate(note) for note in answer["notes"]]
        if folder is None:
            return answer["written"], notes
        files = []
        for file in answer["files"]:
            data = await self._download(file["url"].removeprefix("/api"))
            files.append(ExportFile(Path(file["name"]).name, file["mime"], data))
        return [str(p) for p in write_export(Export(tuple(files), ()), folder)], notes

    # HTTP

    async def _ask(
        self, method: str, path: str, body: Any = None, *, params: dict[str, str] | None = None
    ) -> Any:
        content = None
        headers = {}
        if body is not None:
            content = json.dumps(body, default=_plain)
            headers["Content-Type"] = "application/json"
        async with self._reachable():
            answer = await self._http.request(
                method, path, content=content, headers=headers, params=params
            )
        if not answer.is_success:
            raise _error(answer)
        return answer.json() if answer.content else None

    async def _download(self, path: str) -> bytes:
        async with self._reachable():
            answer = await self._http.get(path)
        if not answer.is_success:
            raise _error(answer)
        return answer.content

    @asynccontextmanager
    async def _reachable(self) -> AsyncGenerator[None]:
        try:
            yield
        except httpx.HTTPError as error:
            detail = f"no service at {self.url}: {type(error).__name__} {error}"
            raise ServiceError("service_unreachable", detail) from error


def _plain(value: Any) -> Any:
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    raise TypeError(type(value).__name__)


def _error(answer: httpx.Response) -> Exception:
    """The error the service met, as the same exception it would have been here."""
    try:
        body = answer.json()
        code, detail = body["code"], body["detail"]
    except (ValueError, KeyError, TypeError):
        what = f"{answer.request.url} answered {answer.status_code}, not like a zxanner service"
        return ServiceError("service_unknown", what)
    if code == "duplex_count_mismatch":
        return DuplexCountMismatch(body["fronts"], body["backs"])
    if body["kind"] == "rejected" and body.get("problems"):
        problems = tuple(Problem.model_validate(problem) for problem in body["problems"])
        return RequestRejected(Rejected(problems=problems))
    if code in set(ErrorCode):
        return ScannerError(ErrorCode(code), detail)
    return StorageError(code, detail)
