"""Recipes: what is sent to a tool, and adjustments on top of it."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Mapping

from ._base import Record, frozen_map, require, require_id, utc


class RecipeStatus(str, Enum):
    DRAFT = "draft"
    RELEASED = "released"
    RETIRED = "retired"


@dataclass(frozen=True, kw_only=True)
class RecipeVersion(Record):
    """One immutable version of a recipe for a type of tool.

    ``setpoints`` are the numeric process parameters. ``context`` holds
    non-numeric configuration such as how material is loaded and unloaded.
    ``collection`` names the sensors the tool should report for each run.
    A released or retired version must name the change request that released it.
    """

    recipe_id: str
    version: int
    tool_type: str
    setpoints: Mapping[str, float]
    context: Mapping[str, str] = field(default_factory=dict)
    collection: tuple[str, ...] = ()
    status: RecipeStatus = RecipeStatus.DRAFT
    created_at: datetime
    created_by: str
    change_id: str | None = None

    def __post_init__(self) -> None:
        require_id(self.recipe_id, "RecipeVersion.recipe_id")
        require_id(self.tool_type, "RecipeVersion.tool_type")
        require_id(self.created_by, "RecipeVersion.created_by")
        require(isinstance(self.version, int) and not isinstance(self.version, bool)
                and self.version >= 1, "RecipeVersion.version must be an integer >= 1")
        self._set("setpoints", frozen_map(self.setpoints, "RecipeVersion.setpoints", float))
        self._set("context", frozen_map(self.context, "RecipeVersion.context", str))
        self._set("collection", tuple(self.collection))
        self._set("status", RecipeStatus(self.status))
        self._set("created_at", utc(self.created_at, "RecipeVersion.created_at"))
        if self.change_id is not None:
            require_id(self.change_id, "RecipeVersion.change_id")
        if self.status is not RecipeStatus.DRAFT:
            require(self.change_id is not None,
                    f"recipe {self.recipe_id!r} v{self.version}: status "
                    f"{self.status.value!r} needs a change_id")

    @property
    def key(self) -> tuple[str, int]:
        return (self.recipe_id, self.version)

    @property
    def ref(self) -> str:
        """Name of this version as a change-request target, e.g. ``ETCH-A@2``."""
        return f"{self.recipe_id}@{self.version}"


@dataclass(frozen=True, kw_only=True)
class RecipeAdjustment(Record):
    """Offsets added to a recipe version's setpoints for one tool.

    This is how process control acts on the line: it never edits a recipe, it
    asks recipe management to apply offsets. Every adjustment names its change
    request, without exception.
    """

    adjustment_id: str
    recipe_id: str
    recipe_version: int
    tool_id: str
    offsets: Mapping[str, float]
    source: str                  # the module or person that produced it
    created_at: datetime
    change_id: str

    def __post_init__(self) -> None:
        for name in ("adjustment_id", "recipe_id", "tool_id", "source", "change_id"):
            require_id(getattr(self, name), f"RecipeAdjustment.{name}")
        self._set("offsets", frozen_map(self.offsets, "RecipeAdjustment.offsets", float))
        self._set("created_at", utc(self.created_at, "RecipeAdjustment.created_at"))

    def apply(self, recipe: RecipeVersion) -> dict[str, float]:
        """Setpoints of ``recipe`` with these offsets added."""
        require((self.recipe_id, self.recipe_version) == recipe.key,
                f"adjustment {self.adjustment_id!r} is for recipe "
                f"{self.recipe_id!r} v{self.recipe_version}, not "
                f"{recipe.recipe_id!r} v{recipe.version}")
        unknown = sorted(set(self.offsets) - set(recipe.setpoints))
        require(not unknown,
                f"adjustment {self.adjustment_id!r} offsets unknown setpoints {unknown}")
        return {k: v + self.offsets.get(k, 0.0) for k, v in recipe.setpoints.items()}


@dataclass(frozen=True, kw_only=True)
class AdjustmentLimits(Record):
    """How far adjustments may move each setpoint of a recipe.

    These are the limits a person approves in advance. Inside them, process
    control may adjust without a person reviewing each move. A setpoint that
    is not listed may not be adjusted at all.
    """

    recipe_id: str
    max_offset: Mapping[str, float]
    created_at: datetime
    change_id: str

    def __post_init__(self) -> None:
        require_id(self.recipe_id, "AdjustmentLimits.recipe_id")
        require_id(self.change_id, "AdjustmentLimits.change_id")
        self._set("max_offset", frozen_map(self.max_offset, "AdjustmentLimits.max_offset", float))
        negative = sorted(k for k, v in self.max_offset.items() if v < 0)
        require(not negative, f"AdjustmentLimits: negative limits for {negative}")
        self._set("created_at", utc(self.created_at, "AdjustmentLimits.created_at"))

    def violations(self, offsets: Mapping[str, float]) -> dict[str, float]:
        """Offsets that exceed their limit, by setpoint name."""
        return {k: v for k, v in offsets.items()
                if abs(v) > self.max_offset.get(k, 0.0) + 1e-12}
