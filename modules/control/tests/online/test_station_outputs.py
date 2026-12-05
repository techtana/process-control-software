"""The online controller learning from station test values instead of measurements."""

import dataclasses
from datetime import datetime, timedelta, timezone

import numpy as np
import pytest

from mfg_contracts import (AdjustmentLimits, ParameterDef, RecipeStatus, RecipeVersion, Run,
                           TestResult, ToolDef)
from r2r_control.online import (ControllerConfig, OnlineControlError, OnlineController,
                                event_table_from_records)

T0 = datetime(2027, 3, 1, 8, 0, tzinfo=timezone.utc)
TOOL = ToolDef(tool_id="SCREW-1", tool_type="screwdriver", parameters=(
    ParameterDef(name="torque_set", kind="setpoint", unit="N m", lower=1.0, upper=4.0),))
RECIPE = RecipeVersion(recipe_id="SCREW-A", version=1, tool_type="screwdriver",
                       setpoints={"torque_set": 2.0}, status=RecipeStatus.RELEASED,
                       created_at=T0, created_by="pe", change_id="C1")
LIMITS = AdjustmentLimits(recipe_id="SCREW-A", max_offset={"torque_set": 0.5},
                          created_at=T0, change_id="C2")
CONFIG = ControllerConfig(targets={"torque": 2.0}, gain={"torque": {"torque_set": 1.0}},
                          output_sources={"torque": "test_value"}, process_noise=0.02,
                          meas_noise=0.03)


def cycle(i, offset, bias, rng):
    """One station cycle: one unit, one torque reading."""
    used = 2.0 + offset
    at = T0 + timedelta(seconds=40 * i)
    run = Run(run_id=f"CY{i}", lot_id="WO1", tool_id="SCREW-1", recipe_id="SCREW-A",
              recipe_version=1, setpoints_recommended={"torque_set": used},
              setpoints_used={"torque_set": used}, started_at=at, ended_at=at,
              unit_ids=(f"SN{i}",))
    value = used + bias + rng.normal(0, 0.03)
    result = TestResult(result_id=f"CY{i}-T1", unit_id=f"SN{i}", tool_id="SCREW-1",
                        test_name="torque", passed=True, value=value, tested_at=at,
                        run_id=run.run_id)
    return run, result


def station(control: bool, n=300, seed=3):
    """A screwdriver whose delivered torque drifts down as the bit wears."""
    rng = np.random.default_rng(seed)
    ctrl = OnlineController(RECIPE, TOOL, LIMITS, CONFIG)
    bias, errors = 0.0, []
    for i in range(n):
        bias -= 0.002 + rng.normal(0, 0.003)
        offset = ctrl.recommend().offsets["torque_set"] if control else 0.0
        run, result = cycle(i, offset, bias, rng)
        errors.append(result.value - 2.0)
        ctrl.observe_values(run, {"torque": result.value})
    return ctrl, np.array(errors)


def test_a_station_is_held_on_target_from_its_own_test_values():
    _, open_loop = station(control=False)
    ctrl, closed = station(control=True)
    assert ctrl.source("torque") == "test_value" and ctrl.outputs_from("measurement") == ()
    assert ctrl.observed == 300 and ctrl.skipped == []
    # Late in the run the bit has worn by about half a newton metre; the
    # controller makes up for it within its approved limit of 0.5.
    assert abs(open_loop[-50:].mean()) > 0.4
    assert abs(closed[-50:].mean()) < 0.1
    assert np.mean(closed ** 2) < 0.2 * np.mean(open_loop ** 2)


def test_runs_without_a_value_or_setpoint_are_skipped_with_a_reason():
    ctrl = OnlineController(RECIPE, TOOL, LIMITS, CONFIG)
    run, _ = cycle(1, 0.0, 0.0, np.random.default_rng(1))
    assert not ctrl.observe_values(run, {})
    assert not ctrl.observe_values(run, {"torque": None})
    blind = dataclasses.replace(run, setpoints_used={}, setpoints_recommended={})
    assert not ctrl.observe_values(blind, {"torque": 2.0})
    assert [r for _, r in ctrl.skipped] == ["missing outputs ['torque']"] * 2 + [
        "missing setpoints used ['torque_set']"]
    assert ctrl.observed == 0


def test_output_sources_are_checked():
    with pytest.raises(OnlineControlError, match="without a target"):
        OnlineController(RECIPE, TOOL, LIMITS, ControllerConfig(
            targets={"torque": 2.0}, gain={"torque": {"torque_set": 1.0}},
            output_sources={"angle": "test_value"}))
    with pytest.raises(OnlineControlError, match="must be one of"):
        OnlineController(RECIPE, TOOL, LIMITS, ControllerConfig(
            targets={"torque": 2.0}, gain={"torque": {"torque_set": 1.0}},
            output_sources={"torque": "defects"}))


def test_station_test_values_reach_the_offline_toolkit():
    rng = np.random.default_rng(5)
    pairs = [cycle(i, 0.1 * (i % 3), 0.0, rng) for i in range(6)]
    retest = TestResult(result_id="CY0-T1-2", unit_id="SN0", tool_id="SCREW-1",
                        test_name="torque", passed=True, value=9.9, tested_at=T0, attempt=2,
                        run_id="CY0")
    table = event_table_from_records([r for r, _ in pairs], [], outputs=["torque"],
                                     test_results=[t for _, t in pairs] + [retest])
    frame = table.frame
    assert list(frame["torque_set_used"]) == pytest.approx([2.0, 2.1, 2.2] * 2)
    assert [float(v[0]) for v in frame["torque"]] == pytest.approx([t.value for _, t in pairs])
    assert frame["torque_time"][1] == pytest.approx(pairs[1][1].tested_at.timestamp())
