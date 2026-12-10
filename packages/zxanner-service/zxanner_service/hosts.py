"""Refuses requests made under a name that is not this service's.

The service asks for no password, so a web page must not be able to reach it by pointing a name of its
own at this machine's address (DNS rebinding). An address, `localhost` and `.local` names cannot be
pointed elsewhere like that; any other name has to be configured.
"""

from __future__ import annotations

import ipaddress

from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from zxanner_service.errors import ErrorEnvelope


class HostCheck:
    def __init__(self, app: ASGIApp, allowed: tuple[str, ...] = ()) -> None:
        self.app = app
        self.allowed = frozenset(name.lower() for name in allowed)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and not self._known(Headers(scope=scope).get("host", "")):
            envelope = ErrorEnvelope(
                kind="invalid",
                code="unknown_host",
                detail="the service is not known by this name; add it to `allowed_hosts`",
            )
            response = JSONResponse(envelope.model_dump(exclude_none=True), 421)
            await response(scope, receive, send)
            return
        await self.app(scope, receive, send)

    def _known(self, header: str) -> bool:
        name = header.rsplit(":", 1)[0] if not header.endswith("]") else header
        name = name.strip("[]").lower().rstrip(".")
        if name == "localhost" or name.endswith((".local", ".localhost")) or name in self.allowed:
            return True
        if "." not in name and ":" not in name and name:
            return True  # a bare name, as the local network gives its machines
        try:
            ipaddress.ip_address(name)
        except ValueError:
            return False
        return True
