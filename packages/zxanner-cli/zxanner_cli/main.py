"""`zx`: scan from the command line."""

from __future__ import annotations

import asyncio
import logging
import re
import sys
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated

import typer
from zxanner_core import maintenance
from zxanner_core.config import ConfigError, data_folder
from zxanner_core.export import OutputSettings
from zxanner_core.preset import PresetError, PresetOutput, Unresolvable
from zxanner_core.raster import Undecodable
from zxanner_core.recipe import RecipeChoice, RecipeError
from zxanner_core.records import PageRecord
from zxanner_core.storage import Storage, StorageError
from zxanner_device.capabilities import ColorMode, Region, Resolution
from zxanner_device.errors import ScannerError
from zxanner_device.options import OptionValue
from zxanner_device.validate import RequestRejected

from zxanner_cli import __version__
from zxanner_cli.local import LocalSession, Order, Session
from zxanner_cli.output import (
    Exit,
    Refused,
    emit_json,
    print_capabilities,
    print_devices,
    print_document,
    print_error,
    print_preset,
    print_problems,
    print_profile,
    print_refusal,
    print_reports,
    print_resolved,
    print_status,
)
from zxanner_cli.remote import RemoteSession
from zxanner_cli.scanning import Scanning, Wish

app = typer.Typer(
    name="zx",
    help="Scan with any supported scanner.",
    no_args_is_help=True,
    pretty_exceptions_enable=False,
    epilog="Exit codes: 0 done, 1 not found or not possible, 2 wrong usage, 3 the device does not "
    "support the request, 4 the device failed, 130 interrupted.",
)
docs = typer.Typer(no_args_is_help=True, help="Documents that have been scanned.")
presets = typer.Typer(no_args_is_help=True, help="What a scan can be for.")
recipes = typer.Typer(no_args_is_help=True, help="What can be done to a page.")
color = typer.Typer(no_args_is_help=True, help="Colour profiles, one for each source of a scanner.")
upkeep = typer.Typer(no_args_is_help=True, help="Look after the data directory.")
app.add_typer(docs, name="docs")
app.add_typer(presets, name="presets")
app.add_typer(recipes, name="recipes")
app.add_typer(color, name="profile")
app.add_typer(upkeep, name="maintenance")

FORMATS = {"jpeg": "image/jpeg", "jpg": "image/jpeg", "png": "image/png", "tiff": "image/tiff"}
FORMATS |= {"tif": "image/tiff", "bmp": "image/bmp", "pdf": "application/pdf"}

Json = Annotated[bool, typer.Option("--json", help="Print JSON, and ask nothing.")]
Timeout = Annotated[float, typer.Option("--timeout", help="Seconds to look for devices.")]
Device = Annotated[
    str, typer.Argument(help="An id or the start of one, an address, or part of the name.")
]
DocumentId = Annotated[str, typer.Argument(help="A document's id.")]
PresetName = Annotated[str | None, typer.Option("--preset", "-p", help="What the scan is for.")]
RecipeName = Annotated[str | None, typer.Option("--recipe", "-r", help="As name or name@version.")]
Name = Annotated[str, typer.Option("--name", "-n", help="The document's name.")]
ExportTo = Annotated[
    Path | None, typer.Option("--export", "-e", help="Also export the document to this directory.")
]


class _Options:
    data: Path | None = None
    api: str | None = None


def _session() -> Session:
    return RemoteSession(_Options.api) if _Options.api else LocalSession(_Options.data)


@app.callback(invoke_without_command=True)
def root(
    version: Annotated[bool, typer.Option("--version", help="Print the version.")] = False,
    verbose: Annotated[bool, typer.Option("--verbose", "-v", help="Log what happens.")] = False,
    data: Annotated[
        Path | None,
        typer.Option("--data", envvar="ZXANNER_DATA", help="Where scans are kept."),
    ] = None,
    api: Annotated[
        str | None,
        typer.Option(
            "--api",
            envvar="ZXANNER_API",
            help="Ask a service, as http://host:8420, to do the work.",
        ),
    ] = None,
) -> None:
    logging.basicConfig(level=logging.INFO if verbose else logging.ERROR)
    _Options.data = data
    _Options.api = api or None
    if version:
        typer.echo(__version__)
        raise typer.Exit


