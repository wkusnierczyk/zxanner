"""Devices and what they can do."""

from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel, Field
from zxanner_core.color.profile import ProfileReport, delete_profile, profiles
from zxanner_core.workflows import WorkflowInfo, preview_request, workflows
from zxanner_device.backend import DeviceDescriptor, DeviceStatus, ScanRequest
from zxanner_device.capabilities import Capabilities, ColorMode, Resolution
from zxanner_device.suggest import suggest
from zxanner_device.validate import Problem, Rejected, validate

from zxanner_service.state import Shared

router = APIRouter(tags=["devices"])


class BackendInfo(BaseModel):
    name: str
    available: bool
    detail: str = ""


class DeviceInfo(BaseModel):
    device: DeviceDescriptor
    #: Reached since the service started. One that is not is tried again when it is used.
    connected: bool


class DeviceList(BaseModel):
    devices: list[DeviceInfo]
    #: What went wrong while looking, by backend or address.
    problems: dict[str, str]


class Discover(BaseModel):
    timeout: float = Field(default=3, gt=0, le=30, description="Seconds")


class Connect(BaseModel):
    address: str = Field(min_length=1, max_length=500)
    backend: str | None = None


class Wishes(BaseModel):
    """What is already decided about a scan. The rest is chosen to fit it."""

    source: str | None = None
    color: ColorMode | None = None
    resolution: Resolution | None = None
    format: str | None = None


class Validation(BaseModel):
    #: The request with nothing left implicit, when the device can do it.
    request: ScanRequest | None = None
    problems: list[Problem] = []


@router.get("/backends")
async def list_backends(state: Shared) -> list[BackendInfo]:
    manager = state.app.manager
    found = [BackendInfo(name=name, available=True) for name in manager.backends]
    for name, problem in manager.problems.items():
        if name not in manager.backends and problem.code == "backend_missing":
            found.append(BackendInfo(name=name, available=False, detail=problem.detail))
    return found


@router.get("/devices")
async def list_devices(state: Shared) -> DeviceList:
    """Devices found, connected to, or known from before."""
    return _devices(state)


@router.post("/devices/discover")
async def discover(body: Discover, state: Shared) -> DeviceList:
    """Looks for devices on the network."""
    await state.app.discover(body.timeout)
    await remember(state)
    return _devices(state)


@router.post("/devices/connect")
async def connect(body: Connect, state: Shared) -> DeviceDescriptor:
    """Reaches a device at an address, and keeps it."""
    device = await state.app.manager.connect(body.address, body.backend)
    await remember(state)
    return device


@router.get("/devices/{id}/capabilities")
async def capabilities(id: str, state: Shared) -> Capabilities:
    return await _capabilities(state, id)


@router.get("/devices/{id}/status")
async def status(id: str, state: Shared) -> DeviceStatus:
    device = await state.app.ensure(id)
    return await state.app.manager.status(device.id)


@router.get("/devices/{id}/workflows")
async def device_workflows(id: str, state: Shared) -> list[WorkflowInfo]:
    """Every workflow, with what is missing for those the device does not allow."""
    return workflows(await _capabilities(state, id))


@router.post("/devices/{id}/suggest")
async def suggest_request(id: str, body: Wishes, state: Shared) -> ScanRequest:
    """A request that keeps what is given and fills in the rest from what the device declares."""
    return suggest(
        await _capabilities(state, id),
        source=body.source,
        color=body.color,
        resolution=body.resolution,
        format=body.format,
    )


@router.get("/devices/{id}/preview")
async def suggest_preview(id: str, state: Shared) -> ScanRequest | None:
    """The request for a preview of the glass, or null on a device without a flatbed."""
    return preview_request(await _capabilities(state, id))


@router.post("/devices/{id}/validate")
async def validate_request(id: str, body: ScanRequest, state: Shared) -> Validation:
    """Whether the device can do a request, without sending it."""
    result = validate(body, await _capabilities(state, id))
    if isinstance(result, Rejected):
        return Validation(problems=list(result.problems))
    return Validation(request=result.request)


@router.get("/devices/{id}/profiles", tags=["colour"])
async def list_profiles(id: str, state: Shared) -> list[ProfileReport]:
    """The device's colour profiles, one for each source that has one, and how good they are."""
    return profiles(state.app.storage, id)


@router.delete("/devices/{id}/profiles/{source}", status_code=204, tags=["colour"])
async def remove_profile(id: str, source: str, state: Shared) -> None:
    """Removes a profile. Its measurements stay on record."""
    delete_profile(state.app.storage, id, source)


async def _capabilities(state: Shared, id: str) -> Capabilities:
    device = await state.app.ensure(id)
    return await state.app.manager.capabilities(device.id)


async def remember(state: Shared) -> None:
    """Keeps connected devices on record, so that they are there after a restart."""
    stored = {device.id: device for device in state.app.storage.devices()}
    for device in list(state.app.manager.devices.values()):
        if stored.get(device.id) != device:
            found = await state.app.manager.capabilities(device.id)
            state.app.storage.store_device(device, found)


def _devices(state: Shared) -> DeviceList:
    connected = state.app.manager.devices
    known = {device.id: device for device in state.app.storage.devices()} | connected
    return DeviceList(
        devices=[
            DeviceInfo(device=device, connected=id in connected)
            for id, device in sorted(known.items())
        ],
        problems={name: str(error) for name, error in state.app.manager.problems.items()},
    )
