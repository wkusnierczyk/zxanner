"""Presets: what a scan is for, not how one device does it.

A preset is resolved against a device's capabilities each time it is used. The answer is either concrete
settings, with the reasons for them, or a typed refusal with the closest thing the device can do.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Literal

import yaml
from pydantic import Field, ValidationError, model_validator
from zxanner_device.backend import DeviceDescriptor, ScanRequest, slug
from zxanner_device.capabilities import (
    FEEDER,
    FEEDER_DUPLEX,
    Capabilities,
    Color,
    ColorMode,
    DiscreteResolutions,
    Format,
    Model,
    Resolution,
    SettingProfile,
    SourceCapabilities,
)
from zxanner_device.options import OptionValue
from zxanner_device.suggest import format_rank, suggest
from zxanner_device.validate import Problem, Rejected, Rejection, validate

from zxanner_core.export import OutputSettings
from zxanner_core.recipe import NAME, RecipeChoice, reads_back

FormatWish = Literal["lossless", "lossless_preferred", "any"]
Duplex = Literal["off", "auto", "native", "manual"]


class PresetError(Exception):
    """`code` is stable; the message is for people."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class ResolutionWish(Model):
    target: int = Field(gt=0, description="In dpi")
    tolerance: tuple[int, int] = Field(description="The lowest and the highest that will do")

    @model_validator(mode="after")
    def _target_within(self) -> ResolutionWish:
        low, high = self.tolerance
        if not 0 < low <= self.target <= high:
            raise ValueError(f"the target {self.target} is not within {low} to {high}")
        return self

    def allows(self, value: Resolution) -> bool:
        low, high = self.tolerance
        return low <= value.x <= high and low <= value.y <= high


class Intent(Model):
    source: tuple[str, ...] = Field(min_length=1, description="In order of preference")
    duplex: Duplex = Field(
        default="off",
        description="auto takes the device's own two-sided feeder, or else turning the stack by hand",
    )
    color: ColorMode = ColorMode.COLOR
    resolution: ResolutionWish
    format: FormatWish = "lossless_preferred"


class PresetOutput(OutputSettings):
    destination: str = Field(
        default="", description="A configured destination; empty for the first"
    )


class Preset(Model):
    name: str = Field(pattern=f"^{NAME}$", max_length=100)
    version: int = Field(default=1, ge=1)
    description: str = Field(default="", max_length=2000)
    intent: Intent
    recipe: RecipeChoice = None
    output: PresetOutput = Field(default_factory=PresetOutput)
    pins: dict[str, dict[str, OptionValue]] = Field(
        default_factory=dict,
        description="Exact settings for one device, by `<vendor>/<model>` or device id",
    )


Workflow = Literal["scan", "batch", "duplex", "manual_duplex"]


class Resolved(Model):
    """The concrete settings a preset comes to on a device, and why."""

    preset: str
    version: int
    request: ScanRequest
    workflow: Workflow
    reasons: tuple[str, ...]


class Unresolvable(Model):
    preset: str
    version: int
    code: Rejection = Rejection.PRESET_UNRESOLVABLE
    reasons: tuple[str, ...]
    #: The closest the device can do, which a person may well accept.
    closest: ScanRequest
    problems: tuple[Problem, ...] = ()


@dataclass(frozen=True)
class _Choice:
    color: Color
    format: Format
    resolution: Resolution


def resolve(
    preset: Preset, capabilities: Capabilities, device: DeviceDescriptor | None = None
) -> Resolved | Unresolvable:
    reasons: list[str] = []
    for source, workflow in _sources(preset.intent, capabilities, reasons):
        choice = _choose(preset.intent, source, reasons)
        if choice is None:
            continue
        request = ScanRequest(
            source=source.name,
            color=choice.color.mode,
            bits=choice.color.bits,
            resolution=choice.resolution,
            format=choice.format.mime,
        )
        pins = _pins(preset, device)
        if pins:
            request = _pin(request, pins, capabilities)
            reasons.append(f"pinned for this device: {', '.join(sorted(pins))}")
            checked = validate(request, capabilities)
            if isinstance(checked, Rejected):
                return _refuse(preset, capabilities, reasons, checked.problems)
        return Resolved(
            preset=preset.name,
            version=preset.version,
            request=request,
            workflow=workflow,
            reasons=tuple(reasons),
        )
    return _refuse(preset, capabilities, reasons)


