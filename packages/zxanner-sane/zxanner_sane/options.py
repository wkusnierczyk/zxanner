"""Reads what `scanimage --all-options` prints.

All options specific to device `acme:libusb:001:004':
  Scan Mode:
    --source Flatbed|ADF Duplex [Flatbed]
        Selects the scan source (such as a document-feeder).
    --resolution 75..600dpi (in steps of 1) [75]
  Geometry:
    -x 0..215.9mm (in steps of 0.1) [215.9]
  Enhancement:
    --brightness -100..100% (in steps of 1) [inactive]
    --swcrop[=(yes|no)] [no] [advanced]
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Final

_OPTION: Final = re.compile(r"^\s{2,8}(?:--(?P<long>[\w-]+)|-(?P<short>[a-zA-Z]))(?P<rest>.*)$")
_TRAILER: Final = re.compile(r"\s*\[([^\[\]]*)\]\s*$")
_SWITCH: Final = re.compile(r"^\[=\((?:auto\|)?yes\|no\)\]")
_RANGE: Final = re.compile(
    r"^(?P<low>-?[\d.]+)\.\.(?P<high>-?[\d.]+?)\.?(?P<unit>[a-zA-Z%]*)"
    r"(?:\s*\(in (?:steps|quants) of (?P<step>[\d.]+)\))?$"
)
_UNITS: Final = ("dpi", "mm", "bit", "pel", "us", "%")
_FLAGS: Final = {"inactive", "advanced", "hardware", "read-only"}


@dataclass(frozen=True)
class SaneOption:
    """`choices`, or a range from `low` to `high`, or a switch, or none of them: a button or free text."""

    name: str
    choices: tuple[str, ...] = ()
    low: float | None = None
    high: float | None = None
    step: float | None = None
    switch: bool = False
    unit: str = ""
    default: str = ""
    active: bool = True
    description: str = ""


@dataclass
class _Draft:
    option: SaneOption
    text: list[str] = field(default_factory=list)


def parse_options(text: str) -> dict[str, SaneOption]:
    drafts: list[_Draft] = []
    for line in text.splitlines():
        match = _OPTION.match(line)
        if match:
            name = match["long"] or match["short"]
            drafts.append(_Draft(_parse(name, match["rest"])))
        elif drafts and line.startswith(" " * 8) and line.strip():
            drafts[-1].text.append(line.strip())
    found: dict[str, SaneOption] = {}
    for draft in drafts:
        option = draft.option
        described = SaneOption(**{**option.__dict__, "description": " ".join(draft.text)})
        found.setdefault(option.name, described)
    return found


def _parse(name: str, rest: str) -> SaneOption:
    default, active = "", True
    # A switch is written `--name[=(yes|no)] [no]`: taken off first, or it would pass for a default.
    switch = _SWITCH.match(rest)
    if switch:
        rest = rest[switch.end() :]
    while match := _TRAILER.search(rest):
        word = match[1]
        if word in _FLAGS:
            active = active and word not in ("inactive", "read-only")
        elif not default:
            default = word
        rest = rest[: match.start()]
    if switch:
        return SaneOption(name, switch=True, default=default, active=active)
    rest = rest.strip()
    rest = rest.removeprefix("auto|")
    if match := _RANGE.match(rest):
        step = float(match["step"]) if match["step"] else None
        return SaneOption(
            name,
            low=float(match["low"]),
            high=float(match["high"]),
            step=step or None,
            unit=match["unit"],
            default=default,
            active=active,
        )
    if not rest or rest.startswith(("<", "[")):
        return SaneOption(name, default=default, active=active)
    unit = ""
    for known in _UNITS:
        # Only after a number: "1|8bit", but not "Submit".
        if re.search(rf"\d{re.escape(known)}$", rest):
            unit, rest = known, rest[: -len(known)]
            break
    # "10|20|...|90" is how long lists of words are cut; what is missing cannot be offered.
    choices = tuple(c for c in rest.split("|") if c and c != "...")
    return SaneOption(name, choices=choices, unit=unit, default=default, active=active)
