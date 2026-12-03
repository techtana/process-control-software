"""Facility monitoring: gas, exhaust, water, power, chemical delivery, leak sensors.

THIS IS NOT A SAFETY SYSTEM. Gas and leak detection that protects people must
stay on dedicated, certified safety systems with their own sensors, logic and
shut-offs. This module watches the same signals (or copies of them) to record
them, show trends, warn early and route repair work. Nothing here may be
relied on to protect a person.

Assets and their sensors are master data (``ToolDef`` with ``SENSOR``
parameters). A sensor's ``lower`` and ``upper`` are its alarm limits. Alarms:

    out_of_range   value outside [lower, upper]                         critical
    near_limit     value inside the outer ``warn_fraction`` of the range  warning
    rate           value changing faster than its rate limit            warning
    silent         no reading for ``silent_after_s`` seconds            critical

``out_of_range``, ``near_limit`` and ``silent`` stay active until the condition
ends (with a deadband for limits, so a value hovering at a limit does not
raise and clear over and over). Clearing appends a copy of the alarm with
``cleared_at`` set. ``Alarm.tool_id`` carries the asset ID.
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass
from datetime import datetime
from typing import Iterable, Mapping

from mfg_contracts import Alarm, FacilityReading, ParameterKind, Severity, ToolDef

SOURCE = "facility"


class FacilityError(ValueError):
    """A reading cannot be judged."""


@dataclass
class _Sensor:
    lower: float | None
    upper: float | None
    rate_limit: float | None
    last: FacilityReading | None = None


class FacilityMonitor:
    def __init__(self, assets: Iterable[ToolDef], store=None, *, warn_fraction: float = 0.1,
                 deadband_fraction: float = 0.02, silent_after_s: float = 60.0,
                 rate_limits: Mapping[tuple[str, str], float] | None = None) -> None:
        self._store = store
        self.warn_fraction = warn_fraction
        self.deadband_fraction = deadband_fraction
        self.silent_after_s = silent_after_s
        rate_limits = dict(rate_limits or {})
        self._sensors: dict[tuple[str, str], _Sensor] = {}
        for asset in assets:
            for p in asset.parameters:
                if p.kind is ParameterKind.SENSOR:
                    self._sensors[(asset.tool_id, p.name)] = _Sensor(
                        p.lower, p.upper, rate_limits.pop((asset.tool_id, p.name), None))
        if rate_limits:
            raise FacilityError(f"rate limits for unknown sensors: {sorted(rate_limits)}")
        self._active: dict[tuple[str, str, str], Alarm] = {}
        self._count = 0
        self.alarms: list[Alarm] = []

    def active(self) -> tuple[Alarm, ...]:
        return tuple(self._active.values())

    def observe(self, reading: FacilityReading) -> list[Alarm]:
        """Judge one reading; return alarms raised or cleared by it."""
        key = (reading.asset_id, reading.sensor)
        s = self._sensors.get(key)
        if s is None:
            raise FacilityError(f"unknown sensor {reading.sensor!r} on asset {reading.asset_id!r}")
        out: list[Alarm] = []
        v, at = reading.value, reading.measured_at
        out += self._clear(key + ("silent",), at)
        span = (s.upper - s.lower) if s.lower is not None and s.upper is not None else None
        band = self.warn_fraction * span if span else 0.0
        dead = self.deadband_fraction * span if span else 0.0
        below = s.lower is not None and v < s.lower
        above = s.upper is not None and v > s.upper
        if below or above:
            out += self._raise(key + ("out_of_range",), Severity.CRITICAL, at,
                               f"{v:g} {reading.unit} outside [{s.lower}, {s.upper}]")
        elif ((s.lower is None or v >= s.lower + dead) and (s.upper is None or v <= s.upper - dead)):
            out += self._clear(key + ("out_of_range",), at)
        if span:
            near = (v < s.lower + band) or (v > s.upper - band)
            if near and not (below or above):
                out += self._raise(key + ("near_limit",), Severity.WARNING, at,
                                   f"{v:g} {reading.unit} within {self.warn_fraction:.0%} of a limit")
            elif (v >= s.lower + band + dead and v <= s.upper - band - dead) or below or above:
                out += self._clear(key + ("near_limit",), at)
        if s.rate_limit is not None and s.last is not None:
            dt = (at - s.last.measured_at).total_seconds()
            if dt > 0 and abs(v - s.last.value) / dt > s.rate_limit:
                self._count += 1
                alarm = self._make(key + ("rate",), Severity.WARNING, at,
                                   f"changing {abs(v - s.last.value) / dt:.3g}/s "
                                   f"(limit {s.rate_limit:g}/s)")
                self._emit(alarm)
                out.append(alarm)
        s.last = reading
        return out

    def check_silent(self, now: datetime) -> list[Alarm]:
        """Raise an alarm for every sensor that has gone quiet."""
        out = []
        for key, s in self._sensors.items():
            if s.last is None or (now - s.last.measured_at).total_seconds() > self.silent_after_s:
                when = "never reported" if s.last is None else \
                    f"no reading since {s.last.measured_at.isoformat()}"
                out += self._raise(key + ("silent",), Severity.CRITICAL, now, when)
        return out

    # ----- internals -----

    def _make(self, key, severity, at, text) -> Alarm:
        asset, sensor, kind = key
        return Alarm(alarm_id=f"FAC-{asset}-{sensor}-{kind}-{self._count:06d}", source=SOURCE,
                     severity=severity, message=f"{asset}/{sensor}: {kind}: {text}",
                     raised_at=at, tool_id=asset, parameter=sensor)

    def _emit(self, alarm: Alarm) -> None:
        if self._store is not None:
            self._store.append(alarm)
        self.alarms.append(alarm)

    def _raise(self, key, severity, at, text) -> list[Alarm]:
        if key in self._active:
            return []
        self._count += 1
        alarm = self._make(key, severity, at, text)
        self._active[key] = alarm
        self._emit(alarm)
        return [alarm]

    def _clear(self, key, at) -> list[Alarm]:
        alarm = self._active.pop(key, None)
        if alarm is None:
            return []
        cleared = dataclasses.replace(alarm, cleared_at=max(at, alarm.raised_at))
        self._emit(cleared)
        return [cleared]
