"""A whole site on the simulated line: control, SPC, anomaly detection, holds, tickets."""

from datetime import timedelta

import numpy as np
import pytest

from mfg_change import STANDING_KIND, standing_target
from mfg_contracts import ChangeStatus, FacilityReading, ParameterDef, Severity, ToolDef
from mfg_recipe import ADJUSTMENT_KIND, LIMITS_KIND, RECIPE_KIND, RecipeError
from mfg_runtime import FDC_MODEL_KIND, HoldError, SimEquipment, Site, SiteError, ToolOnHold
from mfg_sim import EPOCH, Fault, build_line
from mfg_spc import LIMITS_KIND as CHART_KIND, estimate_limits
from r2r_control.online import ControllerConfig

RECIPE = "PROC-A"
INTERVAL = timedelta(seconds=900)


class Clock:
    def __init__(self):
        self.now = EPOCH - timedelta(days=1)

    def __call__(self):
        return self.now


def build(folder, faults=(), clock=None, seed=41):
    setup = build_line(seed=seed, drift_std=0.1, noise_level=0.05, faults=faults)
    clock = clock or Clock()
    exhaust = ToolDef(tool_id="EXH-1", tool_type="facility:exhaust", parameters=(
        ParameterDef(name="pressure", kind="sensor", lower=-500, upper=-100),))
    site = Site(folder, [setup.tool], equipment=[SimEquipment(setup.line)],
                facility_assets=[exhaust], clock=clock)
    return site, setup, clock


def approved(site, kind, target, summary="test change"):
    c = site.changes.propose(target_kind=kind, target_id=target, summary=summary,
                             proposed_by="engineer-1")
    return site.changes.approve(c.change_id, by="approver-1").change_id


def commission(site, setup):
    """What engineers do once: release the recipe, set limits, allow control."""
    plant = setup.plant
    site.recipes.create_draft(recipe_id=RECIPE, tool_type=setup.tool.tool_type,
                              setpoints=dict(setup.recipe.setpoints), created_by="engineer-1",
                              collection=setup.recipe.collection)
    site.release_recipe(RECIPE, 1, approved(site, RECIPE_KIND, f"{RECIPE}@1"))
    site.set_adjustment_limits(RECIPE, {s: 3.0 for s in plant.setpoints},
                               approved(site, LIMITS_KIND, RECIPE))
    standing = approved(site, STANDING_KIND, standing_target(ADJUSTMENT_KIND, "control"))
    site.changes.mark_applied(standing)
    return standing


def config(plant):
    return ControllerConfig(
        targets=dict(zip(plant.outputs, plant.nominal)),
        gain={o: {s: float(plant.gain[i, j]) for j, s in enumerate(plant.setpoints)}
              for i, o in enumerate(plant.outputs)})


def run(site, clock, tool_id, n, start):
    for i in range(start, start + n):
        clock.now = EPOCH + i * INTERVAL
        site.tick(clock.now)
        site.process_next(tool_id, RECIPE)
    return start + n


def test_a_commissioned_site_controls_detects_holds_and_restarts(tmp_path):
    fault = Fault(start_run=150, sensor="s1", sensor_shift=3.0)
    site, setup, clock = build(tmp_path, faults=[fault])
    tool = setup.tool.tool_id
    commission(site, setup)
    site.attach_controller(tool, RECIPE, config(setup.plant))

    i = run(site, clock, tool, 60, 0)
    # SPC limits from the controlled baseline, approved as a change
    y0 = [m.mean for m in site.collection.measurements(parameter="y0")]
    center, sigma = estimate_limits(y0)
    site.set_control_limits(approved(site, CHART_KIND, "Y0-T1"), parameter="y0",
                            tool_id=tool, center=center, sigma=sigma, rules=("beyond_3s",))
    # anomaly model from the first 60 runs' traces
    n = site.fdc.baseline_size(tool, RECIPE)
    assert n == 59                         # the last run's trace is not in yet
    with pytest.raises(SiteError, match="must be fdc_model"):
        site.fit_fdc(tool, RECIPE, approved(site, FDC_MODEL_KIND, f"{tool}|{RECIPE}|10"))
    site.fit_fdc(tool, RECIPE, approved(site, FDC_MODEL_KIND, f"{tool}|{RECIPE}|{n}"))

    i = run(site, clock, tool, 90, i)                    # healthy, controlled
    assert site.holds.active() == ()
    truth = site.equipment[tool].true_outputs
    y = np.array([[truth[r.run_id][o] for o in setup.plant.outputs]
                  for r in site.collection.runs()[20:150]])
    assert np.sqrt(np.mean((y - setup.plant.nominal) ** 2)) < 0.8

    # the fault starts at run 150; two flagged runs in a row put the tool on hold
    with pytest.raises(ToolOnHold):
        run(site, clock, tool, 10, i)
    hold = site.holds.active(tool)[0]
    assert hold.placed_by == "fdc"
    fdc_alarms = [a for a in site.alarms()
                  if a.source == "fdc" and a.severity is not Severity.INFO]
    assert fdc_alarms[0].run_id.endswith("R000151")
    assert fdc_alarms[-1].severity is Severity.CRITICAL and "s1." in fdc_alarms[-1].message
    ticket = site.tickets.open_tickets(tool)[0]
    assert ticket.priority == 1 and ticket.opened_by == "fdc"
    with pytest.raises(HoldError, match="only a person"):
        site.release_hold(hold.hold_id, by="fdc", note="auto")
    site.release_hold(hold.hold_id, by="technician-1", note="sensor s1 inspected")

    # every run so far traces to an applied automatic change
    changes = {c.target_id: c for c in site.changes.all()}
    for r in site.collection.runs():
        assert r.adjustment_id is not None
        c = changes[r.adjustment_id]
        assert c.automatic and c.status is ChangeStatus.APPLIED

    # restart: everything is rebuilt from the site folder
    status = site.status()
    again = Site(tmp_path, [setup.tool], equipment=[site.equipment[tool]], clock=clock,
                 facility_assets=[])
    assert again.fdc.is_fitted(tool, RECIPE)
    assert again.spc.points("Y0-T1") == site.spc.points("Y0-T1")
    assert len(again.alarms()) == len(site.alarms())
    assert again.status()["holds"] == status["holds"] == []
    ctrl = again.attach_controller(tool, RECIPE, config(setup.plant))
    assert ctrl.observed == site.controllers[(tool, RECIPE)].observed
    assert ctrl.estimator.d_hat == pytest.approx(site.controllers[(tool, RECIPE)].estimator.d_hat)


