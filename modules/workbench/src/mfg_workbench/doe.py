"""Design and analysis of two-level experiments, and turning results into a recipe proposal."""

from __future__ import annotations

import itertools
from typing import Mapping, Sequence

import numpy as np
import pandas as pd
from scipy import stats


def full_factorial(factors: Mapping[str, tuple[float, float]], *, center_points: int = 0,
                   replicates: int = 1, seed: int = 0) -> pd.DataFrame:
    """Every combination of low and high, replicated, plus centre points, in random order.

    Columns: ``run_order``, ``<factor>`` (actual value) and ``<factor>.coded``
    (-1, 0 or +1). Randomising the order protects the result from drift
    during the experiment.
    """
    names = list(factors)
    coded = [list(c) for c in itertools.product([-1.0, 1.0], repeat=len(names))] * replicates
    coded += [[0.0] * len(names)] * center_points
    return _finish(names, factors, np.array(coded), seed)


def fractional_factorial(factors: Mapping[str, tuple[float, float]],
                         generators: Mapping[str, Sequence[str]], *, center_points: int = 0,
                         seed: int = 0) -> pd.DataFrame:
    """A 2^(k-p) design. ``generators`` sets each generated factor to the product
    of base factors, e.g. ``{"D": ("A", "B", "C")}`` for D = ABC.

    Fewer runs, at the price of confounding: with D = ABC, the effect of D
    cannot be told apart from the ABC interaction.
    """
    names = list(factors)
    unknown = sorted(set(generators) - set(names))
    if unknown:
        raise ValueError(f"generators for unknown factors {unknown}")
    base = [n for n in names if n not in generators]
    for g, parts in generators.items():
        bad = [p for p in parts if p not in base]
        if bad or len(parts) < 2:
            raise ValueError(f"generator for {g!r} must use two or more base factors, got {parts}")
    rows = []
    for combo in itertools.product([-1.0, 1.0], repeat=len(base)):
        level = dict(zip(base, combo))
        for g, parts in generators.items():
            level[g] = float(np.prod([level[p] for p in parts]))
        rows.append([level[n] for n in names])
    rows += [[0.0] * len(names)] * center_points
    return _finish(names, factors, np.array(rows), seed)


def _finish(names, factors, coded, seed) -> pd.DataFrame:
    for n in names:
        lo, hi = factors[n]
        if not lo < hi:
            raise ValueError(f"factor {n!r}: low must be below high")
    order = np.random.default_rng(seed).permutation(len(coded))
    coded = coded[order]
    df = pd.DataFrame({"run_order": np.arange(1, len(coded) + 1)})
    for j, n in enumerate(names):
        lo, hi = factors[n]
        df[n] = (lo + hi) / 2 + coded[:, j] * (hi - lo) / 2
        df[f"{n}.coded"] = coded[:, j]
    return df


def fit_effects(data: pd.DataFrame, factors: Mapping[str, tuple[float, float]], response: str,
                *, interactions: bool = False, covariates: Sequence[str] = ()) -> pd.DataFrame:
    """Least-squares fit in coded units, with standard errors and p-values.

    ``factors`` gives the low and high used to code the actual values, so
    data that did not land exactly on the design points can still be used.
    ``effect`` is the change in the response from low to high (2 x coefficient).
    ``covariates`` are measured, uncontrolled inputs (such as a lot's incoming
    measurements); they enter centred and in their own units, and soak up
    variation that would otherwise blur the factor effects.
    The table's ``attrs`` holds ``r2``, ``residual_sd`` and ``dof``.
    """
    df = data.dropna(subset=[response, *factors, *covariates])
    X = {"intercept": np.ones(len(df))}
    for n, (lo, hi) in factors.items():
        X[n] = (df[n].to_numpy(float) - (lo + hi) / 2) / ((hi - lo) / 2)
    if interactions:
        for a, b in itertools.combinations(list(factors), 2):
            X[f"{a}:{b}"] = X[a] * X[b]
    for c in covariates:
        v = df[c].to_numpy(float)
        X[c] = v - v.mean()
    names = list(X)
    A = np.column_stack([X[n] for n in names])
    y = df[response].to_numpy(float)
    n, p = A.shape
    if n <= p:
        raise ValueError(f"{n} usable runs cannot fit {p} terms; add runs or drop interactions")
    coef, *_ = np.linalg.lstsq(A, y, rcond=None)
    resid = y - A @ coef
    dof = n - p
    s2 = float(resid @ resid) / dof
    cov = s2 * np.linalg.pinv(A.T @ A)
    se = np.sqrt(np.diag(cov))
    t = np.divide(coef, se, out=np.full_like(coef, np.inf), where=se > 0)
    pval = 2 * stats.t.sf(np.abs(t), dof)
    out = pd.DataFrame({"term": names, "coefficient": coef, "se": se, "t": t, "p": pval,
                        "effect": 2 * coef})
    out.loc[out.term.isin(["intercept", *covariates]), "effect"] = np.nan
    ss_tot = float(((y - y.mean()) ** 2).sum())
    out.attrs.update(r2=1 - float(resid @ resid) / ss_tot if ss_tot > 0 else np.nan,
                     residual_sd=float(np.sqrt(s2)), dof=dof)
    return out


def gain_from_effects(effects: Mapping[str, pd.DataFrame],
                      factors: Mapping[str, tuple[float, float]]) -> dict[str, dict[str, float]]:
    """Gain per output and setpoint, in actual units, from ``fit_effects`` tables.

    This is the form the online controller's ``ControllerConfig.gain`` takes.
    """
    out = {}
    for output, table in effects.items():
        coef = dict(zip(table.term, table.coefficient))
        out[output] = {n: float(coef[n] / ((hi - lo) / 2)) for n, (lo, hi) in factors.items()
                       if n in coef}
    return out


def propose_setpoints(gain: Mapping[str, Mapping[str, float]], current: Mapping[str, float],
                      measured: Mapping[str, float], targets: Mapping[str, float],
                      max_change: Mapping[str, float] | None = None) -> dict:
    """Smallest setpoint change that moves measured outputs to their targets.

    Returns the proposed setpoints, the change, the outputs the model predicts,
    and which setpoints were held at ``max_change``. This is a proposal for a
    new recipe version, which still needs review and an approved change.
    """
    outputs = list(targets)
    names = list(current)
    M = np.array([[gain.get(o, {}).get(s, 0.0) for s in names] for o in outputs])
    miss = np.array([targets[o] - measured[o] for o in outputs])
    delta = np.linalg.pinv(M) @ miss
    held = []
    if max_change:
        lim = np.array([max_change.get(s, np.inf) for s in names])
        clipped = np.clip(delta, -lim, lim)
        held = [s for s, a, b in zip(names, delta, clipped) if a != b]
        delta = clipped
    return {"setpoints": {s: current[s] + float(d) for s, d in zip(names, delta)},
            "change": {s: float(d) for s, d in zip(names, delta)},
            "predicted": {o: measured[o] + float(v) for o, v in zip(outputs, M @ delta)},
            "held": held}


def sample_size_two_means(delta: float, sigma: float, *, alpha: float = 0.05,
                          power: float = 0.8) -> int:
    """Runs per group to detect a difference ``delta`` between two means.

    Normal approximation with a two-sided test: n = 2 ((z_a/2 + z_b) sigma / delta)^2.
    """
    if delta <= 0 or sigma <= 0:
        raise ValueError("delta and sigma must be positive")
    z = stats.norm.ppf(1 - alpha / 2) + stats.norm.ppf(power)
    return int(np.ceil(2 * (z * sigma / delta) ** 2))