@app.command()
def serve(
    host: Annotated[
        str | None,
        typer.Option(help="Where to listen; 0.0.0.0 for the whole network. There is no password."),
    ] = None,
    port: Annotated[int | None, typer.Option(help="8420 unless configured.")] = None,
) -> None:
    """Run the service, with its API and web page."""
    from zxanner_service.main import serve as run

    run(_Options.data, host, port)


# Devices


@app.command()
def devices(
    host: Annotated[list[str] | None, typer.Option("--host", help="Also try this address.")] = None,
    timeout: Timeout = 3,
    json: Json = False,
) -> None:
    """List the scanners that can be found."""

    async def run(session: Session) -> None:
        found = await session.devices(host or [], timeout)
        for name, problem in (await session.problems()).items():
            typer.secho(f"{name}: {problem}", fg="yellow", err=True)
        if json:
            emit_json(found)
        elif found:
            print_devices(found)
        else:
            typer.echo("No scanner found. Give its address with --host to try it directly.")

    _run(run)


@app.command()
def caps(device: Device, timeout: Timeout = 3, json: Json = False) -> None:
    """Show everything a scanner declares."""

    async def run(session: Session) -> None:
        found = await session.device(device, timeout)
        capabilities = await session.capabilities(found.id)
        emit_json(capabilities) if json else print_capabilities(capabilities)

    _run(run)


@app.command()
def status(device: Device, timeout: Timeout = 3, json: Json = False) -> None:
    """Show what a scanner is doing."""

    async def run(session: Session) -> None:
        found = await session.device(device, timeout)
        current = await session.status(found.id)
        emit_json(current) if json else print_status(current)

    _run(run)


# Scanning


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


def _wish(
    source: str | None,
    color: ColorMode | None,
    resolution: str | None,
    format: str | None,
    setting: list[str] | None,
    preset: str | None,
    recipe: str | None,
    name: str,
    region: list[str] | None = None,
) -> Wish:
    return Wish(
        source=source,
        color=color,
        resolution=parse_resolution(resolution) if resolution else None,
        format=FORMATS.get(format.lower(), format) if format else None,
        regions=tuple(parse_region(text) for text in region or []),
        settings=dict(parse_setting(text) for text in setting or []),
        preset=preset,
        recipe=recipe,
        name=name,
    )


Source = Annotated[str | None, typer.Option(help="Such as flatbed or feeder.")]
Color = Annotated[ColorMode | None, typer.Option(help="Colour mode.")]
Dpi = Annotated[str | None, typer.Option("--resolution", help="In dpi: 300, or 300x600.")]
Format = Annotated[str | None, typer.Option(help="jpeg, png, tiff, pdf or a MIME type.")]
Setting = Annotated[
    list[str] | None,
    typer.Option("--set", help="name=value for an adjustment or extra. May be repeated."),
]
Out = Annotated[
    Path | None, typer.Option(help="Also write the pages, as delivered, to this directory.")
]


def _someone_there() -> bool:
    return sys.stdin.isatty()


@asynccontextmanager
async def _scanning(
    session: Session, *, json: bool, out: Path | None = None, ask: bool = True
) -> AsyncGenerator[Scanning]:
    scanning = Scanning(session, json=json, interactive=ask and _someone_there(), out=out)
    try:
        yield scanning
    except ScannerError as error:
        if not (json and scanning.jobs):
            raise
        scanning.failed(error)
        print_error(error.code.value, error.detail)
        raise typer.Exit(Exit.DEVICE) from None


