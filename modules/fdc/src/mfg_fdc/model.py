"""Fault detection on sensor traces.

Each run's traces are reduced to a few features per sensor (level, noise,
peak over the steady part of the run). A model of healthy runs is built from a
baseline period, and every new run is scored against it:

- **T²** (Hotelling) measures how unusual the run is *inside* the pattern
  healthy runs vary in;
- **SPE** (squared prediction error) measures how far the run is *outside*
  that pattern, which is where a new kind of fault usually shows. It is only
  used when at least three directions are left outside the pattern;
  otherwise every direction is kept and T² alone decides.

Recipe adjustments move sensors on purpose, and a controlled tool is
adjusted every run. So the model can first remove the part of each feature
explained by the setpoints used (``context``), and judge only what is left.
Without that, every controller move would look like a fault.

The setpoint correction is only trustworthy for setpoints like those in the
baseline. A run whose setpoints lie outside that range, or move in a
direction the baseline never moved in (common when a controller hits a limit
and shifts its effort to other setpoints), is marked ``extrapolated`` and is
not judged; the model needs a new baseline that covers it.

Limits come from the F distribution for T² and Box's chi-square
approximation for SPE, at the chosen false-alarm rate ``alpha``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping, Sequence

import numpy as np
from scipy import stats


class FdcError(ValueError):
    """The model cannot be built or used as asked."""


FEATURES = ("mean", "std", "max")


def summarize(samples: np.ndarray, sensors: Sequence[str], *,
              steady: tuple[float, float] = (0.2, 0.8),
              features: Sequence[str] = ("mean", "std")) -> dict[str, float]:
    """Features for one run, per sensor.

    ``mean`` and ``std`` use the steady part of the run (by default the
    middle 60 %), so ramps at the start and end do not dominate them. ``max``
    uses the whole run; it is not in the default set because a maximum of
    noisy samples is itself noisy and makes false alarms.
    """
    unknown = sorted(set(features) - set(FEATURES))
    if unknown:
        raise FdcError(f"unknown features {unknown}; choose from {list(FEATURES)}")
    data = np.asarray(samples, dtype=float)
    if data.ndim != 2 or data.shape[0] != len(sensors):
        raise FdcError(f"samples must have shape (sensors, samples) with {len(sensors)} sensors")
    n = data.shape[1]
    lo, hi = int(steady[0] * n), max(int(steady[1] * n), int(steady[0] * n) + 2)
    window = data[:, lo:hi]
    out = {}
    for i, name in enumerate(sensors):
        if "mean" in features:
            out[f"{name}.mean"] = float(window[i].mean())
        if "std" in features:
            out[f"{name}.std"] = float(window[i].std(ddof=1))
        if "max" in features:
            out[f"{name}.max"] = float(data[i].max())
    return out


@dataclass(frozen=True)
class FdcScore:
    t2: float
    spe: float
    t2_limit: float
    spe_limit: float
    contributions: Mapping[str, float]     # share of SPE + T² per feature, sums to 1
    extrapolated: bool = False             # setpoints outside what the baseline covered

    @property
    def fault(self) -> bool:
        """Past a limit. Never true for an extrapolated run, which is not judged."""
        if self.extrapolated:
            return False
        return self.t2 > self.t2_limit or self.spe > self.spe_limit

    @property
    def ratio(self) -> float:
        """How far past its limit the worse statistic is (1.0 = on the limit)."""
        return max(self.t2 / self.t2_limit, self.spe / self.spe_limit)

    def top(self, n: int = 3) -> list[tuple[str, float]]:
        return sorted(self.contributions.items(), key=lambda kv: -kv[1])[:n]


class FdcModel:
    """PCA model of healthy runs, optionally adjusted for setpoints used."""

    def __init__(self, features: Sequence[str], context: Sequence[str] = (), *,
                 variance_kept: float = 0.9, alpha: float = 0.005, ridge: float = 1e-6) -> None:
        if not features:
            raise FdcError("no features")
        self.features = tuple(features)
        self.context = tuple(context)
        self.variance_kept = variance_kept
        self.alpha = alpha
        self.ridge = ridge
        self.fitted = False

    def _matrix(self, rows, names, what):
        try:
            return np.array([[float(r[n]) for n in names] for r in rows], dtype=float)
        except KeyError as exc:
            raise FdcError(f"a {what} row is missing {exc.args[0]!r}") from None

    def fit(self, feature_rows: Sequence[Mapping[str, float]],
            context_rows: Sequence[Mapping[str, float]] | None = None) -> "FdcModel":
        X = self._matrix(feature_rows, self.features, "feature")
        n, p = X.shape
        if n < max(2 * p, 20):
            raise FdcError(f"need at least {max(2 * p, 20)} healthy runs for {p} features, got {n}")
        if self.context:
            if context_rows is None or len(context_rows) != n:
                raise FdcError("context rows are required, one per feature row")
            C = self._matrix(context_rows, self.context, "context")
            self._c_mean = C.mean(axis=0)
            Cc = C - self._c_mean
            _, cs, cvt = np.linalg.svd(Cc, full_matrices=False)
            keep = (cs > 1e-3 * cs.max()) if cs.size and cs.max() > 0 else np.zeros(cs.size, bool)
            self._c_dirs = cvt[keep].T                     # directions the baseline moved in
            proj = Cc @ self._c_dirs
            span = proj.max(axis=0) - proj.min(axis=0)
            self._c_lo = proj.min(axis=0) - 0.25 * span
            self._c_hi = proj.max(axis=0) + 0.25 * span
            self._c_off_tol = (0.1 * float(np.sqrt(np.mean(cs[keep] ** 2) / n))
                               if keep.any() else 1e-9)
            self._beta = np.linalg.solve(Cc.T @ Cc + self.ridge * n * np.eye(Cc.shape[1]),
                                         Cc.T @ (X - X.mean(axis=0)))
            X = X - Cc @ self._beta
        self._mean = X.mean(axis=0)
        self._scale = X.std(axis=0, ddof=1)
        self._scale[self._scale < 1e-12] = 1.0
        Z = (X - self._mean) / self._scale
        _, s, vt = np.linalg.svd(Z, full_matrices=False)
        var = s ** 2 / (n - 1)
        share = np.cumsum(var) / var.sum()
        k = int(np.searchsorted(share, self.variance_kept) + 1)
        # SPE resting on one or two left-over directions is unreliable: the
        # smallest directions of a baseline understate how much new runs vary
        # in them. Then keep every direction and judge by T² alone.
        self.uses_spe = p - k >= 3
        if not self.uses_spe:
            k = p
        self._P = vt[:k].T
        self._lam = var[:k]
        self.k = k
        self.t2_limit = float(k * (n - 1) * (n + 1) / (n * (n - k))
                              * stats.f.ppf(1 - self.alpha, k, n - k))
        spe = np.array([self._stats(z)[1] for z in Z])
        m, v = float(spe.mean()), float(spe.var(ddof=1))
        if not self.uses_spe:
            self.spe_limit = float("inf")
        elif m <= 0 or v <= 0:
            self.spe_limit = float(np.max(spe) * 2 + 1e-9)
        else:
            g, h = v / (2 * m), 2 * m * m / v
            self.spe_limit = float(g * stats.chi2.ppf(1 - self.alpha, h))
        self.n_train = n
        self.fitted = True
        return self

    def _stats(self, z):
        t = z @ self._P
        t2 = float(np.sum(t ** 2 / self._lam))
        resid = z - self._P @ t
        return t2, float(resid @ resid), t, resid

    def score(self, features: Mapping[str, float],
              context: Mapping[str, float] | None = None) -> FdcScore:
        if not self.fitted:
            raise FdcError("the model is not fitted")
        x = self._matrix([features], self.features, "feature")[0]
        extrapolated = False
        if self.context:
            if context is None:
                raise FdcError("context is required for this model")
            c = self._matrix([context], self.context, "context")[0] - self._c_mean
            proj = c @ self._c_dirs
            off = c - self._c_dirs @ proj
            extrapolated = bool(np.linalg.norm(off) > self._c_off_tol
                                or np.any(proj < self._c_lo) or np.any(proj > self._c_hi))
            x = x - c @ self._beta
        z = (x - self._mean) / self._scale
        t2, spe, t, resid = self._stats(z)
        t2_part = (self._P @ (t / np.sqrt(self._lam))) ** 2
        contrib = resid ** 2 / self.spe_limit + t2_part / self.t2_limit
        total = float(contrib.sum()) or 1.0
        return FdcScore(t2=t2, spe=spe, t2_limit=self.t2_limit, spe_limit=self.spe_limit,
                        contributions={f: float(c / total) for f, c in zip(self.features, contrib)},
                        extrapolated=extrapolated)
