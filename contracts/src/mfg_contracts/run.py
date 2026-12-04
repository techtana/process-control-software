"""Runs: one lot processed once on one tool."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Mapping

from ._base import Record, frozen_map, require, require_id, utc


@dataclass(frozen=True, kw_only=True)
class Run(Record):
    """The record every measurement, trace and alarm joins on.

    ``setpoints_recommended`` is what the recipe plus any adjustment asked for.
    ``setpoints_used`` is what the tool actually applied. They differ when the
    tool limits a value or an operator overrides it, and that difference is
    kept because control and diagnosis both need it.
    """

    run_id: str
    lot_id: str
    tool_id: str
    chamber: str | None = None
    recipe_id: str
    recipe_version: int
    adjustment_id: str | None = None
    setpoints_recommended: Mapping[str, float]
    setpoints_used: Mapping[str, float]
    started_at: datetime
    ended_at: datetime
    context: Mapping[str, str] = field(default_factory=dict)
    unit_ids: tuple[str, ...] = ()       # serials processed in this run, if serialized

    def __post_init__(self) -> None:
        for name in ("run_id", "lot_id", "tool_id", "recipe_id"):
            require_id(getattr(self, name), f"Run.{name}")
        self._set("setpoints_recommended",
                  frozen_map(self.setpoints_recommended, "Run.setpoints_recommended", float))
        self._set("setpoints_used",
                  frozen_map(self.setpoints_used, "Run.setpoints_used", float))
        require(set(self.setpoints_recommended) == set(self.setpoints_used),
                f"run {self.run_id!r}: recommended and used setpoints name different parameters")
        self._set("context", frozen_map(self.context, "Run.context", str))
        self._set("unit_ids", tuple(self.unit_ids))
        for u in self.unit_ids:
            require_id(u, "Run.unit_ids item")
        require(len(set(self.unit_ids)) == len(self.unit_ids),
                f"run {self.run_id!r} names a unit twice")
        self._set("started_at", utc(self.started_at, "Run.started_at"))
        self._set("ended_at", utc(self.ended_at, "Run.ended_at"))
        require(self.ended_at >= self.started_at, f"run {self.run_id!r} ends before it starts")