def _scan(
    device: str,
    wish: Wish,
    *,
    workflow: str | None,
    out: Path | None,
    export: Path | None,
    timeout: float,
    json: bool,
) -> None:
    async def run(session: Session) -> None:
        found = await session.device(device, timeout)
        async with _scanning(session, json=json, out=out) as scanning:
            document = await scanning.run(found, wish, workflow)
            output = None
            if export is not None:
                preset = await session.preset(wish.preset) if wish.preset else None
                output = preset.output if preset else PresetOutput()
            await scanning.finish(document, output, export)

    _run(run, quiet=json)


@app.command()
def scan(
    device: Device,
    preset: PresetName = None,
    source: Source = None,
    color: Color = None,
    resolution: Dpi = None,
    format: Format = None,
    region: Annotated[
        list[str] | None, typer.Option(help="x,y,width,height in mm. May be repeated.")
    ] = None,
    setting: Setting = None,
    recipe: RecipeName = None,
    name: Name = "",
    out: Out = None,
    export: ExportTo = None,
    timeout: Timeout = 3,
    json: Json = False,
) -> None:
    """Scan into a new document.

    What is left out comes from the preset, or is chosen from what the scanner declares.
    """
    wish = _wish(source, color, resolution, format, setting, preset, recipe, name, region)
    _scan(device, wish, workflow=None, out=out, export=export, timeout=timeout, json=json)


@app.command()
def batch(
    device: Device,
    preset: PresetName = None,
    color: Color = None,
    resolution: Dpi = None,
    format: Format = None,
    setting: Setting = None,
    recipe: RecipeName = None,
    name: Name = "",
    out: Out = None,
    export: ExportTo = None,
    timeout: Timeout = 3,
    json: Json = False,
) -> None:
    """Scan a stack from the feeder, one side of each sheet."""
    wish = _wish("feeder", color, resolution, format, setting, preset, recipe, name)
    _scan(device, wish, workflow="batch", out=out, export=export, timeout=timeout, json=json)


@app.command()
def duplex(
    device: Device,
    resume: Annotated[
        str | None,
        typer.Option(
            "--continue", help="The stack of this document has been turned: scan its backs."
        ),
    ] = None,
    accept: Annotated[
        bool,
        typer.Option("--as-scanned", help="With --continue: accept unequal counts, fronts first."),
    ] = False,
    preset: PresetName = None,
    color: Color = None,
    resolution: Dpi = None,
    format: Format = None,
    setting: Setting = None,
    recipe: RecipeName = None,
    name: Name = "",
    export: ExportTo = None,
    timeout: Timeout = 3,
    json: Json = False,
) -> None:
    """Scan both sides of a stack.

    Uses the scanner's own two-sided feeder if it has one. Otherwise scans the fronts, asks for the stack
    to be turned over, scans the backs and puts them together.
    """

    async def run(session: Session) -> None:
        found = await session.device(device, timeout)
        capabilities = await session.capabilities(found.id)
        native = capabilities.source("feeder_duplex") is not None
        source = "feeder_duplex" if native else "feeder"
        wish = _wish(source, color, resolution, format, setting, preset, recipe, name)
        async with _scanning(session, json=json) as scanning:
            if resume:
                (request, *_), _, _ = await scanning.plan(found, wish)
                await session.turn_over(resume)
                await scanning.batch(found, request, "manual_duplex", resume, preset)
                order: Order = "as_scanned" if accept else "interleave"
                document = await session.finish_duplex(resume, order)
            else:
                way = "duplex" if native else "manual_duplex"
                document = await scanning.run(found, wish, way)
            output = None
            if export is not None and document.duplex is None:
                output = (await session.preset(preset)).output if preset else PresetOutput()
            await scanning.finish(document, output, export)

    _run(run, quiet=json)


