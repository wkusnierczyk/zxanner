"""`zx`: scan from the command line."""

from __future__ import annotations

import asyncio
import logging
import re
import sys
from collections.abc import Coroutine
from contextlib import aclosing
from datetime import datetime
from pathlib import Path
from typing import Annotated, Any

import typer
from zxanner_device.backend import DeliveredPage, ScanRequest
from zxanner_device.capabilities import ColorMode, Region, Resolution
from zxanner_device.errors import ScannerError
from zxanner_device.manager import DeviceManager
from zxanner_device.options import OptionValue
from zxanner_device.suggest import suggest
from zxanner_device.validate import RequestRejected, require

from zxanner_cli import __version__
from zxanner_cli.output import (
    Exit,
    emit_json,
    print_capabilities,
    print_devices,
    print_error,
    print_problems,
    print_status,
)

app = typer.Typer(
    name="zx",
    help="Scan with any supported scanner.",
    no_args_is_help=True,
    pretty_exceptions_enable=False,
    epilog="Exit codes: 0 done, 2 wrong usage, 3 the device does not support the request, "
    "4 the device failed, 130 interrupted.",
)

SUFFIXES = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/tiff": ".tif",
    "image/bmp": ".bmp",
    "application/pdf": ".pdf",
}
FORMATS = {"jpeg": "image/jpeg", "jpg": "image/jpeg", "png": "image/png", "tiff": "image/tiff"}
FORMATS |= {"tif": "image/tiff", "bmp": "image/bmp", "pdf": "application/pdf"}

Json = Annotated[bool, typer.Option("--json", help="Print JSON.")]
Timeout = Annotated[float, typer.Option("--timeout", help="Seconds to look for devices.")]
Device = Annotated[
    str, typer.Argument(help="An id or the start of one, an address, or part of the name.")
]


@app.callback(invoke_without_command=True)
def root(
    version: Annotated[bool, typer.Option("--version", help="Print the version.")] = False,
    verbose: Annotated[bool, typer.Option("--verbose", "-v", help="Log what happens.")] = False,
) -> None:
    logging.basicConfig(level=logging.INFO if verbose else logging.ERROR)
    if version:
        typer.echo(__version__)
        raise typer.Exit


@app.command()
def devices(
    host: Annotated[list[str] | None, typer.Option("--host", help="Also try this address.")] = None,
    timeout: Timeout = 3,
    json: Json = False,
) -> None:
    """List the scanners that can be found."""

    async def run() -> None:
        async with DeviceManager.installed() as manager:
            for address in host or []:
                await manager.connect(address)
            await manager.discover(timeout)
            found = list(manager.devices.values())
            for name, problem in manager.problems.items():
                typer.secho(f"{name}: {problem}", fg="yellow", err=True)
            if json:
                emit_json(found)
            elif found:
                print_devices(found)
            else:
                typer.echo("No scanner found. Give its address with --host to try it directly.")

    _run(run())


@app.command()
def caps(device: Device, timeout: Timeout = 3, json: Json = False) -> None:
    """Show everything a scanner declares."""

    async def run() -> None:
        async with DeviceManager.installed() as manager:
            found = await manager.resolve(device, timeout)
            capabilities = await manager.capabilities(found.id)
            emit_json(capabilities) if json else print_capabilities(capabilities)

    _run(run())


@app.command()
def status(device: Device, timeout: Timeout = 3, json: Json = False) -> None:
    """Show what a scanner is doing."""

    async def run() -> None:
        async with DeviceManager.installed() as manager:
            found = await manager.resolve(device, timeout)
            current = await manager.status(found.id)
            emit_json(current) if json else print_status(current)

    _run(run())


def parse_resolution(text: str) -> Resolution:
    match = re.fullmatch(r"(\d+)(?:x(\d+))?", text)
    if not match or not int(match[1]) or match[2] == "0":
        raise typer.BadParameter(f"{text!r} is no resolution: write 300 or 300x600")
    return Resolution(x=int(match[1]), y=int(match[2] or match[1]))


def parse_region(text: str) -> Region:
    try:
        x, y, width, height = (float(part) for part in text.split(","))
        return Region(x=x, y=y, width=width, height=height)
    except ValueError:
        raise typer.BadParameter(f"{text!r} is no region: write x,y,width,height in mm") from None


def parse_setting(text: str) -> tuple[str, OptionValue]:
    name, separator, value = text.partition("=")
    if not name or not separator:
        raise typer.BadParameter(f"{text!r} is no setting: write name=value")
    if value.lower() in ("true", "false"):
        return name, value.lower() == "true"
    for number in (int, float):
        try:
            return name, number(value)
        except ValueError:
            continue
    return name, value


