"""The stages a recipe is made of. Importing this package registers all of them."""

from typing import Any

from zxanner_core.stages import color, document, geometry, repair, tone
from zxanner_core.stages.base import STAGES, Context, Outcome, Result, Stage, StageReport

__all__ = [
    "STAGES",
    "Context",
    "Outcome",
    "Result",
    "Stage",
    "StageReport",
    "catalogue",
    "color",
    "document",
    "geometry",
    "repair",
    "tone",
]


def catalogue() -> list[dict[str, Any]]:
    """Every stage with the JSON Schema of its parameters: enough to build an editor from."""
    return [
        {
            "stage": name,
            "group": cls.group,
            "version": cls.version,
            "description": (cls.__doc__ or "").strip().splitlines()[0],
            "parameters": cls.model_json_schema(),
        }
        for name, cls in STAGES.items()
    ]
