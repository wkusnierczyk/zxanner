"""A `scanimage` that is not there: replays a SANE fixture set, and fails on demand.

Run in its place, with `FAKE_SCANIMAGE` naming a JSON file with its state (see `State`). It refuses options
and values that the fixture does not show, so that a backend that sends something else is caught, and reads
the fixture in its own way rather than the backend's.
"""

from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, NoReturn

STATUS = {"busy": 3, "invalid": 4, "jam": 6, "empty": 7, "cover": 8, "io": 9}
WORDS = {
    "busy": "Device busy",
    "invalid": "Invalid argument",
    "jam": "Document feeder jammed",
    "empty": "Document feeder out of documents",
    "cover": "Scanner cover is open",
    "io": "Error during device I/O",
}


@dataclass
class State:
    fixture: str
    sheets: int = 3
    busy: int = 0
    jam_after: int | None = None
    cover_open: bool = False
    abort: bool = False
    deliver_dpi: int | None = None
    page_delay: float = 0
    #: As old versions do: exit with the feeder's status at the end of every batch.
    old_exit: bool = False
    #: Leave a process behind that holds the output open, as drivers do that read in a helper of their own.
    helper: bool = False

    @classmethod
    def load(cls, path: Path) -> State:
        return cls(**json.loads(path.read_text()))

    def save(self, path: Path) -> None:
        temporary = path.with_suffix(".part")
        temporary.write_text(json.dumps(asdict(self)))
        temporary.replace(path)


def fail(kind: str, where: str = "sane_start") -> NoReturn:
    print(f"scanimage: {where}: {WORDS[kind]}", file=sys.stderr)
    sys.exit(STATUS[kind])


def main(arguments: list[str]) -> None:
    path = Path(os.environ["FAKE_SCANIMAGE"])
    state = State.load(path)
    if state.helper:
        subprocess.Popen(["sleep", "30"], stdin=subprocess.DEVNULL)
    fixture = Path(state.fixture)
    if arguments[0] == "-f":
        listed = (fixture / "list.txt").read_text()
        print(listed, end="")
        return
    given = read_arguments(arguments)
    names = [line.split("\t")[0] for line in (fixture / "list.txt").read_text().splitlines()]
    if given.pop("device-name") not in names:
        print("scanimage: open of device failed: Invalid argument", file=sys.stderr)
        sys.exit(1)
    text = options_for(fixture, given.get("source"))
    if given.pop("A", None):
        print(text, end="")
        return
    marker = path.with_name(f"{path.name}.{os.getpid()}.running")
    marker.touch()
    try:
        scan(path, state, given, text)
    finally:
        marker.unlink(missing_ok=True)


def read_arguments(arguments: list[str]) -> dict[str, Any]:
    given: dict[str, Any] = {}
    rest = iter(arguments)
    for argument in rest:
        if argument.startswith("--"):
            name, _, value = argument[2:].partition("=")
            given[name] = value or True
        elif argument == "-A":
            given["A"] = True
        else:
            given[argument[1:]] = next(rest)
    return given


def options_for(fixture: Path, source: str | None) -> str:
    """The set shown when this source is chosen: the one whose source is the one in brackets."""
    for file in sorted(fixture.glob("options*.txt")):
        text = file.read_text()
        current = re.search(r"--source .*\[([^\]]+)\]", text)
        if source is None or (current and current[1] == source):
            return text
    fail("invalid", "setting of option --source failed")


def check(given: dict[str, Any], text: str) -> None:
    for name, value in given.items():
        dashes = "-" if len(name) == 1 else "--"
        line = re.search(
            rf"^ +{dashes}{re.escape(name)}(?:\[=\(yes\|no\)\])?(?: (.*))?$", text, re.M
        )
        if not line or "[inactive]" in line[0]:
            print(f"scanimage: unrecognized option '{dashes}{name}'", file=sys.stderr)
            sys.exit(1)
        allowed = (line[1] or "").split(" [")[0]
        span = re.match(r"(-?[\d.]+)\.\.(-?[\d.]+)", allowed)
        if span:
            good = float(span[1]) <= float(value) <= float(span[2]) + 1e-3
        elif "[=(yes|no)]" in line[0]:
            good = value in ("yes", "no")
        else:
            good = value in re.sub(r"(?<=\d)(dpi|mm|bit)$", "", allowed).split("|")
        if not good:
            fail("invalid", f"setting of option --{name} failed")


def scan(path: Path, state: State, given: dict[str, Any], text: str) -> None:
    from fake_scanner.paper import encode, numbered
    from fake_scanner.paper import scan as read

    stopped = []
    signal.signal(signal.SIGINT, lambda *_: stopped.append(True))
    pattern = str(given.pop("batch"))
    given.pop("batch-print")
    only = int(given.pop("batch-count", 0))
    mime = {"png": "image/png", "tiff": "image/tiff"}[given.pop("format")]
    check(given, text)
    if state.busy:
        state.busy -= 1
        state.save(path)
        fail("busy", "sane_start")
    source = str(given.get("source", "Flatbed"))
    feeder = "ADF" in source
    dpi = state.deliver_dpi or int(given["resolution"])
    mode = {"Lineart": "bw", "Gray": "grey", "Color": "color"}[given["mode"]]
    region = tuple(round(float(given[side]) / 25.4 * 300) for side in "ltxy")
    sides: list[Any] = []
    number = 0
    while not only or number < only:
        if state.abort:
            fail("io", "sane_read")
        if feeder and state.cover_open:
            fail("cover")
        if feeder and state.jam_after is not None and number >= state.jam_after:
            fail("jam")
        if feeder and not sides:
            state = State.load(path)
            if not state.sheets:
                print("scanimage: sane_start: Document feeder out of documents", file=sys.stderr)
                if not number or state.old_exit:
                    sys.exit(STATUS["empty"])
                return
            sheet = numbered(1000 - state.sheets)
            state.sheets -= 1
            state.save(path)
            sides = {"Front": [sheet.front], "Back": [sheet.back]}.get(source[4:], [sheet.front])
            if "Duplex" in source:
                sides = [sheet.front, sheet.back]
        image = sides.pop(0) if feeder else numbered(1).front
        deadline = time.monotonic() + state.page_delay
        while time.monotonic() < deadline and not stopped:
            time.sleep(0.01)
        if stopped:
            print(
                "scanimage: received signal 2\nscanimage: trying to stop scanner", file=sys.stderr
            )
            sys.exit(2)
        number += 1
        page = read(image, 150, region, (dpi, dpi), mode, crop_to_sheet=feeder)  # type: ignore[arg-type]
        target = Path(pattern.replace("%d", str(number)))
        target.write_bytes(encode(page, mime, (dpi, dpi)))
        print(target, flush=True)


if __name__ == "__main__":
    main(sys.argv[1:])