@app.command()
def scan(
    device: Device,
    source: Annotated[str | None, typer.Option(help="Such as flatbed or feeder.")] = None,
    color: Annotated[ColorMode | None, typer.Option(help="Colour mode.")] = None,
    resolution: Annotated[str | None, typer.Option(help="In dpi: 300, or 300x600.")] = None,
    format: Annotated[str | None, typer.Option(help="jpeg, png, tiff, pdf or a MIME type.")] = None,
    region: Annotated[
        list[str] | None, typer.Option(help="x,y,width,height in mm. May be repeated.")
    ] = None,
    setting: Annotated[
        list[str] | None,
        typer.Option("--set", help="name=value for an adjustment or extra. May be repeated."),
    ] = None,
    out: Annotated[Path, typer.Option(help="The directory to write to.")] = Path(),
    timeout: Timeout = 3,
    json: Json = False,
) -> None:
    """Scan, and write the pages exactly as the scanner delivers them.

    What is left out is chosen from what the scanner declares.
    """
    wanted = parse_resolution(resolution) if resolution else None
    regions = tuple(parse_region(text) for text in region or [])
    settings = dict(parse_setting(text) for text in setting or [])
    mime = FORMATS.get(format.lower(), format) if format else None

    async def run() -> None:
        async with DeviceManager.installed() as manager:
            found = await manager.resolve(device, timeout)
            capabilities = await manager.capabilities(found.id)
            base = suggest(capabilities, source=source, color=color, resolution=wanted, format=mime)
            request = base.model_copy(
                update={
                    "regions": regions,
                    "adjustments": {k: v for k, v in settings.items() if "." not in k},
                    "extras": {k: v for k, v in settings.items() if "." in k},
                }
            )
            validated = require(request, capabilities)
            if not json:
                typer.echo(_summary(validated.request), err=True)
            job = await manager.start(found.id, validated)
            if job.quirks and not json:
                typer.echo(f"quirks applied: {', '.join(job.quirks)}", err=True)
            out.mkdir(parents=True, exist_ok=True)
            stem = datetime.now().strftime("scan-%Y%m%d-%H%M%S")
            written: list[dict[str, Any]] = []
            failure: ScannerError | None = None
            async with aclosing(manager.pages(job)) as pages:
                try:
                    async for page in pages:
                        path = _write(out, stem, page)
                        details = page.model_dump(mode="json", exclude={"data"})
                        written.append({"file": str(path), **details})
                        if not json:
                            typer.echo(path)
                            for warning in page.warnings:
                                message = f"  {warning.code}: {warning.detail}"
                                typer.secho(message, fg="yellow", err=True)
                except ScannerError as error:
                    # The pages that came before it are kept, and are part of the answer.
                    failure = error
            if json:
                problem = {"code": failure.code, "detail": failure.detail} if failure else None
                emit_json(
                    {
                        "device": found.id,
                        "request": validated.request,
                        "quirks": job.quirks,
                        "pages": written,
                        "error": problem,
                    }
                )
            if failure:
                raise failure

    _run(run(), quiet=json)


def _summary(request: ScanRequest) -> str:
    return (
        f"{request.source}, {request.color.value} {request.bits}-bit, "
        f"{request.resolution} dpi, {request.format}"
    )


def _write(folder: Path, stem: str, page: DeliveredPage) -> Path:
    suffix = SUFFIXES.get(page.mime, ".bin")
    path = folder / f"{stem}-{page.number:03}{suffix}"
    attempt = 1
    while True:
        try:
            with path.open("xb") as file:  # never over an existing file
                file.write(page.data)
            return path
        except FileExistsError:
            attempt += 1
            path = folder / f"{stem}-{page.number:03}-{attempt}{suffix}"


def _run(action: Coroutine[Any, Any, None], *, quiet: bool = False) -> None:
    """Runs a command and turns its typed failures into messages and exit codes."""
    try:
        asyncio.run(action)
    except RequestRejected as rejected:
        if quiet:
            emit_json({"rejected": rejected.problems})
        else:
            print_problems(rejected.problems)
        raise typer.Exit(Exit.REJECTED) from None
    except ScannerError as error:
        print_error(error)
        raise typer.Exit(Exit.DEVICE) from None
    except KeyboardInterrupt:
        # `asyncio.run` has cancelled the command by now, which deletes the job on the device.
        typer.secho("interrupted; the job was cancelled", fg="yellow", err=True)
        raise typer.Exit(Exit.INTERRUPTED) from None


def main() -> None:
    sys.exit(app())
