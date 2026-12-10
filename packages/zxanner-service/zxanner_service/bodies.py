"""Refuses requests too large to be meant. Nothing that is sent here is: scans come from the scanner."""

from __future__ import annotations

from typing import Final

from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from zxanner_service.errors import ErrorEnvelope

#: Bytes. The largest thing anyone sends is the reference file of a colour target, up to a million.
LIMIT: Final = 4_000_000


class BodyLimit:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        stated = Headers(scope=scope).get("content-length", "0")
        if not stated.isdecimal() or int(stated) > LIMIT:
            await _refuse(scope, receive, send)
            return
        # One that does not state its size is read up to the limit before anyone else sees it.
        kept: list[Message] = []
        size, more = 0, "transfer-encoding" in Headers(scope=scope)
        while more:
            message = await receive()
            kept.append(message)
            size += len(message.get("body", b""))
            more = message["type"] == "http.request" and message.get("more_body", False)
            if size > LIMIT:
                await _refuse(scope, receive, send)
                return

        async def replay() -> Message:
            return kept.pop(0) if kept else await receive()

        await self.app(scope, replay, send)


async def _refuse(scope: Scope, receive: Receive, send: Send) -> None:
    envelope = ErrorEnvelope(
        kind="invalid", code="too_large", detail=f"a request may hold {LIMIT // 1_000_000} MB"
    )
    await JSONResponse(envelope.model_dump(exclude_none=True), 413)(scope, receive, send)
