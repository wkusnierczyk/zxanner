"""Typed options a device declares: adjustments and backend extras.

One vocabulary for both, so anything above the backend layer can validate a value, or draw a control
for it, from the declaration alone.
"""

from __future__ import annotations

import math
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

type OptionValue = bool | int | float | str


class _Option(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str = Field(min_length=1)
    title: str = ""
    description: str = ""
    unit: str = ""


class NumberOption(_Option):
    """A number within a range, on a grid when `step` is set."""

    type: Literal["number"] = "number"
    minimum: float
    maximum: float
    step: float | None = Field(default=None, gt=0)
    default: float | None = None

    @model_validator(mode="after")
    def _ordered(self) -> NumberOption:
        if self.minimum > self.maximum:
            raise ValueError(f"{self.name}: minimum {self.minimum} above maximum {self.maximum}")
        if self.default is not None and not self.minimum <= self.default <= self.maximum:
            raise ValueError(f"{self.name}: default {self.default} outside the range")
        return self

    def accepts(self, value: OptionValue) -> bool:
        if isinstance(value, (bool, str)) or not math.isfinite(value):
            return False
        if not self.minimum <= value <= self.maximum:
            return False
        if self.step is None:
            return True
        steps = (value - self.minimum) / self.step
        return math.isclose(steps, round(steps), abs_tol=1e-6)

    def nearest(self, value: OptionValue) -> tuple[OptionValue, ...]:
        """The supported value closest to `value`, or the ends of the range if it is no number."""
        if isinstance(value, (bool, str)) or not math.isfinite(value):
            return (_tidy(self.minimum), _tidy(self.maximum))
        clamped = min(max(value, self.minimum), self.maximum)
        if self.step is not None:
            last = math.floor((self.maximum - self.minimum) / self.step + 1e-6)
            steps = min(round((clamped - self.minimum) / self.step), last)
            clamped = self.minimum + steps * self.step
        return (_tidy(clamped),)


class BoolOption(_Option):
    type: Literal["bool"] = "bool"
    default: bool | None = None

    def accepts(self, value: OptionValue) -> bool:
        return isinstance(value, bool)

    def nearest(self, value: OptionValue) -> tuple[OptionValue, ...]:
        return (False, True)


class ChoiceOption(_Option):
    type: Literal["choice"] = "choice"
    choices: tuple[str, ...] = Field(min_length=1)
    default: str | None = None

    @model_validator(mode="after")
    def _default_is_a_choice(self) -> ChoiceOption:
        if self.default is not None and self.default not in self.choices:
            raise ValueError(f"{self.name}: default {self.default!r} is not a choice")
        return self

    def accepts(self, value: OptionValue) -> bool:
        return isinstance(value, str) and value in self.choices

    def nearest(self, value: OptionValue) -> tuple[OptionValue, ...]:
        return self.choices


type Option = Annotated[NumberOption | BoolOption | ChoiceOption, Field(discriminator="type")]


def _tidy(value: float) -> int | float:
    return int(value) if float(value).is_integer() else round(value, 6)
