"""An engineer's experiment on the simulated line, end to end."""

import numpy as np
import pandas as pd
import pytest

from mfg_sim import build_line
from mfg_workbench import (fit_effects, fractional_factorial, full_factorial, gain_from_effects,
                           propose_setpoints, run_table, sample_size_two_means)


def test_full_factorial_shape_and_randomisation():
    d = full_factorial({"a": (0, 10), "b": (1, 3)}, center_points=2, replicates=2, seed=1)
    assert len(d) == 10 and list(d.run_order) == list(range(1, 11))
    assert sorted(d["a"].unique()) == [0, 5, 10]
    assert (d[["a.coded", "b.coded"]].abs().sum(axis=1) == 0).sum() == 2
    assert not d["a.coded"].tolist() == sorted(d["a.coded"].tolist())
    with pytest.raises(ValueError, match="low must be below"):
        full_factorial({"a": (1, 1)})


def test_fractional_factorial_generators():
    d = fractional_factorial({k: (-1, 1) for k in "ABCD"}, {"D": ("A", "B", "C")})
    assert len(d) == 8
    assert (d["D.coded"] == d["A.coded"] * d["B.coded"] * d["C.coded"]).all()
    with pytest.raises(ValueError, match="two or more"):
        fractional_factorial({k: (-1, 1) for k in "ABC"}, {"C": ("A",)})


def test_experiment_on_the_line_recovers_the_gain_and_proposes_a_recipe():
    setup = build_line(seed=12, noise_level=0.05, drift_std=0.0, dist_std=0.05)
    plant, recipe = setup.plant, setup.recipe
    factors = {s: (recipe.setpoints[s] - 1.0, recipe.setpoints[s] + 1.0) for s in plant.setpoints}
    design = full_factorial(factors, center_points=3, replicates=2, seed=3)
    records = []
    for _, row in design.iterrows():
        step = setup.line.run_lot(recipe, override={s: row[s] for s in plant.setpoints})
        records.extend(step.records)

    table = run_table(records)
    assert len(table) == len(design)
    assert {f"used.{s}" for s in plant.setpoints} <= set(table.columns)
    assert {f"in.{x}" for x in plant.incoming} <= set(table.columns)
    data = table.rename(columns={f"used.{s}": s for s in plant.setpoints})

    incoming = [f"in.{x}" for x in plant.incoming]
    effects = {o: fit_effects(data, factors, f"out.{o}", covariates=incoming)
               for o in plant.outputs}
    gain = gain_from_effects(effects, factors)
    for i, o in enumerate(plant.outputs):
        for j, s in enumerate(plant.setpoints):
            assert gain[o][s] == pytest.approx(plant.gain[i, j], abs=0.1)
        assert effects[o].attrs["r2"] > 0.9

    measured = {o: float(data[f"out.{o}"].iloc[-5:].mean()) for o in plant.outputs}
    targets = {o: measured[o] + 0.5 for o in plant.outputs}
    prop = propose_setpoints(gain, dict(recipe.setpoints), measured, targets)
    assert prop["predicted"] == pytest.approx(targets)
    held = propose_setpoints(gain, dict(recipe.setpoints), measured, targets,
                             max_change={s: 0.01 for s in plant.setpoints})
    assert set(held["held"]) <= set(plant.setpoints) and held["held"]


def test_fit_effects_reports_uncertainty_and_refuses_too_few_runs():
    rng = np.random.default_rng(0)
    d = full_factorial({"a": (0, 2), "b": (0, 2)}, replicates=3)
    d["y"] = 1 + 2 * d["a.coded"] + rng.normal(0, 0.1, len(d))
    t = fit_effects(d, {"a": (0, 2), "b": (0, 2)}, "y", interactions=True).set_index("term")
    assert t.loc["a", "effect"] == pytest.approx(4, abs=0.2) and t.loc["a", "p"] < 1e-6
    assert t.loc["b", "p"] > 0.01 and "a:b" in t.index
    with pytest.raises(ValueError, match="cannot fit"):
        fit_effects(d.head(3), {"a": (0, 2), "b": (0, 2)}, "y")


def test_sample_size():
    assert sample_size_two_means(1.0, 1.0) == 16
    assert sample_size_two_means(0.5, 1.0, power=0.9) == 85
    with pytest.raises(ValueError):
        sample_size_two_means(0, 1)


def test_run_table_handles_unmeasured_runs():
    setup = build_line(seed=1, sampling=0.0)
    records = setup.line.run_lot(setup.recipe).records
    t = run_table(records)
    assert len(t) == 1 and not any(c.startswith("out.") for c in t.columns)
    assert isinstance(t, pd.DataFrame)
