"""The simulated line emits valid records and behaves like a process under drift."""

import dataclasses
import json
from datetime import timedelta

import numpy as np
import pytest

from mfg_contracts import (ChangeRequest, ChangeStatus, ContractError, Measurement,
                           RecipeAdjustment, RecipeStatus, Run, record_from_dict)
from mfg_sim import EPOCH, Fault, build_line


def run_open_loop(setup, n):
    return [setup.line.run_lot(setup.recipe) for _ in range(n)]


def outputs(steps, plant):
    return np.array([[s.true_outputs[n] for n in plant.outputs] for s in steps])


def test_same_seed_gives_identical_records_and_different_seed_does_not():
    a = [s.records for s in run_open_loop(build_line(seed=3), 20)]
    b = [s.records for s in run_open_loop(build_line(seed=3), 20)]
    c = [s.records for s in run_open_loop(build_line(seed=4), 20)]
    assert a == b
    assert a != c


def test_every_emitted_record_round_trips_and_joins_on_run_and_lot():
    setup = build_line(seed=0)
    for step in run_open_loop(setup, 5):
        for rec in step.records:
            assert record_from_dict(json.loads(json.dumps(rec.to_dict()))) == rec
        assert step.run.lot_id == step.lot.lot_id
        assert step.run.recipe_id == setup.recipe.recipe_id
        assert step.run.recipe_version == setup.recipe.version
        assert step.trace.run_id == step.run.run_id
        assert {m.parameter for m in step.measurements} == set(setup.plant.outputs)
        assert all(m.run_id == step.run.run_id for m in step.measurements)
        assert {m.parameter for m in step.incoming} == set(setup.plant.incoming)
        assert all(m.run_id is None and m.lot_id == step.lot.lot_id for m in step.incoming)
        assert all(m.measured_at == step.run.ended_at + timedelta(seconds=600)
                   for m in step.measurements)
    assert step.run.started_at == EPOCH + timedelta(seconds=4 * 900)


def test_tool_refuses_recipes_a_real_line_must_refuse():
    setup = build_line(seed=0)
    r = setup.recipe
    draft = dataclasses.replace(r, status=RecipeStatus.DRAFT)
    with pytest.raises(ValueError, match="only released"):
        setup.line.run_lot(draft)
    with pytest.raises(ValueError, match="tool type"):
        setup.line.run_lot(dataclasses.replace(r, tool_type="other"))
    with pytest.raises(ValueError, match="setpoints do not match"):
        setup.line.run_lot(dataclasses.replace(r, setpoints={"u0": 0.0}))
    with pytest.raises(ValueError, match="unknown sensors"):
        setup.line.run_lot(dataclasses.replace(r, collection=("nope",)))
    with pytest.raises(ValueError, match="unknown setpoints"):
        setup.line.run_lot(r, override={"nope": 1.0})
    other_tool = RecipeAdjustment(adjustment_id="A", recipe_id=r.recipe_id,
                                  recipe_version=r.version, tool_id="OTHER", offsets={},
                                  source="t", created_at=EPOCH, change_id="C")
    with pytest.raises(ValueError, match="is for tool"):
        setup.line.run_lot(r, adjustment=other_tool)
    other_version = dataclasses.replace(other_tool, tool_id=setup.tool.tool_id, recipe_version=9)
    with pytest.raises(ContractError):
        setup.line.run_lot(r, adjustment=other_version)
    assert setup.line.tool.runs_processed == 0, "a refused recipe must not consume a run"


def test_out_of_range_setpoints_are_limited_and_both_values_are_recorded():
    setup = build_line(seed=0, setpoint_range=1.0)
    name = setup.plant.setpoints[0]
    base = setup.recipe.setpoints[name]
    adj = RecipeAdjustment(adjustment_id="A1", recipe_id=setup.recipe.recipe_id,
                           recipe_version=1, tool_id=setup.tool.tool_id,
                           offsets={name: 3.0}, source="test", created_at=EPOCH,
                           change_id="CHG-T")
    run = setup.line.run_lot(setup.recipe, adjustment=adj).run
    assert run.adjustment_id == "A1"
    assert run.setpoints_recommended[name] == pytest.approx(base + 3.0)
    assert run.setpoints_used[name] == pytest.approx(base + 1.0)

    run = setup.line.run_lot(setup.recipe, override={name: base - 0.5}).run
    assert run.setpoints_recommended[name] == pytest.approx(base)
    assert run.setpoints_used[name] == pytest.approx(base - 0.5)


def test_setpoints_move_outputs_by_the_plant_gain():
    # Two lines with the same seed see the same lots and the same disturbance,
    # so the only difference between them is the setpoint that was moved.
    quiet = dict(noise_level=0.0, drift_std=0.0, dist_std=0.0)
    base, moved = build_line(seed=5, **quiet), build_line(seed=5, **quiet)
    plant = base.plant
    name = plant.setpoints[1]
    at_baseline = base.line.run_lot(base.recipe)
    shifted = moved.line.run_lot(
        moved.recipe, override={name: moved.recipe.setpoints[name] + 2.0})
    delta = outputs([shifted], plant) - outputs([at_baseline], plant)
    assert delta[0] == pytest.approx(2.0 * plant.gain[:, 1], abs=1e-9)


