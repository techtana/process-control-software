"""Master data: the shared list of tools, their parameters, and lots.

Every other record refers to tools and parameters by the names defined here,
so one name means one thing across all modules.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import Enum

from ._base import Record, require, require_id, utc


class ParameterKind(str, Enum):
    SETPOINT = "setpoint"        # a value a recipe sends to the tool
    SENSOR = "sensor"            # a time series the tool reports during a run
    MEASUREMENT = "measurement"  # a result measured on the material
    CONTEXT = "context"          # non-numeric configuration, e.g. a load port


@dataclass(frozen=True, kw_only=True)
class ParameterDef(Record):
    """One named quantity on a tool, with its unit and allowed range."""

    name: str
    kind: ParameterKind
    unit: str = ""
    lower: float | None = None
    upper: float | None = None
    description: str = ""

    def __post_init__(self) -> None:
        require_id(self.name, "ParameterDef.name")
        self._set("kind", ParameterKind(self.kind))
        if self.lower is not None and self.upper is not None:
            require(self.lower <= self.upper,
                    f"ParameterDef {self.name!r}: lower {self.lower} is above upper {self.upper}")

    def clip(self, value: float) -> float:
        """Return ``value`` limited to the allowed range."""
        if self.lower is not None:
            value = max(value, self.lower)
        if self.upper is not None:
            value = min(value, self.upper)
        return value

    def in_range(self, value: float) -> bool:
        return self.clip(value) == value


@dataclass(frozen=True, kw_only=True)
class ToolDef(Record):
    """One piece of equipment and the parameters it exposes."""

    tool_id: str
    tool_type: str
    chambers: tuple[str, ...] = ()
    parameters: tuple[ParameterDef, ...] = ()

    def __post_init__(self) -> None:
        require_id(self.tool_id, "ToolDef.tool_id")
        require_id(self.tool_type, "ToolDef.tool_type")
        self._set("chambers", tuple(self.chambers))
        self._set("parameters", tuple(self.parameters))
        names = [p.name for p in self.parameters]
        dup = sorted({n for n in names if names.count(n) > 1})
        require(not dup, f"ToolDef {self.tool_id!r}: duplicate parameter names {dup}")

    def parameter(self, name: str) -> ParameterDef:
        for p in self.parameters:
            if p.name == name:
                return p
        raise KeyError(f"tool {self.tool_id!r} has no parameter {name!r}")

    def names(self, kind: ParameterKind) -> tuple[str, ...]:
        """Parameter names of one kind, in definition order."""
        kind = ParameterKind(kind)
        return tuple(p.name for p in self.parameters if p.kind == kind)


@dataclass(frozen=True, kw_only=True)
class Lot(Record):
    """A unit of material that moves through the line together."""

    lot_id: str
    product_id: str
    created_at: datetime

    def __post_init__(self) -> None:
        require_id(self.lot_id, "Lot.lot_id")
        require_id(self.product_id, "Lot.product_id")
        self._set("created_at", utc(self.created_at, "Lot.created_at"))