@app.command()
def split(
    device: Device,
    resolution: Dpi = None,
    name: Name = "",
    export: ExportTo = None,
    timeout: Timeout = 3,
    json: Json = False,
) -> None:
    """Scan several photos lying on the glass, and make a page of each."""

    async def run(session: Session) -> None:
        found = await session.device(device, timeout)
        wish = _wish("flatbed", None, resolution, None, None, None, None, name)
        async with _scanning(session, json=json, ask=False) as scanning:
            whole = await scanning.run(found, wish, "photo_split")
            document = await session.split(whole.pages[0].page, name)
            output = PresetOutput(format="tiff") if export is not None else None
            await scanning.finish(document, output, export)

    _run(run, quiet=json)


@app.command()
def average(
    device: Device,
    passes: Annotated[int, typer.Option(min=2, max=16, help="How many times to scan.")] = 4,
    color: Color = None,
    resolution: Dpi = None,
    region: Annotated[
        list[str] | None, typer.Option(help="x,y,width,height in mm; one at most.")
    ] = None,
    deep: Annotated[bool, typer.Option("--deep", help="Keep 16 bits of what that gives.")] = False,
    recipe: RecipeName = None,
    name: Name = "",
    export: ExportTo = None,
    timeout: Timeout = 3,
    json: Json = False,
) -> None:
    """Scan the glass several times and average, for less noise.

    Four passes halve the noise, sixteen quarter it. Nothing may move on the glass meanwhile.
    """
    if len(region or []) > 1:
        raise typer.BadParameter("passes are of one region")

    async def run(session: Session) -> None:
        found = await session.device(device, timeout)
        wish = _wish("flatbed", color, resolution, None, None, None, recipe, name, region)
        async with _scanning(session, json=json, ask=False) as scanning:
            whole = await scanning.run(found, wish, "multi_pass", passes=passes)
            document = await session.combine(whole.id, deep)
            if not json:
                (page,) = document.pages
                _, reports = await session.render(await session.page(page.page), page.recipe, 0)
                print_reports(reports[:1])
            output = PresetOutput(format="png" if deep else "tiff") if export is not None else None
            await scanning.finish(document, output, export)

    _run(run, quiet=json)


# What was scanned


@app.command()
def process(
    id: Annotated[str, typer.Argument(help="A document's or a page's id.")],
    recipe: RecipeName = None,
    out: Annotated[
        Path, typer.Option(help="The directory to write the pages to, as PNG.")
    ] = Path(),
    json: Json = False,
) -> None:
    """Run a recipe over a page or a document, and say what each stage did."""

    async def run(session: Session) -> None:
        try:
            document = await session.document(id)
        except StorageError:
            entries: list[tuple[PageRecord, RecipeChoice, int]]
            entries = [(await session.page(id), recipe, 0)]
        else:
            entries = [
                (await session.page(p.page), recipe or p.recipe or document.recipe, p.rotate)
                for p in document.pages
            ]
        results = []
        out.mkdir(parents=True, exist_ok=True)
        for number, (page, choice, rotate) in enumerate(entries, 1):
            data, reports = await session.render(page, choice, rotate)
            path = out / f"{id}-{number:03}.png"
            path.write_bytes(data)
            results.append({"page": page.id, "file": str(path), "stages": reports})
            if not json:
                typer.echo(path)
                print_reports(reports)
        if json:
            emit_json(results)

    _run(run)