def _refuse(
    preset: Preset,
    capabilities: Capabilities,
    reasons: list[str],
    problems: tuple[Problem, ...] = (),
) -> Unresolvable:
    wanted = next((s for s in preset.intent.source if capabilities.source(s)), None)
    source = capabilities.source(wanted) if wanted else capabilities.sources[0]
    assert source is not None
    modes = {c.mode for c in source.colors}
    color = preset.intent.color if preset.intent.color in modes else None
    target = Resolution.square(preset.intent.resolution.target)
    fitting = [p for p in source.profiles if color is None or color in {c.mode for c in p.colors}]
    near = {r for p in fitting for r in p.resolutions.nearest(target)}
    resolution = min(near, key=lambda r: (r.distance(target), r.x, r.y))
    closest = suggest(capabilities, source=source.name, color=color, resolution=resolution)
    return Unresolvable(
        preset=preset.name,
        version=preset.version,
        reasons=tuple(reasons),
        closest=closest,
        problems=problems,
    )


def _sources(
    intent: Intent, capabilities: Capabilities, reasons: list[str]
) -> Iterator[tuple[SourceCapabilities, Workflow]]:
    """The sources to try, in order, with the way of working each calls for."""
    for name in intent.source:
        source = capabilities.source(name)
        double = capabilities.source(FEEDER_DUPLEX)
        if name == FEEDER and intent.duplex in ("auto", "native"):
            if double is not None:
                reasons.append("the feeder reads both sides itself")
                yield double, "duplex"
            else:
                reasons.append("the feeder reads one side only")
            if intent.duplex == "native":
                continue
        if source is None:
            reasons.append(f"no {name}")
            continue
        if name == FEEDER and intent.duplex in ("auto", "manual"):
            reasons.append("both sides by turning the stack over")
            yield source, "manual_duplex"
        elif source.duplex:
            yield source, "duplex"
        else:
            yield source, "batch" if source.multi_page else "scan"


def _choose(intent: Intent, source: SourceCapabilities, reasons: list[str]) -> _Choice | None:
    profiles = [p for p in source.profiles if any(c.mode is intent.color for c in p.colors)]
    if not profiles:
        reasons.append(f"{source.name} has no {intent.color.value}")
        return None
    formats = list(dict.fromkeys(f for p in profiles for f in p.formats))
    if intent.format == "lossless":
        formats = [f for f in formats if f.lossless]
        if not formats:
            reasons.append(f"{source.name} has no format that is certainly lossless")
            return None
    if intent.format == "lossless_preferred":
        # Known to be lossless, then unknown, then known not to be, and a PDF after any image. Within
        # each, the device's order.
        formats.sort(key=format_rank)
    for format in formats:
        options = [
            (r, p)
            for p in profiles
            if format in p.formats
            for r in _resolutions(p, intent.resolution)
        ]
        if not options:
            continue
        target = Resolution.square(intent.resolution.target)
        resolution, profile = min(options, key=lambda o: (o[0].distance(target), o[0].x, o[0].y))
        # 8 bits, or the closest below, or else the least there is.
        depths = sorted((c for c in profile.colors if c.mode is intent.color), key=lambda c: c.bits)
        color = ([c for c in depths if c.bits <= 8] or depths[:1])[-1]
        kind = {True: "lossless", False: "lossy", None: "perhaps lossy"}[format.lossless]
        reasons.append(f"{source.name}: {resolution} dpi, {format.mime} ({kind})")
        return _Choice(color, format, resolution)
    low, high = intent.resolution.tolerance
    reasons.append(f"{source.name} has no resolution from {low} to {high} dpi for this")
    return None


