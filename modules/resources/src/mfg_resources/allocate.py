"""Share a budget and tool time across teams' requests, and time material orders.

Procurement, purchasing and inventory belong in the site's ERP; this module
does the part ERPs do badly: deciding which of many engineering requests
(experiments, repairs, qualifications) get the money, material and tool time
this period, and saying why for each one.

Rules, in order:

1. **Mandatory** requests (safety, compliance, line-down repairs) are funded
   first, whatever they cost. If they do not fit, the allocation says so
   rather than dropping one.
2. **Team floor.** Each team is guaranteed ``team_floor`` of the remaining
   budget for its best requests, so a large team cannot crowd out a small one.
3. **Value.** What is left goes to the highest value per unit of cost.

A request is funded only if its money, every tool's hours and every material
fit in what is left. Ties are broken by request ID, so the result is
reproducible.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Iterable, Mapping


@dataclass(frozen=True)
class Request:
    request_id: str
    team: str
    purpose: str
    cost: float                                  # money
    value: float                                 # agreed benefit score, higher is better
    tool_hours: Mapping[str, float] = field(default_factory=dict)
    materials: Mapping[str, float] = field(default_factory=dict)
    mandatory: bool = False
    needed_by: date | None = None

    def __post_init__(self) -> None:
        if self.cost < 0 or self.value < 0:
            raise ValueError(f"request {self.request_id!r}: cost and value must not be negative")
        if any(v < 0 for v in (*self.tool_hours.values(), *self.materials.values())):
            raise ValueError(f"request {self.request_id!r}: hours and quantities must not be negative")


@dataclass
class Allocation:
    funded: list[Request]
    deferred: list[tuple[Request, str]]
    budget_left: float
    tool_hours_left: dict[str, float]
    materials_left: dict[str, float]
    warnings: list[str]

    def by_team(self) -> dict[str, float]:
        out: dict[str, float] = {}
        for r in self.funded:
            out[r.team] = out.get(r.team, 0.0) + r.cost
        return dict(sorted(out.items()))


def allocate(requests: Iterable[Request], budget: float, tool_hours: Mapping[str, float],
             materials: Mapping[str, float] | None = None, *,
             team_floor: float = 0.1) -> Allocation:
    requests = sorted(requests, key=lambda r: r.request_id)
    ids = [r.request_id for r in requests]
    if len(ids) != len(set(ids)):
        raise ValueError("request IDs must be unique")
    budget_left = float(budget)
    hours = {k: float(v) for k, v in tool_hours.items()}
    stock = {k: float(v) for k, v in (materials or {}).items()}
    funded: list[Request] = []
    warnings: list[str] = []
    reasons: dict[str, str] = {}

    def shortfall(r: Request) -> str | None:
        if r.cost > budget_left + 1e-9:
            return f"needs {r.cost:g}, {budget_left:g} left"
        for tool, h in r.tool_hours.items():
            if h > hours.get(tool, 0.0) + 1e-9:
                return f"needs {h:g} h on {tool}, {hours.get(tool, 0.0):g} h left"
        for m, q in r.materials.items():
            if q > stock.get(m, 0.0) + 1e-9:
                return f"needs {q:g} of {m}, {stock.get(m, 0.0):g} left"
        return None

    def take(r: Request) -> None:
        nonlocal budget_left
        budget_left -= r.cost
        for tool, h in r.tool_hours.items():
            hours[tool] = hours.get(tool, 0.0) - h
        for m, q in r.materials.items():
            stock[m] = stock.get(m, 0.0) - q
        funded.append(r)

    # 1. mandatory
    for r in (r for r in requests if r.mandatory):
        problem = shortfall(r)
        if problem:
            warnings.append(f"mandatory request {r.request_id} does not fit ({problem}); "
                            "funded anyway, resources are overcommitted")
        take(r)

    def density(r: Request) -> float:
        return r.value / r.cost if r.cost > 0 else math.inf

    optional = sorted((r for r in requests if not r.mandatory),
                      key=lambda r: (-density(r), r.request_id))
    # 2. team floor
    floor = team_floor * max(budget_left, 0.0)
    teams = sorted({r.team for r in optional})
    for team in teams:
        spent = 0.0
        for r in (r for r in optional if r.team == team):
            if r in funded or spent + r.cost > floor + 1e-9:
                continue
            if shortfall(r) is None:
                take(r)
                spent += r.cost
    # 3. value
    for r in optional:
        if r in funded:
            continue
        problem = shortfall(r)
        if problem is None:
            take(r)
        else:
            reasons[r.request_id] = problem
    deferred = [(r, reasons.get(r.request_id, "not reached")) for r in requests if r not in funded]
    return Allocation(funded=funded, deferred=deferred, budget_left=budget_left,
                      tool_hours_left=hours, materials_left=stock, warnings=warnings)


def order_dates(requests: Iterable[Request], lead_time_days: Mapping[str, int],
                stock: Mapping[str, float] | None = None, *,
                safety_days: int = 7) -> dict[str, tuple[date, float]]:
    """Latest date to order each material, and how much, for funded requests.

    For each material the quantity is what the requests need minus stock on
    hand; the date is the earliest ``needed_by`` among them, less the lead
    time and a safety margin. Requests without ``needed_by`` are ignored.
    """
    stock = dict(stock or {})
    need: dict[str, list[tuple[date, float]]] = {}
    for r in requests:
        if r.needed_by is None:
            continue
        for m, q in r.materials.items():
            need.setdefault(m, []).append((r.needed_by, q))
    out = {}
    for m, items in sorted(need.items()):
        if m not in lead_time_days:
            raise ValueError(f"no lead time for material {m!r}")
        shortage = sum(q for _, q in items) - stock.get(m, 0.0)
        if shortage <= 0:
            continue
        first = min(d for d, _ in items)
        out[m] = (first - timedelta(days=lead_time_days[m] + safety_days), shortage)
    return out
