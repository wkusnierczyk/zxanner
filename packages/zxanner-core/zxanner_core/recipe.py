"""Recipes: ordered, versioned lists of stages.

A recipe is named `<name>@<version>`, and a version never changes once saved: changing a recipe makes
the next version. `<name>` alone means the latest.
"""

from __future__ import annotations

import hashlib
import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any, Final

import yaml
from pydantic import (
    BeforeValidator,
    Field,
    SerializeAsAny,
    ValidationError,
    WithJsonSchema,
)
from zxanner_device.capabilities import Model

from zxanner_core.stages import STAGES, Context, Stage

NAME: Final = r"[a-z0-9]+(?:-[a-z0-9]+)*"
_REFERENCE: Final = re.compile(rf"({NAME})(?:@([1-9]\d*))?")

#: Goes up when the engine itself gives another result for the same recipe.
ENGINE_VERSION: Final = 1


class RecipeError(Exception):
    """`code` is stable; the message is for people."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def _known_stage(value: Any) -> Any:
    if isinstance(value, str):
        value = {"stage": value}
    if not isinstance(value, dict):
        return value
    cls = STAGES.get(value.get("stage", ""))
    if cls is None:
        known = ", ".join(sorted(STAGES))
        raise ValueError(f"no stage {value.get('stage')!r}; there is {known}")
    return cls.model_validate(value)


type AnyStage = Annotated[
    SerializeAsAny[Stage],
    BeforeValidator(_known_stage),
    WithJsonSchema(
        {
            "type": "object",
            "title": "Stage",
            "description": "A stage and its parameters; `GET /stages` describes each one.",
            "properties": {"stage": {"type": "string"}, "enabled": {"type": "boolean"}},
            "required": ["stage"],
            "additionalProperties": True,
        }
    ),
]


class Recipe(Model):
    name: str = Field(default="unnamed", pattern=f"^{NAME}$", max_length=100)
    version: int = Field(default=1, ge=1)
    description: str = Field(default="", max_length=2000)
    stages: tuple[AnyStage, ...] = Field(default=(), max_length=50)

    @property
    def reference(self) -> str:
        return f"{self.name}@{self.version}"

    def digest(self, context: Context | None = None) -> str:
        """Two recipes with the same digest render the same, whatever they are called."""
        where = context or Context()
        active = [s.fingerprint(where) for s in self.stages if s.enabled]
        canonical = json.dumps([ENGINE_VERSION, active], sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode()).hexdigest()


#: In a document: a recipe by name, one written out on the spot, or none.
type RecipeChoice = Recipe | str | None


def find_recipe(recipes: list[Recipe], reference: str) -> Recipe:
    """By `name@version`, or the latest by its name alone."""
    match = _REFERENCE.fullmatch(reference)
    if match:
        versions = [r for r in recipes if r.name == match[1]]
        wanted = int(match[2]) if match[2] else max((r.version for r in versions), default=0)
        for recipe in versions:
            if recipe.version == wanted:
                return recipe
    raise RecipeError("recipe_not_found", f"there is no recipe {reference!r}")


class RecipeBook:
    """The recipes that come with zxanner, and the user's own beside them."""

    def __init__(self, folder: Path | None = None) -> None:
        self._own = folder
        self._folders = [Path(__file__).parent / "recipes", *([folder] if folder else [])]

    def all(self) -> list[Recipe]:
        """Every version, by name and then newest first."""
        found = [load_recipe(p) for f in self._folders for p in sorted(f.glob("*.yaml"))]
        return sorted(found, key=lambda r: (r.name, -r.version))

    def get(self, choice: RecipeChoice) -> Recipe:
        if isinstance(choice, Recipe):
            return choice
        if choice is None:
            return Recipe(name="original")
        return find_recipe(self.all(), choice)

    def save(self, recipe: Recipe) -> Recipe:
        """Stores a recipe as the next version of its name. One that changes nothing is not stored."""
        if self._own is None:
            raise RecipeError("recipes_read_only", "there is nowhere to store recipes")
        versions = [r for r in self.all() if r.name == recipe.name]
        if versions:
            latest = max(versions, key=lambda r: r.version)
            if (latest.stages, latest.description) == (recipe.stages, recipe.description):
                return latest
            recipe = recipe.model_copy(update={"version": latest.version + 1})
        else:
            recipe = recipe.model_copy(update={"version": 1})
        self._own.mkdir(parents=True, exist_ok=True)
        text = yaml.safe_dump(recipe.model_dump(mode="json"), sort_keys=False, allow_unicode=True)
        if not reads_back(text, recipe):
            raise RecipeError("recipe_invalid", "the recipe holds something that no file can")
        try:
            with (self._own / f"{recipe.reference}.yaml").open("x", encoding="utf-8") as file:
                file.write(text)
        except FileExistsError:
            raise RecipeError("recipe_conflict", f"{recipe.reference} was just stored") from None
        return recipe


def reads_back(text: str, model: Model) -> bool:
    """Whether a file with this text gives the same again. One that does not would spoil every list."""
    try:
        return type(model).model_validate(yaml.safe_load(text.encode().decode())) == model
    except (yaml.YAMLError, ValidationError, UnicodeError):
        return False


def load_recipe(path: Path) -> Recipe:
    stat = path.stat()
    return _load(path, stat.st_mtime_ns, stat.st_size)


@lru_cache(maxsize=1024)
def _load(path: Path, changed: int, size: int) -> Recipe:
    """Read once for each state of the file, since any use of a recipe by name looks at them all."""
    try:
        recipe = Recipe.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
    except (yaml.YAMLError, ValidationError) as error:
        raise RecipeError("recipe_invalid", f"{path.name}: {error}") from error
    if path.stem != recipe.reference:
        raise RecipeError("recipe_invalid", f"{path.name} holds {recipe.reference}")
    return recipe