@app.command()
def export(
    document: DocumentId,
    format: Annotated[str, typer.Option(help="pdf, pdfa, tiff, png or jpeg.")] = "pdf",
    ocr: Annotated[
        str | None, typer.Option(help="Make it searchable: languages, as pl,de,en.")
    ] = None,
    compression: Annotated[str, typer.Option(help="In a PDF: auto, lossless or jpeg.")] = "auto",
    to: Annotated[str, typer.Option("--to", help="A configured destination.")] = "",
    dest: Annotated[Path | None, typer.Option("--dest", help="A directory.")] = None,
    json: Json = False,
) -> None:
    """Turn a document into a file."""
    try:
        settings = OutputSettings.model_validate(
            {"format": format, "ocr": ocr.split(",") if ocr else [], "compression": compression}
        )
    except ValueError as error:
        raise typer.BadParameter(str(error)) from None

    async def run(session: Session) -> None:
        files, notes = await session.export(document, settings, to, dest)
        if json:
            emit_json({"files": files, "notes": notes})
            return
        for file in files:
            typer.echo(file)
        for note in notes:
            where = f"page {note.page}: " if note.page else ""
            typer.secho(f"  {where}{note.code}: {note.detail}", fg="yellow", err=True)

    _run(run)


@docs.command("list")
def docs_list(json: Json = False) -> None:
    """List the documents, the last changed first."""

    async def run(session: Session) -> None:
        found = await session.documents()
        if json:
            emit_json(found)
            return
        for document in found:
            pages = f"{len(document.pages)} page(s)"
            waiting = ", waiting for its backs" if document.duplex else ""
            name = document.name or "(no name)"
            typer.echo(f"{document.id}  {name}, {pages}{waiting}")

    _run(run)


@docs.command("show")
def docs_show(document: DocumentId, json: Json = False) -> None:
    """Show a document's pages."""

    async def run(session: Session) -> None:
        found = await session.document(document)
        emit_json(found) if json else print_document(found)

    _run(run)


# Presets and recipes


@presets.command("list")
def presets_list(json: Json = False) -> None:
    """List the presets."""

    async def run(session: Session) -> None:
        found = await session.presets()
        if json:
            emit_json(found)
            return
        for preset in found:
            typer.echo(f"{preset.name}@{preset.version}  {preset.description}")

    _run(run)


@presets.command("show")
def presets_show(name: str, json: Json = False) -> None:
    """Show a preset."""

    async def run(session: Session) -> None:
        found = await session.preset(name)
        emit_json(found) if json else print_preset(found)

    _run(run)


@presets.command("resolve")
def presets_resolve(
    name: str,
    device: Annotated[str, typer.Option("--device", "-d", help="As for `zx scan`.")],
    timeout: Timeout = 3,
    json: Json = False,
) -> None:
    """Show what a preset comes to on a scanner, without scanning."""

    async def run(session: Session) -> None:
        resolved = await session.resolve(name, await session.device(device, timeout))
        if isinstance(resolved, Unresolvable):
            raise Refused(resolved)
        emit_json(resolved) if json else print_resolved(resolved)

    _run(run, quiet=json)


@recipes.command("list")
def recipes_list(json: Json = False) -> None:
    """List the recipes, every version."""

    async def run(session: Session) -> None:
        found = await session.recipes()
        if json:
            emit_json(found)
            return
        for recipe in found:
            stages = ", ".join(stage.stage for stage in recipe.stages) or "nothing"
            typer.echo(f"{recipe.reference}  {recipe.description}\n  {stages}")

    _run(run)


# Colour


@color.command("make")
def profile_make(
    page: Annotated[str, typer.Argument(help="The page with the scan of the target.")],
    reference: Annotated[
        Path,
        typer.Option("--reference", exists=True, dir_okay=False, help="The target's own file."),
    ],
    json: Json = False,
) -> None:
    """Make a scanner's colour profile from a scan of an IT8.7/2 target.

    Scan the target in colour with every adjustment left alone, then give its page here. The recipe stage
    `color_profile` uses the profile from then on, for pages of the same scanner and source.
    """
    text = reference.read_text(encoding="utf-8", errors="replace")

    async def run(session: Session) -> None:
        report = await session.make_profile(page, text)
        emit_json(report) if json else print_profile(report)

    _run(run, quiet=json)


