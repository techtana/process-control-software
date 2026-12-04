"""Records for discrete, serialized manufacturing (boards, devices, assemblies).

In a consumer-device line every board and device carries a serial number.
Lots become work orders or build batches; the serial is what tests, defects,
components and field returns refer to.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime
from enum import Enum

from ._base import Record, require, require_id, utc


@dataclass(frozen=True, kw_only=True)
class Unit(Record):
    """One serialized item: a board, a sub-assembly or a finished device.

    ``lot_id`` is the work order or build batch it belongs to, if any.
    ``panel_id`` names the panel a board was built on before it was cut out.
    """

    unit_id: str
    product_id: str
    created_at: datetime
    lot_id: str | None = None
    panel_id: str | None = None

    def __post_init__(self) -> None:
        require_id(self.unit_id, "Unit.unit_id")
        require_id(self.product_id, "Unit.product_id")
        for name in ("lot_id", "panel_id"):
            if getattr(self, name) is not None:
                require_id(getattr(self, name), f"Unit.{name}")
        self._set("created_at", utc(self.created_at, "Unit.created_at"))


class ChildKind(str, Enum):
    UNIT = "unit"                  # a serialized sub-assembly (board, module)
    MATERIAL_LOT = "material_lot"  # a reel, tray or batch of components


@dataclass(frozen=True, kw_only=True)
class Assembly(Record):
    """Something went into a unit: a component lot or a serialized sub-assembly.

    ``position`` is where it went (a reference designator such as ``U12``, a
    feeder slot, or a screw position), so a field failure at one location can
    be traced to the component lot placed there.
    """

    parent_unit_id: str
    child_kind: ChildKind
    child_id: str
    assembled_at: datetime
    position: str = ""
    quantity: float = 1.0
    run_id: str | None = None

    def __post_init__(self) -> None:
        require_id(self.parent_unit_id, "Assembly.parent_unit_id")
        require_id(self.child_id, "Assembly.child_id")
        self._set("child_kind", ChildKind(self.child_kind))
        require(self.child_kind is not ChildKind.UNIT or self.child_id != self.parent_unit_id,
                "a unit cannot be assembled into itself")
        require(isinstance(self.quantity, (int, float)) and self.quantity > 0,
                "Assembly.quantity must be positive")
        self._set("quantity", float(self.quantity))
        if self.run_id is not None:
            require_id(self.run_id, "Assembly.run_id")
        self._set("assembled_at", utc(self.assembled_at, "Assembly.assembled_at"))


@dataclass(frozen=True, kw_only=True)
class TestResult(Record):
    """One test step on one unit: pass or fail, with the value and limits if any.

    ``attempt`` counts tries of the same test on the same unit (1 = first
    pass); retests after rework have higher attempts. When a value and limits
    are given, ``passed`` must agree with them.
    """

    __test__ = False                 # not a pytest test class

    result_id: str
    unit_id: str
    tool_id: str
    test_name: str
    passed: bool
    tested_at: datetime
    value: float | None = None
    lsl: float | None = None
    usl: float | None = None
    unit: str = ""
    attempt: int = 1
    run_id: str | None = None

    def __post_init__(self) -> None:
        for name in ("result_id", "unit_id", "tool_id", "test_name"):
            require_id(getattr(self, name), f"TestResult.{name}")
        require(isinstance(self.passed, bool), "TestResult.passed must be True or False")
        require(isinstance(self.attempt, int) and not isinstance(self.attempt, bool)
                and self.attempt >= 1, "TestResult.attempt must be an integer >= 1")
        for name in ("value", "lsl", "usl"):
            v = getattr(self, name)
            if v is not None:
                require(isinstance(v, (int, float)) and not isinstance(v, bool)
                        and math.isfinite(v), f"TestResult.{name} must be a finite number")
                self._set(name, float(v))
        if self.lsl is not None and self.usl is not None:
            require(self.lsl <= self.usl, "TestResult: lsl is above usl")
        if self.value is not None and (self.lsl is not None or self.usl is not None):
            inside = ((self.lsl is None or self.value >= self.lsl)
                      and (self.usl is None or self.value <= self.usl))
            require(inside == self.passed,
                    f"test {self.result_id!r}: passed={self.passed} disagrees with value "
                    f"{self.value} and limits [{self.lsl}, {self.usl}]")
        if self.run_id is not None:
            require_id(self.run_id, "TestResult.run_id")
        self._set("tested_at", utc(self.tested_at, "TestResult.tested_at"))


class DefectStatus(str, Enum):
    OPEN = "open"
    REPAIRED = "repaired"
    SCRAPPED = "scrapped"
    FALSE_CALL = "false_call"      # the inspection was wrong; nothing to fix


@dataclass(frozen=True, kw_only=True)
class Defect(Record):
    """A defect found on a unit by inspection or test, and what became of it.

    Closing a defect (repaired, scrapped, false call) is a new copy with the
    same ``defect_id``, ``closed_by`` and ``closed_at``.
    """

    defect_id: str
    unit_id: str
    tool_id: str
    code: str
    found_at: datetime
    location: str = ""
    run_id: str | None = None
    status: DefectStatus = DefectStatus.OPEN
    closed_by: str | None = None
    closed_at: datetime | None = None
    note: str = ""

    def __post_init__(self) -> None:
        for name in ("defect_id", "unit_id", "tool_id", "code"):
            require_id(getattr(self, name), f"Defect.{name}")
        self._set("status", DefectStatus(self.status))
        self._set("found_at", utc(self.found_at, "Defect.found_at"))
        if self.run_id is not None:
            require_id(self.run_id, "Defect.run_id")
        closed = self.status is not DefectStatus.OPEN
        if self.closed_at is not None:
            self._set("closed_at", utc(self.closed_at, "Defect.closed_at"))
        require(closed == (self.closed_at is not None and self.closed_by is not None),
                f"defect {self.defect_id!r}: closed_by and closed_at must be set exactly "
                "when it is closed")
        if closed:
            require(self.closed_at >= self.found_at,
                    f"defect {self.defect_id!r} is closed before it is found")


@dataclass(frozen=True, kw_only=True)
class UnitRun(Record):
    """A unit went through a run. Written by collection from ``Run.unit_ids``."""

    unit_id: str
    run_id: str

    def __post_init__(self) -> None:
        require_id(self.unit_id, "UnitRun.unit_id")
        require_id(self.run_id, "UnitRun.run_id")
