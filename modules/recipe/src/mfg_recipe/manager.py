"""The recipe manager.

It is the only place a tool's settings come from. It holds every version of
every recipe, knows which version is released, and holds the current
adjustment for each tool. Anything that changes what a tool will run needs an
approved change request, and each change request can be used once.

What needs which change request (``target_kind``, ``target_id``):

    release or roll back a version   "recipe"             "<recipe_id>@<version>"
    retire the released version      "recipe"             "<recipe_id>@<version>"
    set adjustment limits            "adjustment_limits"  "<recipe_id>"
    apply an adjustment              "adjustment"         "<adjustment_id>"

Creating a draft needs no change request, because a draft cannot run.

State is kept as an append-only log of records and rebuilt from it on start.
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable, Iterable, Mapping

from mfg_contracts import (AdjustmentLimits, ChangeRequest, ChangeStatus, ContractError,
                           ParameterKind, RecipeAdjustment, RecipeStatus, RecipeVersion,
                           ToolDef)

RECIPE_KIND = "recipe"
LIMITS_KIND = "adjustment_limits"
ADJUSTMENT_KIND = "adjustment"


class RecipeError(ValueError):
    """A recipe-management rule was broken."""


@dataclass(frozen=True)
class Dispatch:
    """What one tool should run for one recipe right now."""

    tool_id: str
    recipe: RecipeVersion
    adjustment: RecipeAdjustment | None
    setpoints: Mapping[str, float]     # recipe setpoints with the adjustment added


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class RecipeManager:
    """Holds recipes and decides what each tool runs.

    ``store`` is a record log from ``mfg_contracts``. ``tools`` is the master
    data: a recipe can only be written for a tool type that appears in it, and
    is checked against that type's setpoints, ranges and sensors.
    """

    def __init__(self, store, tools: Iterable[ToolDef], *,
                 clock: Callable[[], datetime] = _utc_now) -> None:
        self._store = store
        self._clock = clock
        self._tools = {t.tool_id: t for t in tools}
        self._history: dict[tuple[str, int], list[RecipeVersion]] = {}
        self._released: dict[str, list[int]] = {}      # recipe_id -> release order
        self._limits: dict[str, AdjustmentLimits] = {}
        self._used_changes: set[str] = set()       # by versions and limits (few)
        # Versions and limits are few and kept in memory; adjustments, one per
        # lot under control, are looked up in the store.
        for record in (*store.find(RecipeVersion), *store.find(AdjustmentLimits)):
            self._absorb(record)

    # ----- reading -----

    def recipe_ids(self) -> tuple[str, ...]:
        """Every recipe that has at least one version, sorted."""
        return tuple(sorted({rid for rid, _ in self._history}))

    def get(self, recipe_id: str, version: int) -> RecipeVersion:
        """The current state of one version."""
        try:
            return self._history[(recipe_id, version)][-1]
        except KeyError:
            raise RecipeError(f"no recipe {recipe_id!r} version {version}") from None

    def versions(self, recipe_id: str) -> tuple[RecipeVersion, ...]:
        """Current state of every version of a recipe, oldest first."""
        return tuple(h[-1] for (rid, _), h in sorted(self._history.items()) if rid == recipe_id)

    def history(self, recipe_id: str, version: int) -> tuple[RecipeVersion, ...]:
        """Every recorded state of one version, oldest first."""
        self.get(recipe_id, version)
        return tuple(self._history[(recipe_id, version)])

    def released(self, recipe_id: str) -> RecipeVersion | None:
        """The version that tools run now, or None."""
        for v in self.versions(recipe_id):
            if v.status is RecipeStatus.RELEASED:
                return v
        return None

    def limits(self, recipe_id: str) -> AdjustmentLimits | None:
        return self._limits.get(recipe_id)

    def adjustment(self, tool_id: str, recipe_id: str) -> RecipeAdjustment | None:
        """The adjustment in force for a tool, or None.

        An adjustment belongs to one recipe version. When another version is
        released, earlier adjustments no longer apply.
        """
        adj = self._store.latest(RecipeAdjustment, tool_id=tool_id, recipe_id=recipe_id)
        current = self.released(recipe_id)
        if adj is None or current is None or adj.recipe_version != current.version:
            return None
        return adj

    def dispatch(self, tool_id: str, recipe_id: str) -> Dispatch:
        """What ``tool_id`` should run for ``recipe_id`` right now."""
        tool = self._tool(tool_id)
        recipe = self.released(recipe_id)
        if recipe is None:
            raise RecipeError(f"recipe {recipe_id!r} has no released version")
        if recipe.tool_type != tool.tool_type:
            raise RecipeError(f"recipe {recipe_id!r} is for tool type {recipe.tool_type!r}; "
                              f"tool {tool_id!r} is a {tool.tool_type!r}")
        adj = self.adjustment(tool_id, recipe_id)
        setpoints = adj.apply(recipe) if adj is not None else dict(recipe.setpoints)
        return Dispatch(tool_id=tool_id, recipe=recipe, adjustment=adj, setpoints=setpoints)

    # ----- writing -----

    def create_draft(self, *, recipe_id: str, tool_type: str, setpoints: Mapping[str, float],
                     created_by: str, context: Mapping[str, str] | None = None,
                     collection: Iterable[str] = ()) -> RecipeVersion:
        """Add the next version of a recipe as a draft."""
        existing = self.versions(recipe_id)
        if existing and existing[0].tool_type != tool_type:
            raise RecipeError(f"recipe {recipe_id!r} is for tool type "
                              f"{existing[0].tool_type!r}, not {tool_type!r}")
        try:
            draft = RecipeVersion(
                recipe_id=recipe_id, version=len(existing) + 1, tool_type=tool_type,
                setpoints=setpoints, context=context or {}, collection=tuple(collection),
                created_at=self._clock(), created_by=created_by)
        except ContractError as exc:
            raise RecipeError(str(exc)) from exc
        self._check_against_tools(draft)
        self._write(draft)
        return draft

    def release(self, recipe_id: str, version: int, change: ChangeRequest) -> RecipeVersion:
        """Make one version the version tools run.

        The version may be a draft or a retired one. The version released
        until now is retired under the same change request.
        """
        target = self.get(recipe_id, version)
        if target.status is RecipeStatus.RELEASED:
            raise RecipeError(f"recipe {target.ref} is already released")
        self._check_change(change, RECIPE_KIND, target.ref)
        self._check_against_tools(target)
        records = []
        current = self.released(recipe_id)
        if current is not None:
            records.append(dataclasses.replace(current, status=RecipeStatus.RETIRED,
                                               change_id=change.change_id))
        new = dataclasses.replace(target, status=RecipeStatus.RELEASED,
                                  change_id=change.change_id)
        self._write(*records, new)
        return new

    def rollback(self, recipe_id: str, change: ChangeRequest) -> RecipeVersion:
        """Go back to the version that was released before the current one.

        The change request must name the version being restored.
        """
        current = self.released(recipe_id)
        order = self._released.get(recipe_id, [])
        if current is None or len(order) < 2:
            raise RecipeError(f"recipe {recipe_id!r} has no earlier release to go back to")
        return self.release(recipe_id, order[-2], change)

    def retire(self, recipe_id: str, change: ChangeRequest) -> RecipeVersion:
        """Withdraw the released version without releasing another."""
        current = self.released(recipe_id)
        if current is None:
            raise RecipeError(f"recipe {recipe_id!r} has no released version")
        self._check_change(change, RECIPE_KIND, current.ref)
        retired = dataclasses.replace(current, status=RecipeStatus.RETIRED,
                                      change_id=change.change_id)
        self._write(retired)
        return retired

    def set_limits(self, recipe_id: str, max_offset: Mapping[str, float],
                   change: ChangeRequest) -> AdjustmentLimits:
        """Set how far adjustments may move each setpoint of a recipe."""
        versions = self.versions(recipe_id)
        if not versions:
            raise RecipeError(f"no recipe {recipe_id!r}")
        unknown = sorted(set(max_offset) - set(versions[-1].setpoints))
        if unknown:
            raise RecipeError(f"limits name setpoints the recipe does not have: {unknown}")
        self._check_change(change, LIMITS_KIND, recipe_id)
        try:
            limits = AdjustmentLimits(recipe_id=recipe_id, max_offset=max_offset,
                                      created_at=self._clock(), change_id=change.change_id)
        except ContractError as exc:
            raise RecipeError(str(exc)) from exc
        self._write(limits)
        return limits

    def adjust(self, adjustment: RecipeAdjustment, change: ChangeRequest) -> Dispatch:
        """Put an adjustment in force for one tool.

        It replaces the tool's previous adjustment for that recipe. It is
        refused, and nothing changes, if it is for a version that is not
        released, moves a setpoint further than the approved limits, or would
        take a setpoint outside the tool's range.
        """
        if not isinstance(adjustment, RecipeAdjustment):
            raise RecipeError("adjust() needs a RecipeAdjustment record")
        if self._store.count(RecipeAdjustment, adjustment_id=adjustment.adjustment_id):
            raise RecipeError(f"adjustment {adjustment.adjustment_id!r} already exists")
        tool = self._tool(adjustment.tool_id)
        recipe = self.released(adjustment.recipe_id)
        if recipe is None or recipe.version != adjustment.recipe_version:
            now = f"version {recipe.version}" if recipe else "nothing"
            raise RecipeError(
                f"adjustment {adjustment.adjustment_id!r} is for {adjustment.recipe_id!r} "
                f"version {adjustment.recipe_version}, but {now} is released")
        if recipe.tool_type != tool.tool_type:
            raise RecipeError(f"tool {tool.tool_id!r} does not run recipe {recipe.recipe_id!r}")
        limits = self._limits.get(recipe.recipe_id)
        if limits is None:
            raise RecipeError(f"recipe {recipe.recipe_id!r} has no approved adjustment limits")
        over = limits.violations(adjustment.offsets)
        if over:
            detail = ", ".join(f"{k}: {v:+g} (limit {limits.max_offset.get(k, 0.0):g})"
                               for k, v in sorted(over.items()))
            raise RecipeError(f"adjustment {adjustment.adjustment_id!r} exceeds the approved "
                              f"limits: {detail}")
        try:
            setpoints = adjustment.apply(recipe)
        except ContractError as exc:
            raise RecipeError(str(exc)) from exc
        outside = sorted(k for k, v in setpoints.items() if not tool.parameter(k).in_range(v))
        if outside:
            raise RecipeError(f"adjustment {adjustment.adjustment_id!r} would take "
                              f"{outside} outside the range of tool {tool.tool_id!r}")
        if adjustment.change_id != change.change_id:
            raise RecipeError(f"adjustment {adjustment.adjustment_id!r} names change "
                              f"{adjustment.change_id!r}, not {change.change_id!r}")
        self._check_change(change, ADJUSTMENT_KIND, adjustment.adjustment_id)
        self._write(adjustment)
        return Dispatch(tool_id=tool.tool_id, recipe=recipe, adjustment=adjustment,
                        setpoints=setpoints)

    # ----- internals -----

    def _tool(self, tool_id: str) -> ToolDef:
        try:
            return self._tools[tool_id]
        except KeyError:
            raise RecipeError(f"unknown tool {tool_id!r}") from None

    def _check_against_tools(self, recipe: RecipeVersion) -> None:
        tools = [t for t in self._tools.values() if t.tool_type == recipe.tool_type]
        if not tools:
            raise RecipeError(f"no tool of type {recipe.tool_type!r} in the master data")
        for tool in tools:
            expected = set(tool.names(ParameterKind.SETPOINT))
            if set(recipe.setpoints) != expected:
                missing = sorted(expected - set(recipe.setpoints))
                extra = sorted(set(recipe.setpoints) - expected)
                raise RecipeError(f"recipe {recipe.ref} does not match the setpoints of tool "
                                  f"{tool.tool_id!r}: missing {missing}, unknown {extra}")
            outside = sorted(k for k, v in recipe.setpoints.items()
                             if not tool.parameter(k).in_range(v))
            if outside:
                raise RecipeError(f"recipe {recipe.ref} sets {outside} outside the range of "
                                  f"tool {tool.tool_id!r}")
            unknown = sorted(set(recipe.collection) - set(tool.names(ParameterKind.SENSOR)))
            if unknown:
                raise RecipeError(f"recipe {recipe.ref} collects sensors tool "
                                  f"{tool.tool_id!r} does not have: {unknown}")

    def _check_change(self, change: ChangeRequest, kind: str, target_id: str) -> None:
        if not isinstance(change, ChangeRequest):
            raise RecipeError("an approved change request is required")
        if change.status is not ChangeStatus.APPROVED:
            raise RecipeError(f"change {change.change_id!r} is {change.status.value}; "
                              "it must be approved and not yet applied")
        if (change.target_kind, change.target_id) != (kind, target_id):
            raise RecipeError(
                f"change {change.change_id!r} is for {change.target_kind} "
                f"{change.target_id!r}, not {kind} {target_id!r}")
        if (change.change_id in self._used_changes
                or self._store.count(RecipeAdjustment, change_id=change.change_id)):
            raise RecipeError(f"change {change.change_id!r} has already been used")

    def _write(self, *records) -> None:
        self._store.append(*records)
        for record in records:
            self._absorb(record)

    def _absorb(self, record) -> None:
        if isinstance(record, RecipeVersion):
            self._history.setdefault(record.key, []).append(record)
            if record.status is RecipeStatus.RELEASED:
                self._released.setdefault(record.recipe_id, []).append(record.version)
            if record.change_id is not None:
                self._used_changes.add(record.change_id)
        elif isinstance(record, AdjustmentLimits):
            self._limits[record.recipe_id] = record
            self._used_changes.add(record.change_id)
