"""A simulated measurement station."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Mapping

import numpy as np

from mfg_contracts import Measurement, Run


class SimulatedMetrology:
    """Measures lots the way a real station does: late, noisy and not every lot.

    ``sampling`` is the fraction of lots measured. A lot that is skipped
    produces no measurement records at all. ``delay_s`` is how long after the
    run ends the result becomes available.
    """

    def __init__(self, tool_id: str, *, seed: int = 0, noise_std: float = 0.05,
                 n_sites: int = 3, site_std: float = 0.02, sampling: float = 1.0,
                 delay_s: float = 600.0, units: Mapping[str, str] | None = None) -> None:
        if not 0.0 <= sampling <= 1.0:
            raise ValueError("sampling must be between 0 and 1")
        if n_sites < 1:
            raise ValueError("n_sites must be at least 1")
        self.tool_id = tool_id
        self.noise_std = float(noise_std)
        self.n_sites = int(n_sites)
        self.site_std = float(site_std)
        self.sampling = float(sampling)
        self.delay_s = float(delay_s)
        self.units = dict(units or {})
        self._rng = np.random.default_rng([seed, 4])
        self._count = 0

    def _records(self, lot_id: str, run_id: str | None, values: Mapping[str, float],
                 at: datetime) -> tuple[Measurement, ...]:
        out = []
        for name, value in values.items():
            centre = value + self.noise_std * self._rng.standard_normal()
            sites = centre + self.site_std * self._rng.standard_normal(self.n_sites)
            self._count += 1
            out.append(Measurement(
                measurement_id=f"{self.tool_id}-M{self._count:07d}", lot_id=lot_id,
                run_id=run_id, parameter=name, values=tuple(sites.tolist()),
                unit=self.units.get(name, ""), measured_at=at, source_tool_id=self.tool_id))
        return tuple(out)

    def measure_run(self, run: Run, true_outputs: Mapping[str, float]) -> tuple[Measurement, ...]:
        """Post-run measurements, or an empty tuple when the lot is not sampled."""
        # One draw per lot whether or not it is sampled, so the sampling plan
        # of earlier lots does not change which later lots are picked.
        sampled = self._rng.random() < self.sampling
        if not sampled:
            return ()
        return self._records(run.lot_id, run.run_id, true_outputs,
                             run.ended_at + timedelta(seconds=self.delay_s))

    def measure_incoming(self, lot_id: str, values: Mapping[str, float],
                         at: datetime) -> tuple[Measurement, ...]:
        """Measurements on material before it runs. They carry no ``run_id``."""
        return self._records(lot_id, None, values, at)
