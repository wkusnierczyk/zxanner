"""One shape for everything that goes wrong."""

from __future__ import annotations

from http import HTTPStatus
from typing import Any, Final, Literal

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.exceptions import HTTPException
from zxanner_core.preset import PresetError, Unresolvable
from zxanner_core.raster import Undecodable
from zxanner_core.recipe import RecipeError
from zxanner_core.storage import Conflict, NotFound, StorageError, Unusable
from zxanner_core.workflows import DuplexCountMismatch
from zxanner_device.backend import ScanRequest
from zxanner_device.errors import ErrorCode, ScannerError
from zxanner_device.validate import Problem, RequestRejected

Kind = Literal["rejected", "device", "not_found", "conflict", "invalid", "impossible", "internal"]


class ErrorEnvelope(BaseModel):
    """`code` is stable and typed; `detail` is for people."""

    kind: Kind
    code: str
    detail: str
    field: str | None = None
    requested: Any = None
    supported: list[Any] | None = None
    #: Every problem of a rejected request. The fields above repeat the first.
    problems: list[Problem] | None = None
    #: Why a preset cannot be resolved, and the closest the device can do.
    reasons: list[str] | None = None
    closest: ScanRequest | None = None
    #: With `busy`: the place in the queue the job would have had, 1 being next.
    queue_position: int | None = None
    #: With `duplex_count_mismatch`.
    fronts: int | None = None
    backs: int | None = None


class Busy(Exception):
    def __init__(self, position: int) -> None:
        super().__init__(f"the device is busy; the job would be number {position} in the queue")
        self.position = position


class PresetRefused(Exception):
    def __init__(self, answer: Unresolvable) -> None:
        super().__init__(answer.preset)
        self.answer = answer


DEVICE_STATUS: Final = {
    ErrorCode.DEVICE_UNKNOWN: HTTPStatus.NOT_FOUND,
    ErrorCode.BACKEND_MISSING: HTTPStatus.NOT_FOUND,
    ErrorCode.BUSY: HTTPStatus.CONFLICT,
    ErrorCode.UNREACHABLE: HTTPStatus.SERVICE_UNAVAILABLE,
    ErrorCode.TIMEOUT: HTTPStatus.GATEWAY_TIMEOUT,
}
#: For the OpenAPI schema: any failure has this body.
RESPONSES: Final[dict[int | str, dict[str, Any]]] = {
    "4XX": {"model": ErrorEnvelope, "description": "Refused"},
    "5XX": {"model": ErrorEnvelope, "description": "The device or the service failed"},
}


def describe(error: Exception) -> tuple[int, ErrorEnvelope]:
    match error:
        case RequestRejected():
            return HTTPStatus.UNPROCESSABLE_ENTITY, _rejection(list(error.problems))
        case PresetRefused():
            answer = error.answer
            envelope = ErrorEnvelope(
                kind="rejected",
                code=answer.code.value,
                detail=f"{answer.preset} cannot be done on this device",
                field="preset",
                requested=answer.preset,
                reasons=list(answer.reasons),
                closest=answer.closest,
                problems=list(answer.problems),
            )
            return HTTPStatus.UNPROCESSABLE_ENTITY, envelope
        case Busy():
            envelope = ErrorEnvelope(
                kind="device", code="busy", detail=str(error), queue_position=error.position
            )
            return HTTPStatus.CONFLICT, envelope
        case ScannerError():
            status = DEVICE_STATUS.get(error.code, HTTPStatus.BAD_GATEWAY)
            kind: Kind = "not_found" if status is HTTPStatus.NOT_FOUND else "device"
            return status, ErrorEnvelope(kind=kind, code=error.code.value, detail=error.detail)
        case DuplexCountMismatch():
            envelope = ErrorEnvelope(
                kind="conflict",
                code=error.code,
                detail=str(error),
                fronts=error.fronts,
                backs=error.backs,
            )
            return HTTPStatus.CONFLICT, envelope
        case Unusable():
            detail = str(error)
            envelope = ErrorEnvelope(kind="internal", code=error.code, detail=detail)
            return HTTPStatus.SERVICE_UNAVAILABLE, envelope
        case NotFound():
            return _coded(HTTPStatus.NOT_FOUND, "not_found", error)
        case Conflict():
            return _coded(HTTPStatus.CONFLICT, "conflict", error)
        case StorageError() | RecipeError() | PresetError() | Undecodable():
            if error.code.endswith("_not_found"):
                return _coded(HTTPStatus.NOT_FOUND, "not_found", error)
            return _coded(HTTPStatus.CONFLICT, "impossible", error)
        case RequestValidationError():
            return HTTPStatus.UNPROCESSABLE_ENTITY, _invalid(error)
        case HTTPException():
            status = HTTPStatus(error.status_code)
            kind = "not_found" if status is HTTPStatus.NOT_FOUND else "invalid"
            code = status.phrase.lower().replace(" ", "_")
            return status, ErrorEnvelope(kind=kind, code=code, detail=str(error.detail))
        case _:
            detail = "something went wrong in the service; its log says what"
            envelope = ErrorEnvelope(kind="internal", code="internal_error", detail=detail)
            return HTTPStatus.INTERNAL_SERVER_ERROR, envelope


def _coded(
    status: HTTPStatus, kind: Kind, error: StorageError | RecipeError | PresetError | Undecodable
) -> tuple[int, ErrorEnvelope]:
    return status, ErrorEnvelope(kind=kind, code=error.code, detail=str(error))


def _rejection(problems: list[Problem]) -> ErrorEnvelope:
    first = problems[0]
    return ErrorEnvelope(
        kind="rejected",
        code=first.code.value,
        detail=first.detail,
        field=first.field,
        requested=first.requested,
        supported=list(first.supported),
        problems=problems,
    )


def _invalid(error: RequestValidationError) -> ErrorEnvelope:
    first = error.errors()[0]
    where = ".".join(str(part) for part in first["loc"] if part != "body")
    return ErrorEnvelope(
        kind="invalid", code="invalid_request", detail=first["msg"], field=where or None
    )


def install(app: FastAPI) -> None:
    async def handle(request: Request, error: Exception) -> JSONResponse:
        status, envelope = describe(error)
        return JSONResponse(envelope.model_dump(mode="json", exclude_none=True), status)

    for kind in (
        RequestRejected,
        PresetRefused,
        Busy,
        ScannerError,
        StorageError,
        Undecodable,
        RecipeError,
        PresetError,
        RequestValidationError,
        HTTPException,
        Exception,
    ):
        app.add_exception_handler(kind, handle)
