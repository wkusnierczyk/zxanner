"""The contract between scanner backends and everything above them."""

from __future__ import annotations

import hashlib
import re
from collections.abc import AsyncGenerator
from enum import StrEnum
from typing import TYPE_CHECKING, Annotated, Any, ClassVar, Protocol, runtime_checkable

from pydantic import Field, computed_field, model_validator

from zxanner_device.capabilities import Capabilities, ColorMode, Model, Region, Resolution
from zxanner_device.options import OptionValue

if TYPE_CHECKING:
    from zxanner_device.validate import ValidatedRequest

#: Identifies one physical device through one backend. Safe as a file name and in a URL.
type DeviceId = Annotated[str, Field(pattern=r"^[a-z0-9]+(-[a-z0-9]+)*$", max_length=200)]


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "unknown"


class DeviceDescriptor(Model):
    """Who a device is.

    The identifier is built from the backend, make, model and the serial number or UUID. Firmware is
    left out on purpose: an update must not orphan the profiles and measurements stored for the device.
    """

    backend: str = Field(min_length=1)
    make: str
    model: str
    firmware: str = ""
    serial: str = ""
    uuid: str = ""
    address: str = ""
    name: str = ""

    @model_validator(mode="before")
    @classmethod
    def _without_its_id(cls, data: Any) -> Any:
        """The id is derived, so one that was written out is not read back but worked out again."""
        return {k: v for k, v in data.items() if k != "id"} if isinstance(data, dict) else data

    @computed_field  # type: ignore[prop-decorator]
    @property
    def id(self) -> DeviceId:
        unique = self.uuid.lower().removeprefix("urn:uuid:") or self.serial or self.address
        digest = hashlib.sha256(unique.encode()).hexdigest()[:10]
        return "-".join((slug(self.backend), self.key.replace("/", "-"), digest))

    @property
    def key(self) -> str:
        """`<make>/<model>`, the key of data that holds for every unit of a model."""
        make, model = slug(self.make), slug(self.model)
        return f"{make}/{model.removeprefix(make + '-')}"


class DeviceState(StrEnum):
    IDLE = "idle"
    PROCESSING = "processing"
    STOPPED = "stopped"
    UNREACHABLE = "unreachable"
    UNKNOWN = "unknown"


class FeederState(StrEnum):
    LOADED = "loaded"
    EMPTY = "empty"
    JAM = "jam"
    COVER_OPEN = "cover_open"
    UNKNOWN = "unknown"


class DeviceStatus(Model):
    state: DeviceState
    feeder: FeederState | None = None
    active_jobs: int = 0
    detail: str = ""


class ScanRequest(Model):
    """What is asked of a device, in neutral terms. `regions` empty means the source's full area."""

    source: str
    color: ColorMode
    bits: int | None = None
    resolution: Resolution
    format: str
    regions: tuple[Region, ...] = Field(default=(), max_length=32)
    adjustments: dict[str, OptionValue] = Field(default_factory=dict)
    extras: dict[str, OptionValue] = Field(default_factory=dict)


class JobHandle(Model):
    """A job a device has accepted. `reference` is the backend's own, opaque to everyone else."""

    id: str
    device: DeviceId
    backend: str
    request: ScanRequest
    reference: str = ""
    quirks: tuple[str, ...] = ()


class PageWarning(Model):
    """A difference between what was requested and what was delivered."""

    code: str
    detail: str
    requested: Any = None
    delivered: Any = None


class DeliveredPage(Model):
    """One page exactly as the device sent it."""

    number: int = Field(ge=1)
    mime: str
    data: bytes = Field(repr=False)
    width: int | None = None
    height: int | None = None
    channels: int | None = None
    bits: int | None = None
    warnings: tuple[PageWarning, ...] = ()


@runtime_checkable
class ScannerBackend(Protocol):
    """What a backend implements. Every failure is a `ScannerError`.

    A backend knows the devices it has discovered or connected to; any other `DeviceId` is
    `device_unknown`.
    """

    name: ClassVar[str]

    async def discover(self, timeout: float) -> list[DeviceDescriptor]: ...

    async def connect(self, address: str) -> DeviceDescriptor:
        """Reaches a device at an address the user gave, without discovery."""
        ...

    async def capabilities(self, device: DeviceId) -> Capabilities: ...

    async def status(self, device: DeviceId) -> DeviceStatus: ...

    async def start(self, device: DeviceId, request: ValidatedRequest) -> JobHandle: ...

    def pages(self, job: JobHandle) -> AsyncGenerator[DeliveredPage]:
        """The job's pages as they arrive. Ends when the device has no more.

        Closing it early deletes the job on the device, so a caller that may leave the loop before
        its end wraps it in `contextlib.aclosing`.
        """
        ...

    async def cancel(self, job: JobHandle) -> None: ...

    async def close(self) -> None: ...
