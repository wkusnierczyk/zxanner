"""How the command prints: text for people, or JSON with `--json`."""

from __future__ import annotations

import json
from collections.abc import Iterable
from enum import IntEnum
from typing import Any

import typer
from pydantic import BaseModel
from zxanner_core.color.profile import ProfileReport
from zxanner_core.preset import Preset, Resolved, Unresolvable
from zxanner_core.records import Document
from zxanner_core.stages import StageReport
from zxanner_device.backend import DeviceDescriptor, DeviceStatus, ScanRequest
from zxanner_device.capabilities import Capabilities, DiscreteResolutions, Resolution, Resolutions
from zxanner_device.options import BoolOption, ChoiceOption, Option
from zxanner_device.validate import Problem


class Exit(IntEnum):
    """Exit codes. 2 is the command line parser's, for a wrong option."""

    OK = 0
    IMPOSSIBLE = 1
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


def print_error(code: str, detail: str) -> None:
    typer.secho(f"{code}: {detail}", fg="red", err=True)


class Refused(Exception):
    """A preset that this device cannot do."""

    def __init__(self, answer: Unresolvable) -> None:
        super().__init__(answer.preset)
        self.answer = answer


def describe_request(request: ScanRequest) -> str:
    bits = f" {request.bits}-bit" if request.bits else ""
    return (
        f"{request.source}, {request.color.value}{bits}, {request.resolution} dpi, {request.format}"
    )


def print_refusal(answer: Unresolvable) -> None:
    message = f"{answer.code.value}: {answer.preset} cannot be done on this device"
    typer.secho(message, fg="red", err=True)
    for reason in answer.reasons:
        typer.echo(f"  {reason}", err=True)
    print_problems(answer.problems)
    typer.echo(f"  closest: {describe_request(answer.closest)}", err=True)


def print_resolved(answer: Resolved) -> None:
    typer.echo(f"{answer.workflow}: {describe_request(answer.request)}")
    for reason in answer.reasons:
        typer.echo(f"  {reason}")


def print_preset(preset: Preset) -> None:
    intent, wish = preset.intent, preset.intent.resolution
    recipe = preset.recipe if isinstance(preset.recipe, str) else "its own"
    typer.echo(f"{preset.name}@{preset.version}: {preset.description}")
    typer.echo(f"  from {', then '.join(intent.source)}; both sides: {intent.duplex}")
    typer.echo(
        f"  {intent.color.value}, {wish.target} dpi ({wish.tolerance[0]} to {wish.tolerance[1]})"
    )
    typer.echo(f"  format: {intent.format}; recipe: {recipe}; output: {preset.output.format}")


def print_profile(report: ProfileReport) -> None:
    typer.echo(f"{report.source}, made {report.made:%Y-%m-%d}")
    typer.echo(
        f"  mean difference (CIEDE2000): {report.before_mean:.2f} before, {report.after_mean:.2f} after"
    )
    typer.echo(f"  on colours it has not seen: {report.held_out_mean:.2f}")


def print_document(document: Document) -> None:
    typer.echo(f"{document.id}  {document.name or '(no name)'}")
    if document.duplex:
        duplex = document.duplex
        typer.echo(f"  waiting: {len(duplex.fronts)} front(s), {len(duplex.backs)} back(s)")
    for number, page in enumerate(document.pages, 1):
        notes = [f"turned {page.rotate}"] * bool(page.rotate) + ["looks blank"] * page.blank
        typer.echo(f"  {number}. {page.page}{' (' + ', '.join(notes) + ')' if notes else ''}")


def print_reports(reports: Iterable[StageReport]) -> None:
    for report in reports:
        code = f" ({report.code})" if report.code else ""
        details = ", ".join(f"{k} {v}" for k, v in report.details.items())
        typer.echo(f"  {report.stage}: {report.outcome.value}{code} {details}".rstrip(), err=True)


def _plain(value: Any) -> str:
    if isinstance(value, Resolution):
        return f"{value} dpi"
    if isinstance(value, BaseModel):  # a region
        fields = value.model_dump()
        return ",".join(f"{fields[k]:g}" for k in ("x", "y", "width", "height"))
    return str(value)