def _resolutions(profile: SettingProfile, wish: ResolutionWish) -> list[Resolution]:
    found = profile.resolutions
    if isinstance(found, DiscreteResolutions):
        return [r for r in found.values if wish.allows(r)]
    nearest = found.nearest(Resolution.square(wish.target))
    return [r for r in nearest if wish.allows(r)]


def _pins(preset: Preset, device: DeviceDescriptor | None) -> dict[str, OptionValue]:
    if device is None:
        return {}
    found: dict[str, OptionValue] = {}
    for key, pins in preset.pins.items():
        if names(key, device):
            found |= pins
    return found


def names(key: str, device: DeviceDescriptor) -> bool:
    """Whether a key means this device. The model may be given by its end: `acme/x100` means the
    "Acme Super Scan X100"."""
    if key == device.id:
        return True
    make, separator, model = key.partition("/")
    its_make, _, its_model = device.key.partition("/")
    if not separator or slug(make) != its_make:
        return False
    return its_model == slug(model) or its_model.endswith("-" + slug(model))


def _pin(
    request: ScanRequest, pins: dict[str, OptionValue], capabilities: Capabilities
) -> ScanRequest:
    adjustments, extras = dict(request.adjustments), dict(request.extras)
    changes: dict[str, object] = {}
    for name, value in pins.items():
        if name == "resolution" and isinstance(value, int):
            changes["resolution"] = Resolution.square(value)
        elif name == "format":
            changes["format"] = str(value)
        elif "." in name:
            extras[name] = value
        else:
            adjustments[name] = value
    return request.model_copy(update=changes | {"adjustments": adjustments, "extras": extras})


BUILT_IN: Final = Path(__file__).parent / "presets"


class PresetBook:
    """The presets that come with zxanner, and the user's own, which take their place by name."""

    def __init__(self, folder: Path | None = None) -> None:
        self._own = folder

    def all(self) -> list[Preset]:
        found = {p.name: p for p in _load_folder(BUILT_IN)}
        if self._own:
            found |= {p.name: p for p in _load_folder(self._own)}
        return [found[name] for name in sorted(found)]

    def get(self, name: str) -> Preset:
        for preset in self.all():
            if preset.name == name:
                return preset
        raise PresetError("preset_not_found", f"there is no preset {name!r}")

    def is_built_in(self, name: str) -> bool:
        return not (self._own and (self._own / f"{name}.yaml").is_file())

    def save(self, preset: Preset) -> Preset:
        """Stores a preset under the next version of its name."""
        if self._own is None:
            raise PresetError("presets_read_only", "there is nowhere to store presets")
        try:
            current = self.get(preset.name)
        except PresetError:
            version = 1
        else:
            if current.model_copy(update={"version": preset.version}) == preset:
                return current
            version = current.version + 1
        preset = preset.model_copy(update={"version": version})
        self._own.mkdir(parents=True, exist_ok=True)
        text = yaml.safe_dump(
            preset.model_dump(mode="json", exclude_none=True), sort_keys=False, allow_unicode=True
        )
        if not reads_back(text, preset):
            raise PresetError("preset_invalid", "the preset holds something that no file can")
        path = self._own / f"{preset.name}.yaml"
        temporary = path.with_suffix(".part")
        temporary.write_text(text, encoding="utf-8")
        temporary.replace(path)
        return preset

    def delete(self, name: str) -> None:
        """Removes the user's preset. One that comes with zxanner of the same name shows again."""
        self.get(name)
        if self.is_built_in(name):
            raise PresetError("preset_built_in", f"{name!r} comes with zxanner and stays")
        assert self._own is not None
        (self._own / f"{name}.yaml").unlink()


def _load_folder(folder: Path) -> Iterator[Preset]:
    for path in sorted(folder.glob("*.yaml")):
        yield load_preset(path)


def load_preset(path: Path) -> Preset:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        preset = Preset.model_validate({"name": path.stem} | data)
    except (yaml.YAMLError, ValidationError, TypeError) as error:
        raise PresetError("preset_invalid", f"{path.name}: {error}") from error
    if not re.fullmatch(NAME, path.stem) or preset.name != path.stem:
        raise PresetError("preset_invalid", f"{path.name} holds the preset {preset.name!r}")
    return preset
