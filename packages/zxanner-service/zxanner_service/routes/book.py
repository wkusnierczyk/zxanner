"""Presets, recipes and stages."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Path
from pydantic import BaseModel, Field
from zxanner_core.preset import Intent, Preset, PresetOutput
from zxanner_core.recipe import NAME, AnyStage, Recipe, RecipeChoice
from zxanner_core.stages import catalogue
from zxanner_device.options import OptionValue

from zxanner_service.state import Shared

router = APIRouter()


Name = Annotated[str, Path(pattern=f"^{NAME}$", max_length=80)]


class PresetInfo(BaseModel):
    preset: Preset
    #: Comes with zxanner. Saving it makes a copy of one's own that takes its place.
    built_in: bool


class PresetBody(BaseModel):
    """A preset without its name, which is in the address, and its version, which is counted."""

    description: str = Field(default="", max_length=2000)
    intent: Intent
    recipe: RecipeChoice = None
    output: PresetOutput = Field(default_factory=PresetOutput)
    pins: dict[str, dict[str, OptionValue]] = {}


class RecipeBody(BaseModel):
    description: str = Field(default="", max_length=2000)
    stages: list[AnyStage] = Field(default=[], max_length=50)


class StageInfo(BaseModel):
    stage: str
    group: str
    version: int
    description: str
    #: JSON Schema of the parameters, enough to draw an editor from.
    parameters: dict[str, Any]


@router.get("/presets", tags=["presets"])
async def list_presets(state: Shared) -> list[PresetInfo]:
    book = state.app.presets
    return [PresetInfo(preset=p, built_in=book.is_built_in(p.name)) for p in book.all()]


@router.get("/presets/{name}", tags=["presets"])
async def get_preset(name: str, state: Shared) -> PresetInfo:
    book = state.app.presets
    return PresetInfo(preset=book.get(name), built_in=book.is_built_in(name))


@router.put("/presets/{name}", tags=["presets"])
async def save_preset(name: Name, body: PresetBody, state: Shared) -> Preset:
    """Saves a preset as the next version of its name."""
    state.app.recipes.get(body.recipe)
    return state.app.presets.save(Preset(name=name, **dict(body)))


@router.delete("/presets/{name}", status_code=204, tags=["presets"])
async def delete_preset(name: str, state: Shared) -> None:
    """Removes one's own preset. A built-in one of the same name shows again."""
    state.app.presets.delete(name)


@router.get("/recipes", tags=["recipes"])
async def list_recipes(state: Shared) -> list[Recipe]:
    """Every version, by name and then newest first."""
    return state.app.recipes.all()


@router.put("/recipes/{name}", tags=["recipes"])
async def save_recipe(name: Name, body: RecipeBody, state: Shared) -> Recipe:
    """Saves a recipe as the next version of its name. Earlier versions stay as they are."""
    recipe = Recipe(name=name, description=body.description, stages=tuple(body.stages))
    return state.app.recipes.save(recipe)


@router.get("/stages", tags=["recipes"])
async def list_stages() -> list[StageInfo]:
    """The stages a recipe can be made of."""
    return [StageInfo.model_validate(entry) for entry in catalogue()]
