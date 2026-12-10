"""What the endpoints share."""

from __future__ import annotations

import asyncio
from typing import Annotated, cast

from fastapi import Depends, Request
from zxanner_core.app import Application

from zxanner_service.jobs import Jobs


class State:
    def __init__(self, app: Application) -> None:
        self.app = app
        self.jobs = Jobs(app)
        #: Rendering and exporting take all a core can give; two at once leave room for scanning.
        self.heavy = asyncio.Semaphore(2)


def _state(request: Request) -> State:
    return cast(State, request.app.state.zxanner)


Shared = Annotated[State, Depends(_state)]