def test_change_requests_are_looked_up_not_trusted(tmp_path):
    site, setup, _ = build(tmp_path)
    site.recipes.create_draft(recipe_id=RECIPE, tool_type=setup.tool.tool_type,
                              setpoints=dict(setup.recipe.setpoints), created_by="engineer-1")
    proposed = site.changes.propose(target_kind=RECIPE_KIND, target_id=f"{RECIPE}@1",
                                    summary="s", proposed_by="engineer-1")
    with pytest.raises(SiteError, match="must be approved"):
        site.release_recipe(RECIPE, 1, proposed.change_id)
    wrong = approved(site, RECIPE_KIND, f"{RECIPE}@2")
    with pytest.raises(RecipeError, match="not recipe"):
        site.release_recipe(RECIPE, 1, wrong)
    assert site.changes.get(wrong).status is ChangeStatus.APPROVED, "a failed action applies nothing"
    with pytest.raises(Exception, match="no change"):
        site.release_recipe(RECIPE, 1, "CHG-999999")


def test_without_a_standing_approval_the_controller_does_not_act(tmp_path):
    site, setup, clock = build(tmp_path)
    tool = setup.tool.tool_id
    standing = commission(site, setup)
    site.attach_controller(tool, RECIPE, config(setup.plant))
    run(site, clock, tool, 5, 0)
    site.changes.mark_rolled_back(standing, note="controller under review")
    run(site, clock, tool, 5, 5)
    runs = site.collection.runs()
    assert all(r.adjustment_id for r in runs[:5])
    assert len({r.adjustment_id for r in runs[5:]}) == 1, "the last adjustment stays in force"


def test_spc_critical_alarm_holds_the_tool(tmp_path):
    site, setup, clock = build(tmp_path, faults=[Fault(start_run=40, output_shift={"y1": 25.0})])
    tool = setup.tool.tool_id
    commission(site, setup)
    site.set_control_limits(approved(site, CHART_KIND, "Y1"), parameter="y1",
                            center=float(setup.plant.nominal[1]), sigma=2.0,
                            rules=("beyond_3s",))
    with pytest.raises(ToolOnHold):
        run(site, clock, tool, 60, 0)
    hold = site.holds.active(tool)[0]
    assert hold.placed_by == "spc" and "beyond 3 sigma" in hold.reason
    assert site.tickets.open_tickets() == (), "SPC alarms are process problems, not repairs"


def test_facility_alarms_open_tickets_but_never_hold_tools(tmp_path):
    site, setup, clock = build(tmp_path)
    clock.now = EPOCH
    alarms = site.ingest_facility([FacilityReading(asset_id="EXH-1", sensor="pressure",
                                                   value=-50.0, measured_at=EPOCH)])
    assert alarms[0].severity is Severity.CRITICAL
    assert site.tickets.open_tickets("EXH-1")[0].priority == 1
    assert site.holds.active() == ()
    silent = site.check_facility(EPOCH + timedelta(minutes=5))
    assert silent and site.tickets.open_tickets("EXH-1")
