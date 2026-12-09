"""How the command prints: text for people, or JSON with `--json`."""

from __future__ import annotations

import json
from collections.abc import Iterable
from enum import IntEnum
from typing import Any

import typer
from pydantic import BaseModel
from zxanner_device.backend import DeviceDescriptor, DeviceStatus
from zxanner_device.capabilities import Capabilities, DiscreteResolutions, Resolution, Resolutions
from zxanner_device.errors import ScannerError
from zxanner_device.options import BoolOption, ChoiceOption, Option
from zxanner_device.validate import Problem


class Exit(IntEnum):
    """Exit codes. 2 is the command line parser's, for a wrong option."""

    OK = 0
    REJECTED = 3
    DEVICE = 4
    INTERRUPTED = 130


def emit_json(value: Any) -> None:
    def plain(item: Any) -> Any:
        if isinstance(item, BaseModel):
            return item.model_dump(mode="json")
        raise TypeError(type(item).__name__)

    typer.echo(json.dumps(value, default=plain, indent=2, ensure_ascii=False))


def print_devices(devices: Iterable[DeviceDescriptor]) -> None:
    for device in devices:
        typer.echo(f"{device.id}\n  {device.make} {device.model}, {device.address}")


def print_status(status: DeviceStatus) -> None:
    feeder = f", feeder {status.feeder.value}" if status.feeder else ""
    typer.echo(f"{status.state.value}{feeder}, {status.active_jobs} job(s) running")


def print_capabilities(caps: Capabilities) -> None:
    typer.echo(f"{caps.make} {caps.model} ({caps.backend})")
    for source in caps.sources:
        size = f"{source.maximum.width:.1f} x {source.maximum.height:.1f} mm"
        typer.echo(f"\n{source.name}: up to {size}")
        for profile in source.profiles:
            colors = ", ".join(f"{c.mode.value} {c.bits}-bit" for c in profile.colors)
            formats = ", ".join(f.mime for f in profile.formats)
            typer.echo(f"  {colors}\n    {_resolutions(profile.resolutions)} dpi\n    {formats}")
        for option in source.adjustments:
            typer.echo(f"  {describe_option(option)}")
        if not source.lossless_available:
            typer.echo("  no format certain to be lossless")
    if caps.extras:
        typer.echo("\nextras")
        for option in caps.extras:
            typer.echo(f"  {describe_option(option)}")


def describe_option(option: Option) -> str:
    match option:
        case BoolOption():
            return f"{option.name}: true or false"
        case ChoiceOption():
            return f"{option.name}: {', '.join(option.choices)}"
        case _:
            return f"{option.name}: {option.minimum:g} to {option.maximum:g}"


def _resolutions(found: Resolutions) -> str:
    if isinstance(found, DiscreteResolutions):
        return ", ".join(str(r) for r in found.values)
    if found.x == found.y:
        return f"{found.x.minimum} to {found.x.maximum} in steps of {found.x.step}"
    return f"{found.x.minimum} to {found.x.maximum} across, {found.y.minimum} to {found.y.maximum} down"


def print_problems(problems: Iterable[Problem]) -> None:
    for problem in problems:
        typer.secho(f"{problem.code.value}: {problem.detail}", fg="red", err=True)
        if problem.supported:
            nearest = ", ".join(_plain(v) for v in problem.supported)
            typer.echo(f"  {problem.field}: nearest supported: {nearest}", err=True)


def print_error(error: ScannerError) -> None:
    typer.secho(f"{error.code.value}: {error.detail}", fg="red", err=True)


def _plain(value: Any) -> str:
    if isinstance(value, Resolution):
        return f"{value} dpi"
    if isinstance(value, BaseModel):  # a region
        fields = value.model_dump()
        return ",".join(f"{fields[k]:g}" for k in ("x", "y", "width", "height"))
    return str(value)
