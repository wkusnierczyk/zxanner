"""Puts the service together."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path

import uvicorn
from fastapi import APIRouter, FastAPI, HTTPException
from pydantic import BaseModel
from zxanner_core.app import Application
from zxanner_core.config import data_folder, load_config
from zxanner_device.errors import ScannerError

from zxanner_service import __version__, web
from zxanner_service.bodies import BodyLimit
from zxanner_service.errors import RESPONSES, install
from zxanner_service.hosts import HostCheck
from zxanner_service.routes import book, devices, documents, pages, scans
from zxanner_service.state import Shared, State

log = logging.getLogger(__name__)

PREFIX = "/api"


class Health(BaseModel):
    status: str
    version: str


def create_app(data: Path | None = None, *, look_around: bool = True) -> FastAPI:
    """The ASGI application. `look_around` looks for devices when it starts."""

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
        async with Application(data) as application:
            state = State(application)
            app.state.zxanner = state
            for job in application.storage.close_interrupted_jobs():
                log.warning("job %s was running when the service last stopped", job.id)
            looking = asyncio.create_task(_look_around(state)) if look_around else None
            try:
                yield
            finally:
                if looking:
                    looking.cancel()
                    with contextlib.suppress(asyncio.CancelledError):
                        await looking
                await state.jobs.close()

    app = FastAPI(
        title="zxanner",
        version=__version__,
        description="Scan with any supported scanner. Every failure has the body `ErrorEnvelope`.",
        lifespan=lifespan,
        openapi_url=f"{PREFIX}/openapi.json",
        docs_url=f"{PREFIX}/docs",
        redoc_url=None,
    )
    api = APIRouter(prefix=PREFIX, responses=RESPONSES)

    @api.get("/health", tags=["service"])
    async def health(state: Shared) -> Health:
        """Whether scans can be kept and found again; if not, 503 and why."""
        state.app.storage.check()
        return Health(status="ok", version=__version__)

    for part in (devices, scans, pages, documents, book):
        api.include_router(part.router)

    @api.api_route("/{path:path}", include_in_schema=False)
    async def unknown(path: str) -> None:
        # Told as the API tells everything, before the web page's route takes it.
        raise HTTPException(404, f"the API has no /{path}")

    app.include_router(api)
    web.install(app)
    install(app)
    config = load_config((data or data_folder()).expanduser())
    app.add_middleware(BodyLimit)
    app.add_middleware(HostCheck, allowed=config.allowed_hosts)
    return app


async def _look_around(state: State) -> None:
    try:
        await state.app.discover()
        await devices.remember(state)
    except ScannerError as error:
        log.warning("looking for devices: %s", error)


def show_log() -> None:
    """Shows what zxanner has to say from INFO on, unless more has been asked for already."""
    if logging.getLogger().isEnabledFor(logging.INFO):
        return
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s", force=True)
    logging.getLogger("httpx").setLevel(logging.WARNING)  # each question to a scanner, every 2 s


def serve(data: Path | None = None, host: str | None = None, port: int | None = None) -> None:
    """Runs the service until it is stopped."""
    config = load_config((data or data_folder()).expanduser())
    show_log()
    uvicorn.run(
        create_app(data),
        host=host or config.host,
        port=config.port if port is None else port,
        # An open event stream must not hold up stopping; its job is cancelled either way.
        timeout_graceful_shutdown=3,
    )
