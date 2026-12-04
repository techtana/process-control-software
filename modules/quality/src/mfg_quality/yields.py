"""Yield for serialized, tested production.

- **First-pass yield (FPY)** of a station: the share of units that passed
  every test there on their first attempt.
- **Final yield**: the share that eventually passed (after retests or rework).
- **Rolled throughput yield (RTY)**: the product of the stations' first-pass
  yields: the chance a unit goes through the whole line without a failure.
- **Defects per unit (DPU)** and a **Pareto** of defect codes.
"""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from dataclasses import dataclass
from typing import Iterable

from mfg_contracts import Defect, DefectStatus, TestResult


@dataclass(frozen=True)
class StationYield:
    station: str
    units: int
    first_pass: int
    final_pass: int

    @property
    def fpy(self) -> float:
        return self.first_pass / self.units if self.units else math.nan

    @property
    def final_yield(self) -> float:
        return self.final_pass / self.units if self.units else math.nan

    @property
    def retest_rate(self) -> float:
        """Share of units that needed more than one attempt."""
        return (self.units - self.first_pass) / self.units if self.units else math.nan


def station_yields(results: Iterable[TestResult], *, by: str = "tool_id"
                   ) -> dict[str, StationYield]:
    """Yield per station (``by="tool_id"``) or per test (``by="test_name"``)."""
    if by not in ("tool_id", "test_name"):
        raise ValueError("by must be 'tool_id' or 'test_name'")
    # station -> unit -> test -> {attempt: passed}
    seen: dict = defaultdict(lambda: defaultdict(lambda: defaultdict(dict)))
    for r in results:
        attempts = seen[getattr(r, by)][r.unit_id][r.test_name]
        attempts[r.attempt] = attempts.get(r.attempt, True) and r.passed
    out = {}
    for station, units in seen.items():
        first = final = 0
        for tests in units.values():
            first += all(att.get(1, False) for att in tests.values())
            final += all(att[max(att)] for att in tests.values())
        out[station] = StationYield(station, len(units), first, final)
    return dict(sorted(out.items()))


def rolled_throughput_yield(yields: Iterable[StationYield]) -> float:
    """Product of first-pass yields along the line."""
    rty = 1.0
    for y in yields:
        rty *= y.fpy
    return rty


def defects_per_unit(defects: Iterable[Defect], units_inspected: int, *,
                     count_false_calls: bool = False) -> float:
    """Defects found per unit inspected. False calls are left out by default."""
    if units_inspected <= 0:
        raise ValueError("units_inspected must be positive")
    n = sum(1 for d in defects if count_false_calls or d.status is not DefectStatus.FALSE_CALL)
    return n / units_inspected


def defect_pareto(defects: Iterable[Defect], *, by: str = "code",
                  count_false_calls: bool = False) -> list[tuple[str, int, float]]:
    """(value, count, cumulative share) by defect code or location, largest first."""
    if by not in ("code", "location", "tool_id"):
        raise ValueError("by must be 'code', 'location' or 'tool_id'")
    counts = Counter(getattr(d, by) or "-" for d in defects
                     if count_false_calls or d.status is not DefectStatus.FALSE_CALL)
    total = sum(counts.values())
    out, running = [], 0
    for value, n in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])):
        running += n
        out.append((value, n, running / total))
    return out
