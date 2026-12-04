"""Attribute control charts: for counts of failing units (p) and defects (u).

Consumer-device lines mostly produce pass/fail results and defect counts
rather than continuous measurements. A **p-chart** follows the share of
failing units per sample (a shift, an hour, a batch); a **u-chart** follows
defects per unit. Samples may differ in size, so each point has its own
limits.

Limits are estimated from a baseline (``center=None``), or a center approved
earlier is given to monitor new samples against it.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Sequence


@dataclass(frozen=True)
class AttributePoint:
    value: float          # share failing (p) or defects per unit (u)
    size: int
    lcl: float
    ucl: float

    @property
    def out(self) -> bool:
        return self.value > self.ucl or self.value < self.lcl


def _check(counts: Sequence[float], sizes: Sequence[int]) -> None:
    if len(counts) != len(sizes) or not counts:
        raise ValueError("counts and sizes must be non-empty and the same length")
    if any(n <= 0 for n in sizes):
        raise ValueError("every sample size must be positive")
    if any(c < 0 for c in counts):
        raise ValueError("counts must not be negative")


def p_chart(failing: Sequence[int], sizes: Sequence[int], center: float | None = None
            ) -> tuple[float, list[AttributePoint]]:
    """Share of failing units per sample, with 3-sigma binomial limits."""
    _check(failing, sizes)
    if any(f > n for f, n in zip(failing, sizes)):
        raise ValueError("a sample has more failing units than units")
    p = sum(failing) / sum(sizes) if center is None else float(center)
    points = []
    for f, n in zip(failing, sizes):
        s = math.sqrt(p * (1 - p) / n)
        points.append(AttributePoint(f / n, n, max(0.0, p - 3 * s), min(1.0, p + 3 * s)))
    return p, points


def u_chart(defects: Sequence[int], units: Sequence[int], center: float | None = None
            ) -> tuple[float, list[AttributePoint]]:
    """Defects per unit per sample, with 3-sigma Poisson limits."""
    _check(defects, units)
    u = sum(defects) / sum(units) if center is None else float(center)
    points = []
    for d, n in zip(defects, units):
        s = math.sqrt(u / n)
        points.append(AttributePoint(d / n, n, max(0.0, u - 3 * s), u + 3 * s))
    return u, points
