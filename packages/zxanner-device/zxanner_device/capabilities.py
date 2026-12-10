"""The backend-neutral capability model: the only description of a device that the layers above a
backend see.

Lengths are millimetres and resolutions are dots per inch. Nothing here names a device, a protocol or
a default: what a device does not declare, it does not have.
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from enum import StrEnum
from typing import Annotated, Any, Final, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from zxanner_device.options import Option

#: Slack when comparing lengths, in mm: well below the 1/300 inch grid most devices work on.
LENGTH_TOLERANCE_MM: Final = 0.01

FLATBED: Final = "flatbed"
FEEDER: Final = "feeder"
FEEDER_DUPLEX: Final = "feeder_duplex"


class Model(BaseModel):
    """Base of the device layer's models: immutable, and strict about unknown fields.

    Every number is one: JSON has no word for infinity or for what is not a number, so a model that held
    one could be written and never read again.
    """

    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)


class ColorMode(StrEnum):
    BW = "bw"
    GREY = "grey"
    COLOR = "color"

    @property
    def channels(self) -> int:
        return 3 if self is ColorMode.COLOR else 1


class Color(Model):
    """A colour mode at a bit depth per channel."""

    mode: ColorMode
    bits: int = Field(gt=0)


class Format(Model):
    """A delivery format. `lossless` is `None` when the format alone does not tell (PDF, TIFF)."""

    mime: str = Field(min_length=3)
    lossless: bool | None = None


class Resolution(Model):
    x: int = Field(gt=0)
    y: int = Field(gt=0)

    @classmethod
    def square(cls, dpi: int) -> Resolution:
        return cls(x=dpi, y=dpi)

    def __str__(self) -> str:
        return f"{self.x}" if self.x == self.y else f"{self.x}x{self.y}"

    def distance(self, other: Resolution) -> float:
        """How far apart two resolutions are, as a ratio, so 150 to 300 is as far as 300 to 600."""
        return math.hypot(math.log2(self.x / other.x), math.log2(self.y / other.y))


class DiscreteResolutions(Model):
    kind: Literal["discrete"] = "discrete"
    values: tuple[Resolution, ...] = Field(min_length=1)

    def accepts(self, value: Resolution) -> bool:
        return value in self.values

    def nearest(self, value: Resolution, count: int = 2) -> tuple[Resolution, ...]:
        ranked = sorted(self.values, key=lambda r: (r.distance(value), r.x, r.y))
        return tuple(ranked[:count])


class Steps(Model):
    """An inclusive integer range with a step."""

    minimum: int = Field(gt=0)
    maximum: int = Field(gt=0)
    step: int = Field(default=1, gt=0)

    @model_validator(mode="after")
    def _ordered(self) -> Steps:
        if self.minimum > self.maximum:
            raise ValueError(f"minimum {self.minimum} above maximum {self.maximum}")
        return self

    def accepts(self, value: int) -> bool:
        return self.minimum <= value <= self.maximum and (value - self.minimum) % self.step == 0

    def nearest(self, value: int) -> int:
        last = (self.maximum - self.minimum) // self.step
        steps = round((value - self.minimum) / self.step)
        return self.minimum + min(max(steps, 0), last) * self.step


class ResolutionRange(Model):
    kind: Literal["range"] = "range"
    x: Steps
    y: Steps

    def accepts(self, value: Resolution) -> bool:
        return self.x.accepts(value.x) and self.y.accepts(value.y)

    def nearest(self, value: Resolution, count: int = 1) -> tuple[Resolution, ...]:
        return (Resolution(x=self.x.nearest(value.x), y=self.y.nearest(value.y)),)


type Resolutions = Annotated[DiscreteResolutions | ResolutionRange, Field(discriminator="kind")]


class Size(Model):
    width: float = Field(gt=0)
    height: float = Field(gt=0)


class Region(Model):
    """A rectangle on a source, in mm from its top left corner."""

    x: float = Field(default=0, ge=0)
    y: float = Field(default=0, ge=0)
    width: float = Field(gt=0)
    height: float = Field(gt=0)

    def within(self, size: Size) -> bool:
        return (
            self.x + self.width <= size.width + LENGTH_TOLERANCE_MM
            and self.y + self.height <= size.height + LENGTH_TOLERANCE_MM
        )


class SettingProfile(Model):
    """Colours, formats and resolutions that a source supports together, in any combination.

    A device whose resolutions depend on the colour mode, say, declares one profile for each.
    """

    colors: tuple[Color, ...] = Field(min_length=1)
    formats: tuple[Format, ...] = Field(min_length=1)
    resolutions: Resolutions


class SourceCapabilities(Model):
    """What one input source can do. `name` is an open set; the constants above are the usual ones."""

    name: str = Field(min_length=1)
    title: str = ""
    multi_page: bool
    duplex: bool = False
    capacity: int | None = Field(default=None, gt=0)
    maximum: Size
    minimum: Size
    profiles: tuple[SettingProfile, ...] = Field(min_length=1)
    adjustments: tuple[Option, ...] = ()

    @model_validator(mode="after")
    def _consistent(self) -> SourceCapabilities:
        if self.minimum.width > self.maximum.width or self.minimum.height > self.maximum.height:
            raise ValueError(f"{self.name}: minimum region larger than the maximum")
        _unique(self.name, "adjustment", (a.name for a in self.adjustments))
        return self

    @property
    def colors(self) -> tuple[Color, ...]:
        return tuple(dict.fromkeys(c for p in self.profiles for c in p.colors))

    @property
    def formats(self) -> tuple[Format, ...]:
        return tuple(dict.fromkeys(f for p in self.profiles for f in p.formats))

    @property
    def lossless_available(self) -> bool:
        """Whether a format certain to be lossless is declared."""
        return any(f.lossless for f in self.formats)

    @property
    def full_region(self) -> Region:
        return Region(width=self.maximum.width, height=self.maximum.height)


class Capabilities(Model):
    """Everything a device declares.

    `extras` holds backend-specific options under namespaced names (`escl.*`, `sane.*`), typed so that
    they can be offered without knowing what they mean.
    """

    make: str
    model: str
    firmware: str = ""
    backend: str
    multiple_regions: bool = False
    sources: tuple[SourceCapabilities, ...] = Field(min_length=1)
    extras: tuple[Option, ...] = ()

    @model_validator(mode="after")
    def _consistent(self) -> Capabilities:
        _unique(self.model, "source", (s.name for s in self.sources))
        _unique(self.model, "extra", (e.name for e in self.extras))
        for extra in self.extras:
            if not extra.name.startswith(f"{self.backend}."):
                raise ValueError(f"extra {extra.name!r} is not in the namespace {self.backend}.*")
        return self

    def source(self, name: str) -> SourceCapabilities | None:
        return next((s for s in self.sources if s.name == name), None)


def capabilities_schema() -> dict[str, Any]:
    """The model's JSON Schema: part of the contract that only a recorded decision changes."""
    return Capabilities.model_json_schema()


def _unique(owner: str, what: str, names: Iterable[str]) -> None:
    seen: set[str] = set()
    for name in names:
        if name in seen:
            raise ValueError(f"{owner}: {what} {name!r} declared twice")
        seen.add(name)
