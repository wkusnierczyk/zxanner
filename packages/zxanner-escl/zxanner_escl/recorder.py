"""Records the eSCL backend's exchanges for the probe tool."""

from __future__ import annotations

import time
from typing import Any

import httpx
from zxanner_device.quirks import QuirkBook
from zxanner_device.validate import ValidatedRequest

from zxanner_escl.backend import EsclBackend
from zxanner_escl.mapping import to_settings

KEPT_HEADERS = ("content-type", "location", "retry-after")
DOCUMENTS = {"/ScannerCapabilities": "capabilities.xml", "/ScannerStatus": "status.xml"}


class EsclRecorder(httpx.AsyncBaseTransport):
    protocol = "escl"

    def __init__(self, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._transport = transport or httpx.AsyncHTTPTransport(verify=False)
        self._exchanges: list[dict[str, Any]] = []
        self._documents: dict[str, bytes] = {}

    def backend(self, quirks: QuirkBook) -> EsclBackend:
        return EsclBackend(quirks, transport=self)

    def documents(self) -> dict[str, bytes]:
        return dict(self._documents)

    def take(self) -> list[dict[str, Any]]:
        taken, self._exchanges = self._exchanges, []
        return taken

    def settings(self, request: ValidatedRequest) -> dict[str, Any]:
        settings = to_settings(request, "2.0")
        return {
            "source": settings.input_source,
            "duplex": settings.duplex,
            "color": settings.color_mode,
            "format": settings.format,
            "resolution": [settings.x_resolution, settings.y_resolution],
            "regions": [list(region) for region in settings.regions],
        }

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        started = time.perf_counter()
        exchange: dict[str, Any] = {"method": request.method, "path": request.url.path}
        if request.content:
            exchange["body"] = request.content.decode(errors="replace")
        self._exchanges.append(exchange)
        try:
            response = await self._transport.handle_async_request(request)
            content = await response.aread()
            await response.aclose()
        except httpx.HTTPError as error:
            exchange["error"] = type(error).__name__
            raise
        answer: dict[str, Any] = {
            "status": response.status_code,
            "headers": {k: response.headers[k] for k in KEPT_HEADERS if k in response.headers},
            "bytes": len(content),
            "seconds": round(time.perf_counter() - started, 3),
        }
        if content.lstrip()[:1] == b"<":
            answer["body"] = content.decode(errors="replace")
        exchange["answer"] = answer
        for path, name in DOCUMENTS.items():
            if response.status_code == 200 and request.url.path.endswith(path):
                self._documents[name] = content
        return httpx.Response(response.status_code, headers=response.headers, content=content)

    async def aclose(self) -> None:
        # The backend closes one client per device, and they share this transport; the process ends
        # soon after, so it is left to `close`.
        pass

    async def close(self) -> None:
        await self._transport.aclose()
