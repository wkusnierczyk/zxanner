"""The HTTP side of eSCL: one device, its typed errors, nothing about the neutral model."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Final
from urllib.parse import urlsplit, urlunsplit

import httpx
from zxanner_device.errors import ErrorCode, ScannerError
from zxanner_device.quirks import DeviceQuirks

from zxanner_escl.xml import (
    ScannerCapabilities,
    ScannerStatus,
    ScanSettings,
    XmlError,
    build_settings,
    parse_capabilities,
    parse_status,
)

DEFAULT_PATH: Final = "/eSCL"
GONE: Final = (404, 410)
MB: Final = 1_000_000
#: What an answer may hold, unpacked. A page of 216 x 356 mm at 1200 dpi is 514 MB in 24-bit colour.
XML_LIMIT: Final = 4 * MB
PAGE_LIMIT: Final = 1200 * MB


@dataclass(frozen=True)
class Timeouts:
    """Seconds. A page at a high resolution can take minutes before its first byte."""

    request: float = 15
    page: float = 180
    page_poll: float = 1
    #: For a whole answer to arrive, however steadily it comes.
    transfer: float = 900


@dataclass(frozen=True)
class Document:
    data: bytes
    mime: str


def base_url(address: str) -> str:
    """`host`, `host:port` or a URL, with eSCL's usual path when none is given."""
    text = address.strip()
    if "://" not in text:
        text = f"http://{text}"
    try:
        parts = urlsplit(text)
        _ = parts.port  # raises for what is no port
    except ValueError:
        raise ScannerError(ErrorCode.UNREACHABLE, f"{address!r} is no device address") from None
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ScannerError(ErrorCode.UNREACHABLE, f"{address!r} is no device address")
    path = parts.path.rstrip("/") or DEFAULT_PATH
    return urlunsplit((parts.scheme, parts.netloc, path, "", ""))


