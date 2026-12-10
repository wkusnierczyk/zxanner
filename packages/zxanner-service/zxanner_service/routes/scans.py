"""Scans, and the jobs they become."""

from __future__ import annotations

import json
from collections.abc import AsyncGenerator
from contextlib import aclosing
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Header, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, model_validator
from zxanner_core.preset import Preset, Resolved, Unresolvable, resolve
from zxanner_core.recipe import RecipeChoice
from zxanner_core.records import Document, Duplex, JobRecord
from zxanner_core.workflows import split_jobs
from zxanner_core.workflows.multipass import MOST_PASSES
from zxanner_device.backend import ScanRequest
from zxanner_device.validate import require

from zxanner_service.errors import PresetRefused
from zxanner_service.state import Shared

router = APIRouter(tags=["scans"])

#: That one request can become: regions, where a device takes one at a time, by passes.
MOST_JOBS = 64

WorkflowName = Literal[
    "scan", "preview", "batch", "duplex", "manual_duplex", "photo_split", "multi_pass"
]


class Scan(BaseModel):
    """What to scan: a preset, or a request, or a preset with a request that takes its place.

    Pages go into `document` if it is given, else into a new one. A preview makes no document.
    """

    device: str
    request: ScanRequest | None = None
    preset: str | None = None
    workflow: WorkflowName | None = Field(
        default=None, description="Left out, it follows from the preset or the source"
    )
    document: str | None = None
    name: str = Field(default="", max_length=200)
    recipe: RecipeChoice = None
    passes: int = Field(
        default=1,
        ge=1,
        le=MOST_PASSES,
        description="Scan the same this many times, for `POST /documents/{id}/combine` to average",
    )
    queue: bool = Field(
        default=False, description="Wait for a busy device instead of being refused"
    )

    @model_validator(mode="after")
    def _something_to_scan(self) -> Scan:
        if self.request is None and self.preset is None:
            raise ValueError("a scan needs a request or a preset")
        if self.passes > 1 and self.request and len(self.request.regions) > 1:
            raise ValueError("several passes become one page, so they take one region")
        return self


class Accepted(BaseModel):
    """Several jobs for several passes, or for several regions on a device that takes one at a time."""

    jobs: list[JobRecord]
    document: Document | None
    #: 0 when the first job runs at once.
    queue_position: int


class JobView(BaseModel):
    job: JobRecord
    resumable: bool


@router.post("/scans", status_code=202)
async def scan(body: Scan, state: Shared) -> Accepted:
    """Starts a scan. What the device cannot do is refused here, before anything is sent."""
    app = state.app
    device = await app.ensure(body.device)
    capabilities = await app.manager.capabilities(device.id)
    preset: Preset | None = None
    request, workflow = body.request, body.workflow
    if body.preset is not None:
        preset = app.presets.get(body.preset)
        if request is None:
            resolved = resolve(preset, capabilities, device)
            if isinstance(resolved, Unresolvable):
                raise PresetRefused(resolved)
            request = resolved.request
            workflow = workflow or resolved.workflow
    assert request is not None
    requests = [require(r, capabilities).request for r in split_jobs(request, capabilities)]
    requests = [each for each in requests for _ in range(body.passes)]
    if len(requests) > MOST_JOBS:
        raise HTTPException(422, f"that would be {len(requests)} jobs; {MOST_JOBS} go at once")
    if workflow is None:
        source = capabilities.source(request.source)
        assert source is not None  # it has just been validated
        workflow = ("duplex" if source.duplex else "batch") if source.multi_page else "scan"
    if not body.queue:
        state.jobs.check_free(device.id)

    recipe = body.recipe if body.recipe is not None else (preset.recipe if preset else None)
    document: Document | None = None
    if body.document is not None:
        document = app.storage.document(body.document)
    elif workflow != "preview":
        app.recipes.get(recipe)  # an unknown one is refused now rather than after the scan
        document = app.storage.create_document(
            name=body.name,
            recipe=recipe,
            preset=body.preset,
            duplex=Duplex() if workflow == "manual_duplex" else None,
        )
    position = state.jobs.position(device.id)
    jobs = [
        app.runner.prepare(
            device,
            each,
            workflow=workflow,
            document=document.id if document else None,
            preset=body.preset,
        )
        for each in requests
    ]
    state.jobs.submit(jobs, queue=True)
    return Accepted(jobs=jobs, document=document, queue_position=position)


