"""Statistical process control on measurements and station test results.

Each chart follows one parameter in one context (a tool, a recipe, or both).
Charts use approved ``ControlLimits``: center and sigma, optional
specification limits, and the run rules in force. What a point is depends on
the chart's ``source``:

    measurement      the mean of a ``Measurement``'s site values
    test_value       the value of one unit's first-attempt ``TestResult``
    test_fail_share  the share of units failing a test in one time window
                     (a p-chart)

Only first attempts are charted from test results: a retest after rework
says how the repair went, not how the station runs.

Fail-share windows are aligned to whole multiples of ``window_minutes``
counted from midnight UTC. A window becomes a point when a result from a
later window arrives, or, on :meth:`SpcMonitor.flush`, once one more whole
window has passed without one. A result for a window already charted is
counted as late and left out. Fail-share charts only look upward (more
failures): a point is beyond its limit when, at the approved share, so many
failures in so many units would happen less often than 0.135% of the time
(the exact binomial chance, the same rate as one side of 3 sigma). The
normal approximation is not used for this, because at low fail shares and
small windows it would alarm on a single failing unit. The other rules use
the standardized share and are off by default on these charts.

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

Alarm IDs are built from the chart, the point (measurement, test result or
window) and the rule, so feeding the same records again (for example after a
restart) raises nothing new.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from statistics import fmean
from typing import Callable, Iterable, Sequence

from mfg_contracts import (Alarm, ChangeRequest, ChangeStatus, ContractError, ControlLimits,
                           Measurement, Run, Severity, TestResult)

LIMITS_KIND = "control_limits"
ALL_RULES = ("beyond_3s", "two_of_three", "four_of_five", "eight_side", "six_trend")
#: Rules in force on a fail-share chart unless others are approved.
FAIL_SHARE_RULES = ("beyond_3s",)
SOURCE = "spc"
#: One-sided chance beyond 3 sigma on a normal curve.
TAIL = 0.00135
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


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


def estimate_fail_share(passed: Sequence[bool]) -> float:
    """The fail share of a baseline of first-attempt results (True = passed).

    At least 5 failing units are needed; with fewer, the share is too
    uncertain to estimate and should be set from engineering judgment.
    """
    passed = [bool(p) for p in passed]
    failing = passed.count(False)
    if failing < 5:
        raise SpcError(f"need at least 5 failing units in the baseline, got {failing}")
    if failing == len(passed):
        raise SpcError("every unit in the baseline failed")
    return failing / len(passed)


def window_start(at: datetime, window_minutes: int) -> datetime:
    """Start of the fail-share window holding ``at`` (aligned to midnight UTC)."""
    width = timedelta(minutes=window_minutes)
    return _EPOCH + width * ((at - _EPOCH) // width)


def fail_share_limit(n: int, share: float) -> int:
    """Fewest failing units out of ``n`` that would be beyond the limit.

    That is the smallest count whose upper binomial tail at ``share`` is
    below :data:`TAIL`; ``n + 1`` when no count is (a window too small to
    judge).
    """
    if n <= 0:
        raise SpcError("a window needs at least one unit")
    if not 0 < share < 1:
        raise SpcError("share must be between 0 and 1")
    lp, lq = math.log(share), math.log1p(-share)
    lgn = math.lgamma(n + 1)
    acc = 0.0
    for k in range(n, -1, -1):
        acc += math.exp(lgn - math.lgamma(k + 1) - math.lgamma(n - k + 1)
                        + k * lp + (n - k) * lq)
        if acc >= TAIL:
            return k + 1
    return 0                                       # unreachable: the tail sums to 1


@dataclass(frozen=True)
class ChartPoint:
    """One point on a chart, with its own limits (they vary on a p-chart)."""

    point_id: str            # measurement ID, test result ID, or window start
    run_id: str
    value: float
    z: float                 # standardized: (value - center) / sigma of this point
    size: int                # units in the point (1 except on a p-chart)
    lcl: float
    ucl: float
    beyond: bool             # beyond the control limits


@dataclass
class _Window:
    start: datetime
    units: int = 0
    failing: int = 0
    last_at: datetime | None = None
    last_run: str = ""
    tool_id: str | None = None
    mixed: bool = False                       # results from more than one tool
    seen: set = field(default_factory=set)


@dataclass
class _Chart:
    limits: ControlLimits
    points: list[ChartPoint] = field(default_factory=list)
    window: _Window | None = None
    charted_until: datetime | None = None     # end of the last window charted
    late: int = 0                             # results that came after their window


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
        for limits in store.current(ControlLimits):
            self._charts[limits.chart_id] = _Chart(limits)

    @property
    def alarms(self) -> list[Alarm]:
        """Every SPC alarm, oldest first (read from the store)."""
        return list(self._store.find(Alarm))

    def recent_alarms(self, limit: int = 100) -> list[Alarm]:
        return list(self._store.find(Alarm, newest_first=True, limit=limit))

    def charts(self) -> tuple[ControlLimits, ...]:
        return tuple(c.limits for c in self._charts.values())

    def points(self, chart_id: str) -> tuple[float, ...]:
        """Chart values (not standardized), oldest first."""
        return tuple(p.value for p in self._charts[chart_id].points)

    def chart_points(self, chart_id: str) -> tuple[ChartPoint, ...]:
        """Chart points with their own limits, oldest first."""
        return tuple(self._charts[chart_id].points)

    def late_results(self, chart_id: str) -> int:
        """Results left off a fail-share chart because their window was charted."""
        return self._charts[chart_id].late

    def set_limits(self, *, chart_id: str, parameter: str, center: float,
                   change: ChangeRequest, sigma: float | None = None,
                   tool_id: str | None = None, recipe_id: str | None = None,
                   lsl: float | None = None, usl: float | None = None,
                   rules: Iterable[str] | None = None, source: str = "measurement",
                   window_minutes: int | None = None) -> ControlLimits:
        """Approve limits for a chart. Replacing limits clears the chart's points.

        On a ``test_fail_share`` chart ``sigma`` follows from ``center`` and
        may be left out, and ``rules`` defaults to :data:`FAIL_SHARE_RULES`.
        """
        fail_share = source == "test_fail_share"
        if sigma is None:
            if not fail_share:
                raise SpcError("sigma is required")
            if not 0 < center < 1:
                raise SpcError("center is a fail share and must be between 0 and 1")
            sigma = math.sqrt(center * (1 - center))
        rules = tuple(rules if rules is not None else
                      FAIL_SHARE_RULES if fail_share else ALL_RULES)
        unknown = sorted(set(rules) - set(ALL_RULES))
        if unknown:
            raise SpcError(f"unknown rules {unknown}; known rules are {list(ALL_RULES)}")
        if not isinstance(change, ChangeRequest) or change.status is not ChangeStatus.APPROVED:
            raise SpcError("an approved, not yet applied, change request is required")
        if (change.target_kind, change.target_id) != (LIMITS_KIND, chart_id):
            raise SpcError(f"change {change.change_id!r} is for {change.target_kind} "
                           f"{change.target_id!r}, not {LIMITS_KIND} {chart_id!r}")
        if self._store.count(ControlLimits, change_id=change.change_id):
            raise SpcError(f"change {change.change_id!r} has already been used")
        try:
            limits = ControlLimits(chart_id=chart_id, parameter=parameter, tool_id=tool_id,
                                   recipe_id=recipe_id, center=center, sigma=sigma, lsl=lsl,
                                   usl=usl, rules=rules, created_at=self._clock(),
                                   change_id=change.change_id, source=source,
                                   window_minutes=window_minutes)
        except ContractError as exc:
            raise SpcError(str(exc)) from exc
        self._store.append(limits)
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
            if lim.source != "measurement" or lim.parameter != measurement.parameter:
                continue
            if run is None and (lim.tool_id or lim.recipe_id):
                continue
            if run is not None and not lim.matches(measurement.parameter, tool_id, recipe_id):
                continue
            if any(p.point_id == measurement.measurement_id for p in chart.points):
                continue
            new += self._add(chart, self._single(lim, measurement.measurement_id,
                                                 run.run_id if run else "", measurement.mean),
                             tool_id=tool_id, at=measurement.measured_at)
        return new

    def observe_test(self, result: TestResult, run: Run | None = None, *,
                     only: Iterable[str] | None = None) -> list[Alarm]:
        """Add a station test result to every chart it belongs on; return new alarms.

        ``run`` is the result's run, if it names one; it gives the recipe.
        Retests (attempt above 1) are not charted. ``only`` limits the charts
        fed to those chart IDs, for rebuilding one chart at a time.
        """
        if result.attempt != 1:
            return []
        recipe_id = run.recipe_id if run else None
        only = None if only is None else set(only)
        new: list[Alarm] = []
        for chart in self._charts.values():
            lim = chart.limits
            if only is not None and lim.chart_id not in only:
                continue
            if lim.source == "measurement" or lim.parameter != result.test_name:
                continue
            if lim.tool_id not in (None, result.tool_id):
                continue
            if lim.recipe_id is not None and lim.recipe_id != recipe_id:
                continue
            if lim.source == "test_value":
                if result.value is None or any(p.point_id == result.result_id
                                               for p in chart.points):
                    continue
                new += self._add(chart, self._single(lim, result.result_id,
                                                     result.run_id or "", result.value),
                                 tool_id=result.tool_id, at=result.tested_at)
            else:
                new += self._count(chart, result)
        return new

    def flush(self, now: datetime) -> list[Alarm]:
        """Chart every fail-share window that ended a whole window before ``now``.

        Waiting one more window gives late results time to arrive. Call it
        regularly, so a station that stops still gets its last window charted.
        """
        new: list[Alarm] = []
        for chart in self._charts.values():
            win = chart.window
            if win is None:
                continue
            width = timedelta(minutes=chart.limits.window_minutes)
            if win.start + 2 * width <= now:
                new += self._close(chart)
        return new

    @staticmethod
    def _single(lim: ControlLimits, point_id: str, run_id: str, x: float) -> ChartPoint:
        z = (x - lim.center) / lim.sigma
        return ChartPoint(point_id, run_id, x, z, 1, lim.center - 3 * lim.sigma,
                          lim.center + 3 * lim.sigma, abs(z) > 3)

    def _count(self, chart: _Chart, result: TestResult) -> list[Alarm]:
        start = window_start(result.tested_at, chart.limits.window_minutes)
        if chart.charted_until is not None and start < chart.charted_until:
            chart.late += 1
            return []
        new: list[Alarm] = []
        if chart.window is not None and start > chart.window.start:
            new += self._close(chart)
        if chart.window is None:
            chart.window = _Window(start)
        win = chart.window
        if start < win.start:
            chart.late += 1
            return new
        if result.result_id in win.seen:
            return new
        win.seen.add(result.result_id)
        win.units += 1
        win.failing += not result.passed
        if win.last_at is None or result.tested_at >= win.last_at:
            win.last_at, win.last_run = result.tested_at, result.run_id or ""
        if win.tool_id is None and not win.mixed:
            win.tool_id = result.tool_id
        elif win.tool_id != result.tool_id:
            win.tool_id, win.mixed = None, True
        return new

    def _close(self, chart: _Chart) -> list[Alarm]:
        lim, win = chart.limits, chart.window
        chart.window = None
        chart.charted_until = win.start + timedelta(minutes=lim.window_minutes)
        n, p = win.units, lim.center
        share = win.failing / n
        first_out = fail_share_limit(n, p)
        point = ChartPoint(point_id=f"{win.start:%Y%m%dT%H%M}Z", run_id=win.last_run,
                           value=share, z=(share - p) / (lim.sigma / math.sqrt(n)), size=n,
                           lcl=0.0, ucl=min(1.0, (first_out - 1) / n),
                           beyond=win.failing >= first_out)
        return self._add(chart, point, tool_id=lim.tool_id or win.tool_id, at=win.last_at,
                         text=f"{lim.parameter} failed on {win.failing} of {n} units from "
                              f"{win.start:%Y-%m-%d %H:%M} UTC, {share:.2%}")

    def _add(self, chart: _Chart, point: ChartPoint, *, tool_id: str | None, at: datetime,
             text: str | None = None) -> list[Alarm]:
        lim = chart.limits
        chart.points.append(point)
        del chart.points[:-self.max_points]
        text = text or f"{lim.parameter} = {point.value:.4g}"
        new: list[Alarm] = []
        for rule, severity, why in self._violations(chart, point):
            alarm = Alarm(
                alarm_id=f"SPC-{lim.chart_id}-{point.point_id}-{rule}",
                source=SOURCE, severity=severity, message=f"{lim.chart_id}: {text} ({why})",
                raised_at=at, tool_id=tool_id, run_id=point.run_id or None,
                parameter=lim.parameter)
            if self._store.count(Alarm, alarm_id=alarm.alarm_id):
                continue
            self._store.append(alarm)
            new.append(alarm)
        return new

    @staticmethod
    def _violations(chart: _Chart, point: ChartPoint):
        lim = chart.limits
        x = point.value
        z = [p.z for p in chart.points]
        upward_only = lim.source == "test_fail_share"
        signs = (1,) if upward_only else (1, -1)
        out = []
        if (lim.lsl is not None and x < lim.lsl) or (lim.usl is not None and x > lim.usl):
            out.append(("out_of_spec", Severity.CRITICAL,
                        f"outside specification [{lim.lsl}, {lim.usl}]"))
        rules = set(lim.rules)

        def last(n):
            return z[-n:] if len(z) >= n else None

        if "beyond_3s" in rules and point.beyond and not (upward_only and x <= lim.center):
            out.append(("beyond_3s", Severity.CRITICAL,
                        f"above the limit for {point.size} units at the approved "
                        f"{lim.center:.2%}" if upward_only else "beyond 3 sigma"))
        if "two_of_three" in rules and (w := z[-3:]):
            for sign in signs:
                if sign * w[-1] > 2 and sum(sign * v > 2 for v in w) >= 2:
                    out.append(("two_of_three", Severity.WARNING, "2 of 3 beyond 2 sigma"))
        if "four_of_five" in rules and (w := z[-5:]):
            for sign in signs:
                if sign * w[-1] > 1 and sum(sign * v > 1 for v in w) >= 4:
                    out.append(("four_of_five", Severity.WARNING, "4 of 5 beyond 1 sigma"))
        if "eight_side" in rules and (w := last(8)):
            if all(v > 0 for v in w) or (not upward_only and all(v < 0 for v in w)):
                out.append(("eight_side", Severity.WARNING, "8 in a row on one side"))
        if "six_trend" in rules and (w := last(6)):
            steps = [b - a for a, b in zip(w, w[1:])]
            if all(s > 0 for s in steps) or (not upward_only and all(s < 0 for s in steps)):
                out.append(("six_trend", Severity.WARNING, "6 in a row trending"))
        return out
