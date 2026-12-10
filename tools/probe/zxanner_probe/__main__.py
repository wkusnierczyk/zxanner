"""`zx-probe`: finds out what a scanner really does, and writes it down."""

from __future__ import annotations

import argparse
import asyncio
import sys
from collections.abc import Sequence
from pathlib import Path

from zxanner_device.capabilities import Region
from zxanner_device.errors import ScannerError
from zxanner_device.recording import Recorder, recorders

from zxanner_probe.matrix import name
from zxanner_probe.probe import Options, Probe, soak


def main(arguments: Sequence[str] | None = None) -> int:
    options = _parser().parse_args(arguments)
    options.root = options.root.resolve()
    try:
        return asyncio.run(_main(options))
    except (ScannerError, ValueError) as error:
        print(error, file=sys.stderr)
        return 1


async def _main(options: argparse.Namespace) -> int:
    found = recorders()
    if options.backend and options.backend not in found:
        raise ValueError(f"no recorder for {options.backend}; there is {', '.join(found)}")
    chosen = {options.backend: found[options.backend]} if options.backend else found
    interactive = options.interactive
    settings = Options(
        only=dict(_pair(text) for text in options.only),
        limit=options.limit,
        sheets=options.sheets,
        strip=options.strip,
        patch=_region(options.patch) if options.patch else None,
        keep=options.keep,
        key=options.key,
        ask=(lambda text: _ask(text)) if interactive else None,
    )
    recorder, probe = await _open(chosen, options.address, options.root, settings)
    try:
        if options.dry_run:
            plan = probe.plan()
            print("\n".join(name(request) for request in plan))
            print(f"{len(plan)} configurations", file=sys.stderr)
        elif options.soak:
            rows = await soak(probe, options.soak, options.soak_source)
            failed = sum(row["outcome"] != "completed" for row in rows)
            print(f"{len(rows)} runs, {failed} failed")
            return 1 if failed or len(rows) < options.soak else 0
        else:
            await probe.run()
            print(f"written under {probe.fixtures} and bench/results/{probe.key}")
            print("review it before committing: docs/PROBING.md says what to look at")
    finally:
        await probe.backend.close()
        await recorder.close()
    return 0


async def _open(
    found: dict[str, Recorder], address: str, root: Path, options: Options
) -> tuple[Recorder, Probe]:
    errors: list[str] = []
    for backend, recorder in found.items():
        try:
            return recorder, await Probe.open(recorder, address, root, options)
        except ScannerError as error:
            errors.append(f"{backend}: {error}")
            await recorder.close()
    raise ValueError("; ".join(errors) or "no backend can be probed")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="zx-probe", description=__doc__)
    add = parser.add_argument
    add("address", help="the scanner's address; `zx devices` lists those on the network")
    add("--backend", help="try only this one")
    add("--as", dest="key", metavar="VENDOR/MODEL", help="file the results under this name")
    add("--root", type=Path, default=Path(), help="the repository to write to")
    add("--dry-run", action="store_true", help="list the configurations and stop")
    add(
        "--only",
        action="append",
        default=[],
        metavar="KEY=VALUE",
        help="source, color, resolution or format; may be repeated",
    )
    add("--limit", type=int, help="stop after this many configurations")
    add(
        "--sheets",
        type=int,
        metavar="N",
        help="sheets each scan takes from the feeder; 0 for all, which --soak does by itself",
    )
    add("--strip", action="store_true", help="scan 50 mm of each page: quick, for a first look")
    add("--patch", metavar="X,Y,W,H", help="a uniform area, in mm, to measure noise on")
    add(
        "--keep",
        type=Path,
        metavar="DIR",
        help="also keep the pages, for a look; never commit them",
    )
    add(
        "--interactive",
        action="store_true",
        help="ask for paper, and try the faults that need a hand",
    )
    add("--soak", type=int, metavar="N", help="instead, repeat one scan N times")
    add("--soak-source", default="feeder", help="the source to use with --soak")
    return parser


def _pair(text: str) -> tuple[str, str]:
    key, separator, value = text.partition("=")
    if not separator:
        raise ValueError(f"--only {text}: write KEY=VALUE")
    return key, value


def _region(text: str) -> Region:
    x, y, width, height = (float(part) for part in text.split(","))
    return Region(x=x, y=y, width=width, height=height)


def _ask(text: str) -> None:
    input(f"{text} Then press Enter. ")


if __name__ == "__main__":
    sys.exit(main())
