"""Data the line reports: measurements (fast path) and trace references (bulk path)."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime

from ._base import Record, require, require_id, utc


@dataclass(frozen=True, kw_only=True)
class Measurement(Record):
    """One measured parameter on one lot.

    ``run_id`` names the run whose result this is. It is None for material
    measured before any run, such as an incoming inspection. Measurements on
    the same lot join on ``lot_id``, which is how a result from an earlier
    step becomes a feedforward input to a later one.

    ``values`` holds one number per measured site. A measurement that was not
    taken is not recorded at all; there is no placeholder for "missing".
    """

    measurement_id: str
    lot_id: str
    run_id: str | None = None
    parameter: str
    values: tuple[float, ...]
    unit: str = ""
    measured_at: datetime
    source_tool_id: str

    def __post_init__(self) -> None:
        for name in ("measurement_id", "lot_id", "parameter", "source_tool_id"):
            require_id(getattr(self, name), f"Measurement.{name}")
        if self.run_id is not None:
            require_id(self.run_id, "Measurement.run_id")
        self._set("values", tuple(float(v) for v in self.values))
        require(len(self.values) > 0, f"measurement {self.measurement_id!r} has no values")
        require(all(math.isfinite(v) for v in self.values),
                f"measurement {self.measurement_id!r} holds a non-finite value")
        self._set("measured_at", utc(self.measured_at, "Measurement.measured_at"))

    @property
    def mean(self) -> float:
        return sum(self.values) / len(self.values)


@dataclass(frozen=True, kw_only=True)
class TraceRef(Record):
    """A pointer to the sensor traces of one run.

    Traces are large, so records carry where they are stored (``uri``) and
    their shape, never the samples themselves.
    """

    trace_id: str
    run_id: str
    tool_id: str
    sensors: tuple[str, ...]
    n_samples: int
    sample_period_s: float
    started_at: datetime
    uri: str

    def __post_init__(self) -> None:
        for name in ("trace_id", "run_id", "tool_id", "uri"):
            require_id(getattr(self, name), f"TraceRef.{name}")
        self._set("sensors", tuple(self.sensors))
        require(len(self.sensors) > 0, f"trace {self.trace_id!r} names no sensors")
        require(len(set(self.sensors)) == len(self.sensors),
                f"trace {self.trace_id!r} names a sensor twice")
        require(isinstance(self.n_samples, int) and self.n_samples > 0,
                "TraceRef.n_samples must be a positive integer")
        require(self.sample_period_s > 0, "TraceRef.sample_period_s must be positive")
        self._set("started_at", utc(self.started_at, "TraceRef.started_at"))