class EsclClient:
    def __init__(
        self,
        url: str,
        *,
        timeouts: Timeouts | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.url = url
        self.timeouts = timeouts or Timeouts()
        # Scanners present self-signed certificates for names nobody resolves, so https here keeps
        # the page off the wire in clear but does not prove who the device is.
        self._http = httpx.AsyncClient(
            timeout=self.timeouts.request, transport=transport, verify=False, trust_env=False
        )

    async def close(self) -> None:
        await self._http.aclose()

    async def capabilities(self, quirks: DeviceQuirks) -> ScannerCapabilities:
        response = await self._awake(quirks, lambda: self._get("/ScannerCapabilities"))
        return _read(parse_capabilities, self._expect(response, 200, "ScannerCapabilities"))

    async def status(self, quirks: DeviceQuirks) -> ScannerStatus:
        response = await self._awake(quirks, lambda: self._get("/ScannerStatus"))
        return _read(parse_status, self._expect(response, 200, "ScannerStatus"))

    async def create_job(self, settings: ScanSettings, quirks: DeviceQuirks) -> str:
        """Submits a job and returns its URL. A busy device is asked again only if a quirk says so."""
        body = build_settings(settings)

        async def post() -> httpx.Response:
            headers = {"Content-Type": "text/xml"}
            url = f"{self.url}/ScanJobs"
            return await self._send("POST", url, XML_LIMIT, content=body, headers=headers)

        retry = quirks.busy_retry
        attempt = 0
        while True:
            response = await self._awake(quirks, post)
            if response.status_code != 503:
                break
            if attempt >= retry.max_retries:
                raise ScannerError(
                    ErrorCode.BUSY,
                    "the device is busy",
                    backend_detail=_detail(response) | {"attempts": attempt + 1},
                )
            attempt += 1
            await asyncio.sleep(retry.after_ms / 1000)
        self._expect(response, 201, "ScanJobs")
        location: str = response.headers.get("Location", "")
        path = urlsplit(location).path.rstrip("/")
        if not path:
            raise ScannerError(
                ErrorCode.PROTOCOL_ERROR,
                "the device accepted the job without saying where it is",
                backend_detail=_detail(response),
            )
        # Only the path is used: devices put host names in it that do not resolve.
        parts = urlsplit(self.url)
        if not path.startswith("/"):
            path = f"{parts.path}/ScanJobs/{path}"
        return urlunsplit((parts.scheme, parts.netloc, path, "", ""))

    async def next_document(self, job: str, *, wait: bool = True) -> Document | httpx.Response:
        """The next page, or the response that says why there is none.

        503 means that the page is not ready yet; it is asked for again until the page's time is up.
        Without `wait`, when no other page is due, it is an answer like any other.
        """
        deadline = asyncio.get_running_loop().time() + self.timeouts.page
        while True:
            left = deadline - asyncio.get_running_loop().time()
            if left <= 0:
                raise ScannerError(
                    ErrorCode.TIMEOUT, f"no page within {self.timeouts.page:g} seconds"
                )
            response = await _typed(
                lambda left=left: self._send(  # type: ignore[misc]
                    "GET",
                    f"{job}/NextDocument",
                    PAGE_LIMIT,
                    timeout=httpx.Timeout(self.timeouts.request, read=left),
                )
            )
            if response.status_code == 200:
                mime = response.headers.get("Content-Type", "").partition(";")[0].strip()
                return Document(response.content, mime)
            if response.status_code != 503 or not wait:
                return response
            await asyncio.sleep(min(self.timeouts.page_poll, left))

    async def delete_job(self, job: str) -> None:
        response = await _typed(lambda: self._send("DELETE", job, XML_LIMIT))
        if not response.is_success and response.status_code not in GONE:
            raise protocol_error(response, "deleting the job")

    async def _get(self, path: str) -> httpx.Response:
        return await self._send("GET", self.url + path, XML_LIMIT)

    async def _send(self, method: str, url: str, limit: int, **how: Any) -> httpx.Response:
        """A request whose answer has to end: by size, since it is kept in memory, and by time."""
        body = bytearray()
        async with (
            asyncio.timeout(self.timeouts.transfer),
            self._http.stream(method, url, **how) as answer,
        ):
            async for part in answer.aiter_bytes():
                body += part
                if len(body) > limit:
                    raise ScannerError(
                        ErrorCode.PROTOCOL_ERROR,
                        f"the device's answer is over {limit // MB} MB",
                        backend_detail={"http_status": answer.status_code, "url": str(answer.url)},
                    )
        # It has been unpacked, so the headers about how it was packed no longer hold.
        packing = ("content-encoding", "content-length", "transfer-encoding")
        headers = [(k, v) for k, v in answer.headers.multi_items() if k.lower() not in packing]
        return httpx.Response(
            answer.status_code, headers=headers, content=bytes(body), request=answer.request
        )

    async def _awake(
        self, quirks: DeviceQuirks, send: Callable[[], Awaitable[httpx.Response]]
    ) -> httpx.Response:
        """Sends a request, giving a device that does not answer a bounded time to wake up."""
        retry = quirks.wake_retry
        for attempt in range(retry.max_retries + 1):
            try:
                return await _typed(send)
            except ScannerError as error:
                if error.code is not ErrorCode.UNREACHABLE or attempt == retry.max_retries:
                    raise
                await asyncio.sleep(retry.after_ms / 1000)
        raise AssertionError("unreachable")

    def _expect(self, response: httpx.Response, status: int, what: str) -> bytes:
        if response.status_code != status:
            raise protocol_error(response, what)
        return response.content


def protocol_error(response: httpx.Response, what: str) -> ScannerError:
    return ScannerError(
        ErrorCode.PROTOCOL_ERROR,
        f"{what}: the device answered {response.status_code}",
        backend_detail=_detail(response),
    )


def _detail(response: httpx.Response) -> dict[str, object]:
    return {
        "http_status": response.status_code,
        "url": str(response.request.url),
        "body": response.text[:500],
    }


def _read[T](parse: Callable[[bytes], T], data: bytes) -> T:
    try:
        return parse(data)
    except XmlError as error:
        raise ScannerError(ErrorCode.PROTOCOL_ERROR, str(error)) from error


async def _typed(send: Callable[[], Awaitable[httpx.Response]]) -> httpx.Response:
    try:
        return await send()
    except (httpx.ConnectError, httpx.ConnectTimeout) as error:
        raise ScannerError(ErrorCode.UNREACHABLE, "the device does not answer") from error
    except (httpx.TimeoutException, TimeoutError) as error:
        raise ScannerError(ErrorCode.TIMEOUT, "the device did not answer in time") from error
    except (httpx.HTTPError, httpx.InvalidURL) as error:
        raise ScannerError(
            ErrorCode.PROTOCOL_ERROR, f"the connection failed: {type(error).__name__} {error}"
        ) from error
