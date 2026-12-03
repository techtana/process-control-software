"""Statistical process control on measurements.

Each chart follows one measured parameter in one context (a tool, a recipe,
or both). A point is the mean of a measurement's site values. Charts use
approved ``ControlLimits``: center and sigma, optional specification limits,
and the run rules in force.

Run rules (Western Electric):

    beyond_3s     one point beyond 3 sigma                         critical
    two_of_three  2 of 3 points beyond 2 sigma on one side          warning
    four_of_five  4 of 5 points beyond 1 sigma on one side          warning
    eight_side    8 points in a row on one side of the center       warning
    six_trend     6 points in a row rising, or falling              warning

A point outside the specification limits is a critical ``out_of_spec`` alarm
whether or not any rule is in force.

Limits are a change to the line, so setting them needs an approved change
request (``target_kind`` "control_limits", ``target_id`` the chart ID), used
once. Limits are usually estimated from a baseline period with
:func:`estimate_limits` and then approved.

Alarm IDs are built from the chart, the measurement and the rule, so feeding
the same measurements again (for example after a restart) raises nothing new.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from statistics import fmean
from typing import Callable, Iterable, Sequence

from mfg_contracts import (Alarm, ChangeRequest, ChangeStatus, ContractError, ControlLimits,
                           Measurement, Run, Severity)

LIMITS_KIND = "control_limits"
ALL_RULES = ("beyond_3s", "two_of_three", "four_of_five", "eight_side", "six_trend")
SOURCE = "spc"


class SpcError(ValueError):
    """An SPC rule was broken."""


def estimate_limits(values: Sequence[float]) -> tuple[float, float]:
    """Center and sigma from a baseline, with sigma from the average moving range.

    The moving range is used instead of the plain standard deviation so that
    a slow drift in the baseline does not widen the limits.
    """
    values = [float(v) for v in values]
    if len(values) < 20:
        raise SpcError(f"need at least 20 baseline points, got {len(values)}")
    mr = [abs(b - a) for a, b in zip(values, values[1:])]
    sigma = fmean(mr) / 1.128
    if sigma <= 0:
        raise SpcError("baseline has no variation")
    return fmean(values), sigma


def capability(values: Sequence[float], lsl: float | None, usl: float | None) -> dict:
    """Cpk (within sigma from moving range) and Ppk (overall sigma)."""
    values = [float(v) for v in values]
    if len(values) < 2:
        raise SpcError("need at least 2 values")
    mean = fmean(values)
    mr = [abs(b - a) for a, b in zip(values, values[1:])]
    s_within = fmean(mr) / 1.128
    s_overall = (sum((v - mean) ** 2 for v in values) / (len(values) - 1)) ** 0.5

    def index(s):
        sides = []
        if usl is not None:
            sides.append((usl - mean) / (3 * s))
        if lsl is not None:
            sides.append((mean - lsl) / (3 * s))
        return min(sides) if sides and s > 0 else None

    return {"n": len(values), "mean": mean, "sigma_within": s_within,
            "sigma_overall": s_overall, "cpk": index(s_within), "ppk": index(s_overall)}


@dataclass
class _Chart:
    limits: ControlLimits
    points: list[tuple[str, str, float]] = field(default_factory=list)   # (meas id, run id, z)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class SpcMonitor:
    """Keeps control charts and raises alarms.

    ``store`` is a record log; limits and alarms are kept in it. Chart points
    are not stored: they are rebuilt by observing the measurements again,
    which the collector can replay.
    """

    def __init__(self, store, *, clock: Callable[[], datetime] = _utc_now,
                 max_points: int = 500) -> None:
        self._store = store
        self._clock = clock
        self.max_points = max_points
        self._charts: dict[str, _Chart] = {}
        self._alarm_ids: set[str] = set()
        self._used_changes: set[str] = set()
        self.alarms: list[Alarm] = []
        for record in store:
            if isinstance(record, ControlLimits):
                self._charts[record.chart_id] = _Chart(record)
                self._used_changes.add(record.change_id)
            elif isinstance(record, Alarm):
                self._alarm_ids.add(record.alarm_id)
                self.alarms.append(record)

    def charts(self) -> tuple[ControlLimits, ...]:
        return tuple(c.limits for c in self._charts.values())

    def points(self, chart_id: str) -> tuple[float, ...]:
        """Chart values (not standardized), oldest first."""
        chart = self._charts[chart_id]
        lim = chart.limits
        return tuple(lim.center + z * lim.sigma for _, _, z in chart.points)

    def set_limits(self, *, chart_id: str, parameter: str, center: float, sigma: float,
                   change: ChangeRequest, tool_id: str | None = None,
                   recipe_id: str | None = None, lsl: float | None = None,
                   usl: float | None = None, rules: Iterable[str] = ALL_RULES) -> ControlLimits:
        """Approve limits for a chart. Replacing limits clears the chart's points."""
        rules = tuple(rules)
        unknown = sorted(set(rules) - set(ALL_RULES))
        if unknown:
            raise SpcError(f"unknown rules {unknown}; known rules are {list(ALL_RULES)}")
        if not isinstance(change, ChangeRequest) or change.status is not ChangeStatus.APPROVED:
            raise SpcError("an approved, not yet applied, change request is required")
        if (change.target_kind, change.target_id) != (LIMITS_KIND, chart_id):
            raise SpcError(f"change {change.change_id!r} is for {change.target_kind} "
                           f"{change.target_id!r}, not {LIMITS_KIND} {chart_id!r}")
        if change.change_id in self._used_changes:
            raise SpcError(f"change {change.change_id!r} has already been used")
        try:
            limits = ControlLimits(chart_id=chart_id, parameter=parameter, tool_id=tool_id,
                                   recipe_id=recipe_id, center=center, sigma=sigma, lsl=lsl,
                                   usl=usl, rules=rules, created_at=self._clock(),
                                   change_id=change.change_id)
        except ContractError as exc:
            raise SpcError(str(exc)) from exc
        self._store.append(limits)
        self._used_changes.add(change.change_id)
        self._charts[chart_id] = _Chart(limits)
        return limits

    def observe(self, measurement: Measurement, run: Run | None) -> list[Alarm]:
        """Add a measurement to every chart it belongs on; return new alarms.

        Measurements without a run (incoming inspection) are charted only on
        charts with no tool and no recipe.
        """
        new: list[Alarm] = []
        tool_id = run.tool_id if run else None
        recipe_id = run.recipe_id if run else None
        for chart in self._charts.values():
            lim = chart.limits
            if lim.parameter != measurement.parameter:
                continue
            if run is None and (lim.tool_id or lim.recipe_id):
                continue
            if run is not None and not lim.matches(measurement.parameter, tool_id, recipe_id):
                continue
            if any(mid == measurement.measurement_id for mid, _, _ in chart.points):
                continue
            x = measurement.mean
            chart.points.append((measurement.measurement_id,
                                 run.run_id if run else "", (x - lim.center) / lim.sigma))
            del chart.points[:-self.max_points]
            for rule, severity, text in self._violations(chart, x):
                alarm = Alarm(
                    alarm_id=f"SPC-{lim.chart_id}-{measurement.measurement_id}-{rule}",
                    source=SOURCE, severity=severity,
                    message=f"{lim.chart_id}: {measurement.parameter} = {x:.4g} ({text})",
                    raised_at=measurement.measured_at, tool_id=tool_id,
                    run_id=run.run_id if run else None, parameter=measurement.parameter)
                if alarm.alarm_id in self._alarm_ids:
                    continue
                self._store.append(alarm)
                self._alarm_ids.add(alarm.alarm_id)
                self.alarms.append(alarm)
                new.append(alarm)
        return new

    @staticmethod
    def _violations(chart: _Chart, x: float):
        lim = chart.limits
        z = [p[2] for p in chart.points]
        out = []
        if (lim.lsl is not None and x < lim.lsl) or (lim.usl is not None and x > lim.usl):
            out.append(("out_of_spec", Severity.CRITICAL,
                        f"outside specification [{lim.lsl}, {lim.usl}]"))
        rules = set(lim.rules)

        def last(n):
            return z[-n:] if len(z) >= n else None

        if "beyond_3s" in rules and abs(z[-1]) > 3:
            out.append(("beyond_3s", Severity.CRITICAL, "beyond 3 sigma"))
        if "two_of_three" in rules and (w := z[-3:]):
            for sign in (1, -1):
                if sign * w[-1] > 2 and sum(sign * v > 2 for v in w) >= 2:
                    out.append(("two_of_three", Severity.WARNING, "2 of 3 beyond 2 sigma"))
        if "four_of_five" in rules and (w := z[-5:]):
            for sign in (1, -1):
                if sign * w[-1] > 1 and sum(sign * v > 1 for v in w) >= 4:
                    out.append(("four_of_five", Severity.WARNING, "4 of 5 beyond 1 sigma"))
        if "eight_side" in rules and (w := last(8)):
            if all(v > 0 for v in w) or all(v < 0 for v in w):
                out.append(("eight_side", Severity.WARNING, "8 in a row on one side"))
        if "six_trend" in rules and (w := last(6)):
            steps = [b - a for a, b in zip(w, w[1:])]
            if all(s > 0 for s in steps) or all(s < 0 for s in steps):
                out.append(("six_trend", Severity.WARNING, "6 in a row trending"))
        return out
