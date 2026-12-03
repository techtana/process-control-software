"""The hidden process inside the simulated tool.

Around its operating point the process is linear:

    output = nominal + gain x (setpoints - baseline)
             + incoming_gain x incoming + disturbance + noise

The disturbance is a slow random-walk drift plus an autocorrelated term, the
same model the ``r2r_control`` synthetic generator uses. Nothing outside the
simulator may read this model; modules see only the records the line emits.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Mapping

import numpy as np


@dataclass(frozen=True)
class Fault:
    """A tool fault active from ``start_run`` (0-based) until ``end_run``.

    It shifts outputs and, optionally, one sensor trace, so that both
    measurement-based and trace-based detection have something to find.
    """

    start_run: int
    end_run: int | None = None            # exclusive; None means it never clears
    output_shift: Mapping[str, float] = field(default_factory=dict)
    sensor: str | None = None
    sensor_shift: float = 0.0

    def active(self, run_index: int) -> bool:
        return run_index >= self.start_run and (self.end_run is None or run_index < self.end_run)


@dataclass
class PlantModel:
    """Ground truth of the simulated process."""

    setpoints: tuple[str, ...]
    outputs: tuple[str, ...]
    incoming: tuple[str, ...]
    gain: np.ndarray              # (n_out, n_setpoint)
    baseline: np.ndarray          # setpoint values the gain is linearised around
    nominal: np.ndarray           # outputs at baseline with no disturbance
    incoming_gain: np.ndarray     # (n_out, n_incoming)
    noise_std: np.ndarray         # per-output process noise
    drift_std: float = 0.02       # random-walk step of the slow drift
    dist_ar: float = 0.85         # autocorrelation of the fast disturbance
    dist_std: float = 0.5         # standard deviation of the fast disturbance

    def __post_init__(self) -> None:
        n_out, n_set, n_in = len(self.outputs), len(self.setpoints), len(self.incoming)
        self.gain = np.asarray(self.gain, dtype=float)
        self.baseline = np.asarray(self.baseline, dtype=float)
        self.nominal = np.asarray(self.nominal, dtype=float)
        self.incoming_gain = np.asarray(self.incoming_gain, dtype=float).reshape(n_out, n_in)
        self.noise_std = np.asarray(self.noise_std, dtype=float)
        if self.gain.shape != (n_out, n_set):
            raise ValueError(f"gain must have shape {(n_out, n_set)}, got {self.gain.shape}")
        if self.baseline.shape != (n_set,):
            raise ValueError("baseline must have one value per setpoint")
        if self.nominal.shape != (n_out,) or self.noise_std.shape != (n_out,):
            raise ValueError("nominal and noise_std must have one value per output")
        if not 0.0 <= self.dist_ar < 1.0:
            raise ValueError("dist_ar must be in [0, 1)")

    @classmethod
    def random(cls, seed: int = 0, *, n_setpoint: int = 3, n_out: int = 2,
               n_incoming: int = 2, noise_level: float = 0.1, **kwargs) -> "PlantModel":
        """A reproducible random plant with well-conditioned gains."""
        rng = np.random.default_rng([seed, 0])
        gain = rng.normal(0.0, 1.0, size=(n_out, n_setpoint))
        gain += np.sign(gain) * 0.5
        return cls(
            setpoints=tuple(f"u{j}" for j in range(n_setpoint)),
            outputs=tuple(f"y{j}" for j in range(n_out)),
            incoming=tuple(f"x{j}" for j in range(n_incoming)),
            gain=gain,
            baseline=rng.normal(0.0, 0.5, size=n_setpoint),
            nominal=rng.normal(10.0, 1.0, size=n_out),
            incoming_gain=rng.normal(0.0, 0.3, size=(n_out, n_incoming)),
            noise_std=noise_level * (0.5 + rng.random(n_out)),
            **kwargs,
        )


class PlantState:
    """The evolving disturbance of one plant instance."""

    def __init__(self, model: PlantModel, rng: np.random.Generator) -> None:
        self.model = model
        self._rng = rng
        n_out = len(model.outputs)
        self.drift = np.zeros(n_out)
        self.fast = model.dist_std * rng.standard_normal(n_out)
        self.run_index = 0

    def step(self, setpoints: np.ndarray, incoming: np.ndarray,
             output_shift: np.ndarray | None = None) -> np.ndarray:
        """Process one run and return the true outputs."""
        m, rng = self.model, self._rng
        n_out = len(m.outputs)
        self.drift = self.drift + m.drift_std * rng.standard_normal(n_out)
        self.fast = (m.dist_ar * self.fast
                     + m.dist_std * np.sqrt(1.0 - m.dist_ar ** 2) * rng.standard_normal(n_out))
        y = (m.nominal + m.gain @ (setpoints - m.baseline) + m.incoming_gain @ incoming
             + self.drift + self.fast + m.noise_std * rng.standard_normal(n_out))
        if output_shift is not None:
            y = y + output_shift
        self.run_index += 1
        return y
