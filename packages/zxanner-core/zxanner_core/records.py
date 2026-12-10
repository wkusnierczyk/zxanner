"""What is kept about scans: pages, jobs and documents."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import Field
from zxanner_device.backend import DeviceDescriptor, DeviceId, PageWarning, ScanRequest
from zxanner_device.capabilities import Capabilities, Model
from zxanner_device.errors import ErrorCode

from zxanner_core.recipe import RecipeChoice


def now() -> datetime:
    return datetime.now(UTC)


class JobState(StrEnum):
    """The life of a job. Every way it can end has a state of its own."""

    REQUESTED = "requested"
    VALIDATED = "validated"
    SUBMITTED = "submitted"
    RECEIVING = "receiving"

    COMPLETED = "completed"
    REJECTED = "rejected"
    BUSY = "busy"
    FEEDER_EMPTY = "feeder_empty"
    JAM = "jam"
    COVER_OPEN = "cover_open"
    CANCELLED = "cancelled"
    CANCELLED_BY_CLIENT = "cancelled_by_client"
    TIMEOUT = "timeout"
    UNREACHABLE = "unreachable"
    DEVICE_ERROR = "device_error"
    INTERRUPTED = "interrupted"

    @property
    def terminal(self) -> bool:
        return self not in _RUNNING

    @property
    def resumable(self) -> bool:
        """Ended by the paper rather than the device: put it right and the batch can go on."""
        return self in (JobState.FEEDER_EMPTY, JobState.JAM, JobState.COVER_OPEN)

    @classmethod
    def after(cls, code: ErrorCode) -> JobState:
        try:
            return cls(code.value)
        except ValueError:  # a protocol error or an unknown device
            return cls.DEVICE_ERROR


_RUNNING = frozenset(
    {JobState.REQUESTED, JobState.VALIDATED, JobState.SUBMITTED, JobState.RECEIVING}
)


class PageRecord(Model):
    """A master: one page as the device delivered it, and everything about how it came to be."""

    id: str
    file: str
    sha256: str
    bytes: int
    mime: str
    number: int
    width: int | None = None
    height: int | None = None
    channels: int | None = None
    bits: int | None = None
    #: Whether the format it was delivered in is certain to have lost nothing.
    lossless: bool | None = None
    received: datetime
    job: str
    device: DeviceDescriptor
    request: ScanRequest
    capabilities: Capabilities
    quirks: tuple[str, ...] = ()
    warnings: tuple[PageWarning, ...] = ()


class JobRecord(Model):
    id: str
    device: DeviceId
    request: ScanRequest | None = None
    preset: str | None = None
    workflow: str = "scan"
    state: JobState = JobState.REQUESTED
    detail: str = ""
    #: What the device itself said when the job failed, as its protocol has it: for eSCL the HTTP status,
    #: the address and the beginning of the answer.
    backend_detail: dict[str, Any] = Field(default_factory=dict)
    pages: tuple[str, ...] = ()
    document: str | None = None
    quirks: tuple[str, ...] = ()
    created: datetime = Field(default_factory=now)
    modified: datetime = Field(default_factory=now)


class DocumentPage(Model):
    """A page's place in a document. Taking it out leaves the master where it is."""

    page: str
    rotate: Literal[0, 90, 180, 270] = 0
    recipe: RecipeChoice = None
    #: Looked empty when it arrived. It stays until a person takes it out.
    blank: bool = False


class Duplex(Model):
    """A two-sided stack scanned one side at a time, until both sides are put together."""

    side: Literal["fronts", "backs"] = "fronts"
    fronts: tuple[DocumentPage, ...] = ()
    backs: tuple[DocumentPage, ...] = ()
    #: Turning a stack over puts the last sheet first.
    reversed: bool = True


class Document(Model):
    id: str
    name: str = ""
    pages: tuple[DocumentPage, ...] = ()
    #: For every page that has none of its own.
    recipe: RecipeChoice = None
    preset: str | None = None
    duplex: Duplex | None = None
    created: datetime = Field(default_factory=now)
    modified: datetime = Field(default_factory=now)
    #: Goes up with each change, so that two editors do not overwrite each other unseen.
    revision: int = 1