def test_metrology_sampling_skips_lots_without_changing_the_process():
    full = run_open_loop(build_line(seed=2, sampling=1.0), 200)
    setup = build_line(seed=2, sampling=0.4)
    sparse = run_open_loop(setup, 200)
    measured = sum(bool(s.measurements) for s in sparse)
    assert 55 <= measured <= 105
    assert all(len(s.measurements) in (0, len(setup.plant.outputs)) for s in sparse)
    assert [s.true_outputs for s in sparse] == [s.true_outputs for s in full]
    assert [s.run for s in sparse] == [s.run for s in full]


def test_measurements_track_the_true_outputs():
    setup = build_line(seed=1)
    steps = run_open_loop(setup, 100)
    err = [m.mean - s.true_outputs[m.parameter] for s in steps for m in s.measurements]
    assert abs(np.mean(err)) < 0.03
    assert 0.02 < np.std(err) < 0.1


def test_fault_shows_in_outputs_and_in_its_sensor_trace_only_while_active():
    quiet = dict(noise_level=0.01, drift_std=0.0, dist_std=0.0)
    healthy = build_line(seed=7, **quiet)
    fault = Fault(start_run=10, end_run=20, output_shift={"y0": 2.0}, sensor="s1",
                  sensor_shift=5.0)
    faulty = build_line(seed=7, faults=[fault], **quiet)
    h, f = run_open_loop(healthy, 30), run_open_loop(faulty, 30)
    dy = outputs(f, faulty.plant) - outputs(h, healthy.plant)
    active = np.zeros(30, dtype=bool)
    active[10:20] = True
    assert dy[active, 0] == pytest.approx(2.0)
    assert dy[~active] == pytest.approx(0.0)
    assert dy[:, 1] == pytest.approx(0.0)
    for i in range(30):
        tf = faulty.line.tool.read_trace(f[i].trace)
        th = healthy.line.tool.read_trace(h[i].trace)
        assert tf.shape == (4, 60) == (len(f[i].trace.sensors), f[i].trace.n_samples)
        diff = np.abs(tf - th).max(axis=1)
        assert diff[[0, 2, 3]] == pytest.approx(0.0)
        assert diff[1] == pytest.approx(5.0 if active[i] else 0.0)


def test_recipe_collection_decides_which_traces_are_reported():
    none = build_line(seed=0, collect_traces=False)
    assert none.line.run_lot(none.recipe).trace is None
    setup = build_line(seed=0)
    some = dataclasses.replace(setup.recipe, collection=("s2", "s0"))
    step = setup.line.run_lot(some)
    assert step.trace.sensors == ("s2", "s0")
    full = build_line(seed=0)
    all_rows = full.line.tool.read_trace(full.line.run_lot(full.recipe).trace)
    assert np.array_equal(setup.line.tool.read_trace(step.trace), all_rows[[2, 0]])


def test_a_controller_using_only_records_holds_the_line_on_target():
    """Close the loop through records alone: measurements in, adjustments out.

    The controller here is a deliberately plain EWMA. It is given a gain model
    and the targets, as an engineer would give them; everything else it learns
    from Run and Measurement records.
    """
    n, lam = 300, 0.4
    kwargs = dict(seed=11, drift_std=0.1, noise_level=0.05)
    open_setup = build_line(**kwargs)
    plant = open_setup.plant
    target = plant.nominal
    open_err = outputs(run_open_loop(open_setup, n), plant) - target

    setup = build_line(**kwargs)
    line, recipe = setup.line, setup.recipe
    names = plant.setpoints
    gain_pinv = np.linalg.pinv(plant.gain)
    est = np.zeros(len(plant.outputs))
    steps, changes = [], []
    pending: list[tuple[Run, tuple[Measurement, ...]]] = []
    for i in range(n):
        now = EPOCH + timedelta(seconds=900 * i)
        for run, meas in [p for p in pending if p[1][0].measured_at <= now]:
            pending.remove((run, meas))
            y = np.array([next(m.mean for m in meas if m.parameter == o) for o in plant.outputs])
            offset = np.array([run.setpoints_used[k] - recipe.setpoints[k] for k in names])
            est = (1 - lam) * est + lam * (y - target - plant.gain @ offset)
        change = ChangeRequest(
            change_id=f"CHG-AUTO-{i:05d}", target_kind="adjustment", target_id=f"ADJ-{i:05d}",
            summary="Automatic feedback adjustment within approved limits.",
            proposed_by="control", proposed_at=now, status=ChangeStatus.APPLIED,
            automatic=True, decided_by="control", decided_at=now, applied_at=now)
        adj = RecipeAdjustment(
            adjustment_id=f"ADJ-{i:05d}", recipe_id=recipe.recipe_id,
            recipe_version=recipe.version, tool_id=setup.tool.tool_id,
            offsets=dict(zip(names, (-gain_pinv @ est).tolist())), source="control",
            created_at=now, change_id=change.change_id)
        step = line.run_lot(recipe, adjustment=adj)
        changes.append(change)
        steps.append(step)
        if step.measurements:
            pending.append((step.run, step.measurements))

    closed_err = outputs(steps, plant) - target
    open_mse, closed_mse = np.mean(open_err ** 2), np.mean(closed_err ** 2)
    print(f"open-loop MSE {open_mse:.3f}, closed-loop MSE {closed_mse:.3f}")
    assert closed_mse < 0.5 * open_mse, (open_mse, closed_mse)
    assert all(s.run.adjustment_id == f"ADJ-{i:05d}" for i, s in enumerate(steps))
    assert all(c.permits_write and c.automatic for c in changes)
