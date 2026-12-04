"""Regression tests for known issues fixed on 2026-12-03 (README "Known issues")."""

import dataclasses
import itertools

import numpy as np
import pytest

from r2r_control import synthetic
from r2r_control.components import FBIdentifier
from r2r_control.core.counterfactual import reconstruct, reconstruct_with_bands
from r2r_control.core.data_quality.doe import analyze_alias_structure


def test_missing_knob_or_feedforward_values_are_left_out_not_fatal():
    ds = synthetic.make_dataset(seed=1)
    inl = ds.inline
    frame = inl.frame.copy()
    frame.loc[10, inl.knob_cols_used[0]] = np.nan
    frame.loc[20, inl.ff_cols[1]] = np.nan
    gappy = dataclasses.replace(inl, frame=frame)
    assert gappy.complete_inputs_mask().sum() == inl.n_events - 2
    fb = FBIdentifier().identify(gappy, ds.doe)
    clean = FBIdentifier().identify(inl, ds.doe)
    assert np.allclose(fb.M, clean.M, atol=0.05)
    assert any("2 inline rows left out" in n for n in fb.provenance.notes)

    frame[inl.knob_cols_used[0]] = np.nan
    with pytest.raises(ValueError, match="every inline row"):
        FBIdentifier().identify(dataclasses.replace(inl, frame=frame), ds.doe)


def test_bands_accept_a_time_varying_baseline():
    ds = synthetic.make_dataset(seed=1)
    inl = ds.inline
    n = inl.n_events
    u0 = np.tile(ds.truth.u0, (n, 1)) + np.linspace(0, 0.1, n)[:, None]
    y, u = inl.y_matrix(), inl.used_knobs()
    r = reconstruct_with_bands(y, ds.truth.M, u, u0, rel_uncertainty_M=0.1,
                               u0_uncertainty=np.full(ds.truth.u0.shape, 0.05))
    base = reconstruct(y, ds.truth.M, u, u0)
    assert r.bands["median"].shape == y.shape
    finite = np.isfinite(y).all(axis=1)
    assert np.allclose(r.bands["median"][finite], base.y_nocontrol[finite], atol=0.2)


@pytest.mark.parametrize("make, resolution", [
    (lambda b: np.column_stack([b, b[:, 0] * b[:, 1] * b[:, 2]]), 4),   # D = ABC
    (lambda b: np.column_stack([b, b[:, 0] * b[:, 1]]), 3),             # D = AB
])
def test_alias_check_reports_the_design_resolution(make, resolution):
    base = np.array(list(itertools.product([-1, 1], repeat=3)), dtype=float)
    assert analyze_alias_structure(make(base), list("ABCD")).resolution == resolution
    full = np.array(list(itertools.product([-1, 1], repeat=4)), dtype=float)
    assert analyze_alias_structure(full, list("ABCD")).resolution is None
