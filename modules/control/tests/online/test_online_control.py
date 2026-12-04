"""The online controller on the simulated line, through records only."""

import dataclasses
from datetime import timedelta

import numpy as np
import pytest

from mfg_contracts import AdjustmentLimits, RecipeAdjustment
from mfg_sim import EPOCH, build_line
from r2r_control.online import (ControllerConfig, OnlineControlError, OnlineController,
                                event_table_from_records)

LINE = dict(seed=31, drift_std=0.1, noise_level=0.05)


def gain_dict(plant, scale=1.0):
    return {o: {s: scale * float(plant.gain[i, j]) for j, s in enumerate(plant.setpoints)}
            for i, o in enumerate(plant.outputs)}


def limits_for(setup, limit=4.0):
    return AdjustmentLimits(recipe_id=setup.recipe.recipe_id,
                            max_offset={s: limit for s in setup.plant.setpoints},
                            created_at=EPOCH, change_id="CHG-L")


def run_closed(setup, ctrl, n):
    steps, recs = [], []
    for i in range(n):
        rec = ctrl.recommend()
        adj = RecipeAdjustment(adjustment_id=f"A{i}", recipe_id=setup.recipe.recipe_id,
                               recipe_version=setup.recipe.version, tool_id=setup.tool.tool_id,
                               offsets=rec.offsets, source="control", created_at=EPOCH,
                               change_id=f"C{i}")
        step = setup.line.run_lot(setup.recipe, adjustment=adj)
        incoming = {m.parameter: m.mean for m in step.incoming}
        ctrl.observe(step.run, step.measurements, incoming)
        steps.append(step)
        recs.append(rec)
    return steps, recs


def mse(steps, plant, target):
    y = np.array([[s.true_outputs[o] for o in plant.outputs] for s in steps])
    return float(np.mean((y - target) ** 2))


def test_controller_holds_target_and_never_leaves_its_limits():
    open_setup = build_line(**LINE)
    plant = open_setup.plant
    open_mse = mse([open_setup.line.run_lot(open_setup.recipe) for _ in range(300)],
                   plant, plant.nominal)
    setup = build_line(**LINE)
    ctrl = OnlineController(setup.recipe, setup.tool, limits_for(setup, 1.5), ControllerConfig(
        targets=dict(zip(plant.outputs, plant.nominal)), gain=gain_dict(plant)))
    steps, recs = run_closed(setup, ctrl, 300)
    # The fast part of the disturbance (AR 0.85) cannot be predicted a run ahead,
    # which leaves about 0.3 of the open-loop error even with a perfect model.
    assert mse(steps, plant, plant.nominal) < 0.45 * open_mse
    for r in recs:
        assert all(abs(v) <= 1.5 + 1e-12 for v in r.offsets.values())
    assert ctrl.observed == 300 and ctrl.skipped == []


def test_a_gain_model_off_by_half_still_controls():
    setup = build_line(**LINE)
    plant = setup.plant
    ctrl = OnlineController(setup.recipe, setup.tool, limits_for(setup), ControllerConfig(
        targets=dict(zip(plant.outputs, plant.nominal)), gain=gain_dict(plant, 1.5)))
    steps, _ = run_closed(setup, ctrl, 300)
    ref = build_line(**LINE)
    open_mse = mse([ref.line.run_lot(ref.recipe) for _ in range(300)], plant, plant.nominal)
    assert mse(steps, plant, plant.nominal) < 0.5 * open_mse


def test_limits_bind_and_are_reported():
    setup = build_line(**LINE)
    plant = setup.plant
    far = {o: v + 50.0 for o, v in zip(plant.outputs, plant.nominal)}
    ctrl = OnlineController(setup.recipe, setup.tool, limits_for(setup, 0.5),
                            ControllerConfig(targets=far, gain=gain_dict(plant)))
    step = setup.line.run_lot(setup.recipe)
    ctrl.observe(step.run, step.measurements)
    rec = ctrl.recommend()
    assert set(rec.at_limit) == set(plant.setpoints)
    assert all(abs(v) == pytest.approx(0.5) for v in rec.offsets.values())


def test_rebase_keeps_the_estimate_consistent():
    setup = build_line(**LINE)
    plant = setup.plant
    cfg = ControllerConfig(targets=dict(zip(plant.outputs, plant.nominal)), gain=gain_dict(plant))
    ctrl = OnlineController(setup.recipe, setup.tool, limits_for(setup), cfg)
    run_closed(setup, ctrl, 50)
    before = ctrl.recommend()
    new_setpoints = {s: setup.recipe.setpoints[s] + before.offsets[s] for s in plant.setpoints}
    v2 = dataclasses.replace(setup.recipe, version=2, setpoints=new_setpoints)
    ctrl.rebase(v2, limits_for(setup))
    after = ctrl.recommend()
    # the new recipe already contains the old offsets, so little further move is needed
    assert max(abs(v) for v in after.offsets.values()) < 0.2 * max(
        abs(v) for v in before.offsets.values()) + 0.05
    for o in plant.outputs:
        assert after.predicted[o] == pytest.approx(before.predicted[o], abs=0.2)


