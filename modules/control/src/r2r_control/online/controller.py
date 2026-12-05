"""The online run-to-run controller.

It runs between real runs. After each measured run it updates its estimate of
the process disturbance; before each run it recommends offsets for the
recipe's setpoints. It reuses the offline toolkit's Kalman estimator and
constrained MPC, so the controller tuned in simulation is the one that runs.

Model, for the setpoints ``u`` a run used and the released recipe ``r``:

    y = M (u - r) + F x + d + noise

``M`` is the gain (from offline identification), ``x`` the lot's incoming
measurements, ``F`` their feedforward gain, and ``d`` the disturbance, which
the estimator tracks as a random walk. Because the model is written against
the recipe in force, results from runs on an earlier recipe version are still
usable: :meth:`OnlineController.rebase` moves the estimate to a new version.

An output is either a measurement parameter (the mean of a ``Measurement``'s
sites) or, for a station, a test name: the run's value is then the mean of its
units' first-attempt test values. ``ControllerConfig.output_sources`` says
which; the caller turns records into values and calls
:meth:`OnlineController.observe_values`.

The controller never asks for more than it is allowed: each setpoint stays
within the approved adjustment limits around the recipe and within the
tool's range. Recipe management checks the same limits again.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Mapping, Sequence

import numpy as np

from mfg_contracts import AdjustmentLimits, Measurement, ParameterKind, RecipeVersion, Run, ToolDef

from ..controller import KalmanMHE, MPCController


#: Where a controlled output's value comes from.
OUTPUT_SOURCES = ("measurement", "test_value")


class OnlineControlError(ValueError):
    """The controller cannot act as asked."""


@dataclass(frozen=True)
class ControllerConfig:
    """Settings an engineer chooses, usually after offline tuning.

    ``gain[output][setpoint]`` is M; missing entries are zero.
    ``ff_gain[output][incoming_parameter]`` is F.
    ``output_sources[output]`` is ``"measurement"`` (the default) or
    ``"test_value"`` (a station test of that name, first attempts only).
    """

    targets: Mapping[str, float]
    gain: Mapping[str, Mapping[str, float]]
    ff_gain: Mapping[str, Mapping[str, float]] = field(default_factory=dict)
    process_noise: float = 0.1       # std of the disturbance's change per measured run
    meas_noise: float = 0.1          # std of the measured output around its true value
    mpc_Q: float = 1.0
    mpc_R: float = 0.01
    move_limit: float | None = None  # largest change of any setpoint between runs
    horizon: int = 1
    output_sources: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class Recommendation:
    offsets: Mapping[str, float]
    predicted: Mapping[str, float]    # outputs the model expects with these offsets
    disturbance: Mapping[str, float]
    at_limit: tuple[str, ...]         # setpoints held at an approved limit or tool range


class OnlineController:
    def __init__(self, recipe: RecipeVersion, tool: ToolDef, limits: AdjustmentLimits,
                 config: ControllerConfig) -> None:
        self.tool = tool
        self.config = config
        self.outputs = tuple(config.targets)
        self.setpoints = tuple(tool.names(ParameterKind.SETPOINT))
        self.incoming = tuple(sorted({p for row in config.ff_gain.values() for p in row}))
        unknown = sorted(set(config.gain) - set(self.outputs))
        if unknown:
            raise OnlineControlError(f"gain names outputs without a target: {unknown}")
        unknown = sorted(set(config.output_sources) - set(self.outputs))
        if unknown:
            raise OnlineControlError(f"output_sources names outputs without a target: {unknown}")
        bad = sorted(o for o, s in config.output_sources.items() if s not in OUTPUT_SOURCES)
        if bad:
            raise OnlineControlError(f"output_sources for {bad} must be one of {OUTPUT_SOURCES}")
        self.M = np.array([[float(config.gain.get(o, {}).get(s, 0.0)) for s in self.setpoints]
                           for o in self.outputs])
        if not np.any(self.M):
            raise OnlineControlError("the gain is all zero; the controller could not act")
        self.F = np.array([[float(config.ff_gain.get(o, {}).get(p, 0.0)) for p in self.incoming]
                           for o in self.outputs]).reshape(len(self.outputs), len(self.incoming))
        self.target = np.array([float(config.targets[o]) for o in self.outputs])
        n = len(self.outputs)
        self.estimator = KalmanMHE(np.eye(n), config.process_noise ** 2 * np.eye(n),
                                   config.meas_noise ** 2 * np.eye(n), np.zeros(n),
                                   100.0 * np.eye(n))
        self.observed = 0
        self.skipped: list[tuple[str, str]] = []
        self.last: Recommendation | None = None       # the most recent recommendation
        self._offsets = np.zeros(len(self.setpoints))
        self._set_recipe(recipe, limits)

    def source(self, output: str) -> str:
        """Where an output's value comes from: ``measurement`` or ``test_value``."""
        return self.config.output_sources.get(output, "measurement")

    def outputs_from(self, source: str) -> tuple[str, ...]:
        return tuple(o for o in self.outputs if self.source(o) == source)

    # ----- recipe in force -----

    def _set_recipe(self, recipe: RecipeVersion, limits: AdjustmentLimits) -> None:
        if set(recipe.setpoints) != set(self.setpoints):
            raise OnlineControlError(f"recipe {recipe.ref} does not match tool "
                                     f"{self.tool.tool_id!r} setpoints")
        if limits.recipe_id != recipe.recipe_id:
            raise OnlineControlError(f"limits are for {limits.recipe_id!r}, not {recipe.recipe_id!r}")
        self.recipe = recipe
        self.limits = limits
        self.r = np.array([recipe.setpoints[s] for s in self.setpoints])
        lim = np.array([limits.max_offset.get(s, 0.0) for s in self.setpoints])
        lo = np.array([self.tool.parameter(s).lower if self.tool.parameter(s).lower is not None
                       else -np.inf for s in self.setpoints])
        hi = np.array([self.tool.parameter(s).upper if self.tool.parameter(s).upper is not None
                       else np.inf for s in self.setpoints])
        self.u_lower = np.maximum(self.r - lim, lo)
        self.u_upper = np.minimum(self.r + lim, hi)
        self._offsets = np.clip(self.r + self._offsets, self.u_lower, self.u_upper) - self.r
        c = self.config
        self.mpc = MPCController(self.M, self.r, mpc_Q=c.mpc_Q, mpc_R=c.mpc_R,
                                 horizon=c.horizon, move_limit=c.move_limit,
                                 u_lower=self.u_lower, u_upper=self.u_upper)

    def rebase(self, recipe: RecipeVersion, limits: AdjustmentLimits) -> None:
        """Switch to a newly released recipe version (or new limits).

        The disturbance estimate is moved so that it describes the same
        process against the new recipe: ``d' = d + M (r' - r)``. Offsets are
        reset to zero, since a new version is usually the old one plus the
        offsets that were working.
        """
        old_r = self.r
        self._offsets = np.zeros(len(self.setpoints))
        self._set_recipe(recipe, limits)
        self.estimator.d_hat = self.estimator.d_hat + self.M @ (self.r - old_r)

    # ----- feedback -----

    def _incoming_vector(self, incoming: Mapping[str, float] | None) -> np.ndarray | None:
        if not self.incoming:
            return np.zeros(0)
        if incoming is None or any(p not in incoming for p in self.incoming):
            return None
        return np.array([float(incoming[p]) for p in self.incoming])

    def observe(self, run: Run, measurements: Sequence[Measurement],
                incoming: Mapping[str, float] | None = None) -> bool:
        """Update the estimate from one run's measurements. Returns False if skipped.

        Only for outputs that are measurements; see :meth:`observe_values`.
        """
        return self.observe_values(
            run, {m.parameter: m.mean for m in measurements if m.run_id == run.run_id},
            incoming)

    def observe_values(self, run: Run, values: Mapping[str, float],
                       incoming: Mapping[str, float] | None = None) -> bool:
        """Update the estimate from one run's output values. Returns False if skipped.

        ``values`` maps each controlled output to the run's value, however it
        was obtained (a measurement's mean, or the mean first-attempt test
        value of the run's units). A run is skipped (and listed in
        ``skipped``) when it is for another tool or recipe, misses a
        controlled output or a setpoint it used, or, with feedforward, misses
        an incoming measurement.
        """
        if run.tool_id != self.tool.tool_id or run.recipe_id != self.recipe.recipe_id:
            self.skipped.append((run.run_id, "another tool or recipe"))
            return False
        missing = [o for o in self.outputs if values.get(o) is None]
        if missing:
            self.skipped.append((run.run_id, f"missing outputs {missing}"))
            return False
        unused = [s for s in self.setpoints if s not in run.setpoints_used]
        if unused:
            self.skipped.append((run.run_id, f"missing setpoints used {unused}"))
            return False
        x = self._incoming_vector(incoming)
        if x is None:
            self.skipped.append((run.run_id, "missing incoming measurements"))
            return False
        u = np.array([run.setpoints_used[s] for s in self.setpoints])
        y = np.array([float(values[o]) for o in self.outputs])
        innov = self.estimator.innovation(y, self.M @ (u - self.r), self.F @ x)
        self.estimator.update(innov)
        self.observed += 1
        return True

    def recommend(self, incoming: Mapping[str, float] | None = None) -> Recommendation:
        """Offsets for the next run. ``incoming`` is the next lot's incoming measurements.

        Until the first measured run has been observed the disturbance is
        unknown, so the recipe runs unchanged (zero offsets): no data, no move.
        """
        x = self._incoming_vector(incoming)
        ff = None if x is None or x.size == 0 else self.F @ x
        d = self.estimator.d_hat
        u_prev = self.r + self._offsets
        if self.observed == 0:
            u = self.r.copy()
        else:
            u = self.mpc.move(self.mpc.disturbance_trajectory(d), self.target, u_prev,
                              ff_now=ff)
        u = np.clip(u, self.u_lower, self.u_upper)
        self._offsets = u - self.r
        predicted = self.M @ self._offsets + d + (0.0 if ff is None else ff)
        span = np.maximum(np.abs(self.u_upper - self.u_lower), 1.0)
        at_limit = tuple(s for s, ui, lo, hi, w in zip(self.setpoints, u, self.u_lower,
                                                        self.u_upper, span)
                         if min(ui - lo, hi - ui) <= 1e-6 * w and hi > lo)
        self.last = Recommendation(
            offsets={s: float(v) for s, v in zip(self.setpoints, self._offsets)},
            predicted={o: float(v) for o, v in zip(self.outputs, predicted)},
            disturbance={o: float(v) for o, v in zip(self.outputs, d)},
            at_limit=at_limit)
        return self.last