@router.post("/presets/{name}/resolve", tags=["presets"])
async def resolve_preset(
    name: str, device: Annotated[str, Query()], state: Shared
) -> Resolved | Unresolvable:
    """What a preset comes to on a device, without scanning."""
    found = await state.app.ensure(device)
    return await state.app.resolve_preset(name, found)


@router.get("/jobs")
async def list_jobs(
    state: Shared, limit: Annotated[int, Query(ge=1, le=1000)] = 50
) -> list[JobRecord]:
    """The latest jobs first."""
    return state.app.storage.jobs(limit)


@router.get("/jobs/{id}")
async def get_job(id: str, state: Shared) -> JobView:
    job = state.app.storage.job(id)
    return JobView(job=job, resumable=job.state.resumable)


@router.delete("/jobs/{id}")
async def cancel_job(id: str, state: Shared) -> JobRecord:
    """Cancels a job on the device too, and answers once it has ended. Its pages are kept."""
    return await state.jobs.cancel(id)


@router.post("/jobs/{id}/resume", status_code=202)
async def resume_job(id: str, state: Shared) -> JobRecord:
    """Goes on with a batch that a jam, an empty feeder or an open cover stopped, in the same
    document."""
    job = state.app.storage.job(id)
    await state.app.ensure(job.device)
    state.jobs.check_free(job.device)
    again = await state.app.runner.resume(job)
    state.jobs.submit([again], queue=True)
    return again


STREAM: dict[int | str, dict[str, Any]] = {
    200: {"content": {"text/event-stream": {}}, "description": "Server-sent events"}
}
Owner = Annotated[
    bool, Query(description="Cancel the jobs when this connection goes away and stays away")
]
LastEvent = Annotated[int, Header(ge=0)]


@router.get("/jobs/{id}/events", response_class=StreamingResponse, responses=STREAM)
async def job_events(
    id: str, state: Shared, owner: Owner = False, last_event_id: LastEvent = 0
) -> StreamingResponse:
    """A job's events as they happen: `state_changed`, `page_received`, `delivery_warning`, `rejected`.

    Starts with those that have already happened, or with those after `Last-Event-ID`, and ends with
    the job.
    """
    return _stream(state, [id], owner, last_event_id)


@router.get("/events", response_class=StreamingResponse, responses=STREAM)
async def events_of_jobs(
    job: Annotated[list[str], Query(min_length=1, max_length=64)],
    state: Shared,
    owner: Owner = False,
    last_event_id: LastEvent = 0,
) -> StreamingResponse:
    """The events of several jobs in one stream, which ends with the last of them.

    A browser opens six connections to a service and no more, and one scan can be sixteen jobs.
    """
    return _stream(state, job, owner, last_event_id)


def _stream(state: Shared, jobs: list[str], owner: bool, after: int) -> StreamingResponse:
    for job in jobs:
        state.app.storage.job(job)

    async def stream() -> AsyncGenerator[str]:
        if owner:
            for job in jobs:
                state.jobs.own(job)
        try:
            async with aclosing(state.jobs.events_of(jobs, after)) as events:
                async for event in events:
                    if event is None:
                        yield ": still here\n\n"
                    else:
                        data = json.dumps({"job": event.job} | event.data)
                        yield f"id: {event.id}\nevent: {event.kind}\ndata: {data}\n\n"
        finally:
            if owner:
                for job in jobs:
                    state.jobs.disown(job)

    headers = {"Cache-Control": "no-store", "X-Accel-Buffering": "no"}
    return StreamingResponse(stream(), media_type="text/event-stream", headers=headers)