def test_feedforward_from_incoming_measurements_helps():
    kw = dict(seed=8, drift_std=0.0, noise_level=0.02, dist_std=0.05)
    results = {}
    for use_ff in (False, True):
        setup = build_line(**kw)
        plant = setup.plant
        plant.incoming_gain[:] = plant.incoming_gain * 5.0     # make incoming matter
        ff = ({o: {p: float(plant.incoming_gain[i, j]) for j, p in enumerate(plant.incoming)}
               for i, o in enumerate(plant.outputs)} if use_ff else {})
        ctrl = OnlineController(setup.recipe, setup.tool, limits_for(setup), ControllerConfig(
            targets=dict(zip(plant.outputs, plant.nominal)), gain=gain_dict(plant), ff_gain=ff))
        steps = []
        for i in range(200):
            _, incoming = setup.line.arrive()          # inspected before the run
            values = {m.parameter: m.mean for m in incoming}
            rec = ctrl.recommend(values)
            adj = RecipeAdjustment(adjustment_id=f"A{i}", recipe_id=setup.recipe.recipe_id,
                                   recipe_version=1, tool_id=setup.tool.tool_id,
                                   offsets=rec.offsets, source="control", created_at=EPOCH,
                                   change_id=f"C{i}")
            step = setup.line.run_lot(setup.recipe, adjustment=adj)
            ctrl.observe(step.run, step.measurements, values)
            steps.append(step)
        results[use_ff] = mse(steps, plant, plant.nominal)
    assert results[True] < 0.3 * results[False], results


def test_runs_it_cannot_use_are_skipped_with_a_reason():
    setup = build_line(**LINE)
    plant = setup.plant
    ctrl = OnlineController(setup.recipe, setup.tool, limits_for(setup), ControllerConfig(
        targets=dict(zip(plant.outputs, plant.nominal)), gain=gain_dict(plant),
        ff_gain={plant.outputs[0]: {plant.incoming[0]: 0.5}}))
    step = setup.line.run_lot(setup.recipe)
    assert not ctrl.observe(step.run, step.measurements[:1], {plant.incoming[0]: 0.0})
    assert not ctrl.observe(step.run, step.measurements, {})
    other = dataclasses.replace(step.run, recipe_id="OTHER")
    assert not ctrl.observe(other, step.measurements, {plant.incoming[0]: 0.0})
    assert [r for _, r in ctrl.skipped] == [f"missing outputs ['{plant.outputs[1]}']",
                                            "missing incoming measurements",
                                            "another tool or recipe"]
    with pytest.raises(OnlineControlError, match="all zero"):
        OnlineController(setup.recipe, setup.tool, limits_for(setup),
                         ControllerConfig(targets={"y0": 0.0}, gain={}))


def test_records_become_an_event_table_for_the_offline_toolkit():
    setup = build_line(seed=2, sampling=0.5)
    steps = [setup.line.run_lot(setup.recipe) for _ in range(40)]
    runs = [s.run for s in steps]
    meas = [m for s in steps for m in (*s.incoming, *s.measurements)]
    et = event_table_from_records(runs, meas, outputs=setup.plant.outputs,
                                  incoming=setup.plant.incoming)
    assert et.n_events == 40 and et.n_knob == len(setup.plant.setpoints)
    measured = np.array([bool(s.measurements) for s in steps])
    assert np.array_equal(et.measured_mask(setup.plant.outputs[0]), measured)
    assert et.control_off_mask().all()
    assert not np.isnan(et.ff()).any()
    y = et.y_matrix()
    first = next(i for i, s in enumerate(steps) if s.measurements)
    assert y[first, 0] == pytest.approx(steps[first].measurements[0].mean)
    assert et.frame["timestamp"].iloc[1] - et.frame["timestamp"].iloc[0] == timedelta(
        seconds=900).total_seconds()


def test_no_move_before_the_first_measured_run():
    setup = build_line(**LINE)
    plant = setup.plant
    ctrl = OnlineController(setup.recipe, setup.tool, limits_for(setup), ControllerConfig(
        targets=dict(zip(plant.outputs, plant.nominal)), gain=gain_dict(plant)))
    first = ctrl.recommend()
    assert all(v == 0.0 for v in first.offsets.values()) and first.at_limit == ()
    step = setup.line.run_lot(setup.recipe)
    assert ctrl.observe(step.run, step.measurements)
    after = ctrl.recommend()
    assert after.at_limit == ()
    for o, t in zip(plant.outputs, plant.nominal):
        assert after.predicted[o] == pytest.approx(t, abs=0.1)   # move penalty: nearly