@color.command("list")
def profile_list(device: Device, timeout: Timeout = 3, json: Json = False) -> None:
    """Show a scanner's profiles, and how good they are."""

    async def run(session: Session) -> None:
        found = await session.profiles((await session.device(device, timeout)).id)
        if json:
            emit_json(found)
        for report in found if not json else []:
            print_profile(report)

    _run(run)


@color.command("delete")
def profile_delete(
    device: Device,
    source: Annotated[str, typer.Argument(help="Such as flatbed.")],
    timeout: Timeout = 3,
) -> None:
    """Remove a profile. Its measurements stay on record."""

    async def run(session: Session) -> None:
        await session.delete_profile((await session.device(device, timeout)).id, source)

    _run(run)


# Upkeep: always on the data directory here


def _storage() -> Storage:
    if _Options.api:
        raise typer.BadParameter("maintenance works on a data directory, not through a service")
    return Storage(_Options.data or data_folder())


@upkeep.command()
def verify() -> None:
    """Check every master against the hash taken when it was stored."""
    with _storage() as storage:
        damaged = maintenance.verify(storage)
        typer.echo("\n".join(damaged) or f"{len(storage.pages())} page(s), all as stored")
    if damaged:
        raise typer.Exit(Exit.IMPOSSIBLE)


@upkeep.command()
def reindex() -> None:
    """Build the index again from the files. The jobs' events are lost."""
    with _storage() as storage:
        problems = storage.reindex()
        typer.echo("\n".join(problems) or f"{len(storage.pages())} page(s)")
    if problems:
        raise typer.Exit(Exit.IMPOSSIBLE)


@upkeep.command("clear-cache")
def clear_cache() -> None:
    """Delete rendered pages. They are made again when needed."""
    with _storage() as storage:
        typer.echo(f"{maintenance.clear_derived(storage) / 1e6:.1f} MB freed")


@upkeep.command("delete-unused")
def delete_unused(
    yes: Annotated[
        bool, typer.Option("--yes", help="Delete them. Without it they are listed.")
    ] = False,
) -> None:
    """Delete, for good, the pages that no document holds."""
    with _storage() as storage:
        unused = maintenance.unused_pages(storage)
        for page in unused:
            if yes:
                maintenance.delete_master(storage, page)
            typer.echo(page)
        if unused and not yes:
            typer.echo(f"{len(unused)} page(s) would be deleted for good; --yes does it", err=True)


def _run(action: Callable[[Session], Awaitable[None]], *, quiet: bool = False) -> None:
    """Runs a command and turns its typed failures into messages and exit codes."""

    async def main() -> None:
        async with _session() as session:
            await action(session)

    try:
        asyncio.run(main())
    except RequestRejected as rejected:
        if quiet:
            emit_json({"rejected": rejected.problems})
        else:
            print_problems(rejected.problems)
        raise typer.Exit(Exit.REJECTED) from None
    except Refused as refused:
        emit_json(refused.answer) if quiet else print_refusal(refused.answer)
        raise typer.Exit(Exit.REJECTED) from None
    except ScannerError as error:
        _report(error.code.value, error.detail, quiet)
        raise typer.Exit(Exit.DEVICE) from None
    except (StorageError, RecipeError, PresetError, Undecodable) as error:
        _report(error.code, str(error), quiet)
        raise typer.Exit(Exit.IMPOSSIBLE) from None
    except ConfigError as error:
        _report("config_invalid", str(error), quiet)
        raise typer.Exit(Exit.IMPOSSIBLE) from None
    except KeyboardInterrupt:
        # `asyncio.run` has cancelled the command by now, which deletes the job on the device.
        typer.secho("interrupted; the job was cancelled", fg="yellow", err=True)
        raise typer.Exit(Exit.INTERRUPTED) from None


def _report(code: str, detail: str, quiet: bool) -> None:
    if quiet:
        emit_json({"error": {"code": code, "detail": detail}})
    print_error(code, detail)


def main() -> None:
    sys.exit(app())
