"""A whole site on the simulated line: control, SPC, anomaly detection, holds, tickets."""

from datetime import timedelta

import numpy as np
import pytest

from mfg_access import USER_ACCESS_KIND, AccessError
from mfg_quality import ParameterSpec
from mfg_change import STANDING_KIND, standing_target
from mfg_contracts import (AccessDenied, ChangeStatus, FacilityReading, JsonlLog,
                           ParameterDef, Severity, ToolDef)
from mfg_recipe import ADJUSTMENT_KIND, LIMITS_KIND, RECIPE_KIND, RecipeError
from mfg_runtime import (FDC_MODEL_KIND, SimEquipment, Site, SiteError, SiteLocked,
                         ToolOnHold)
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
    staff(site)
    return site, setup, clock


STAFF = {"eng-1": ("process_engineer", "process_control_engineer", "equipment_engineer"),
         "approver-1": ("change_approver",),
         "technician-1": ("technician",),
         "quality-1": ("quality_engineer",),
         "feed-1": ("facility_feed",)}


def add_account(site, user_id, roles, **kw):
    """An account change, proposed by one admin, approved by the other."""
    c = site.propose_change("admin-1", target_kind=USER_ACCESS_KIND, target_id=user_id,
                            summary=f"Account for {user_id}")
    site.approve_change("admin-2", c.change_id)
    return site.change_account("admin-1", c.change_id, roles=roles, **kw)


def staff(site):
    site.access.bootstrap({"admin-1": "Admin One", "admin-2": "Admin Two"})
    for user_id, roles in STAFF.items():
        add_account(site, user_id, roles, display_name=user_id)


def approved(site, kind, target, summary="test change"):
    c = site.propose_change("eng-1", target_kind=kind, target_id=target, summary=summary)
    return site.approve_change("approver-1", c.change_id).change_id


def commission(site, setup):
    """What engineers do once: release the recipe, set limits, allow control."""
    plant = setup.plant
    site.draft_recipe("eng-1", recipe_id=RECIPE, tool_type=setup.tool.tool_type,
                      setpoints=dict(setup.recipe.setpoints),
                      collection=setup.recipe.collection)
    site.release_recipe("eng-1", RECIPE, 1, approved(site, RECIPE_KIND, f"{RECIPE}@1"))
    site.set_adjustment_limits("eng-1", RECIPE, {s: 3.0 for s in plant.setpoints},
                               approved(site, LIMITS_KIND, RECIPE))
    standing = approved(site, STANDING_KIND, standing_target(ADJUSTMENT_KIND, "control"))
    site.apply_change("eng-1", standing)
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
    site.attach_controller("eng-1", tool, RECIPE, config(setup.plant))

    i = run(site, clock, tool, 60, 0)
    # SPC limits from the controlled baseline, approved as a change
    y0 = [m.mean for m in site.collection.measurements(parameter="y0")]
    center, sigma = estimate_limits(y0)
    site.set_control_limits("eng-1", approved(site, CHART_KIND, "Y0-T1"), parameter="y0",
                            tool_id=tool, center=center, sigma=sigma, rules=("beyond_3s",))
    # anomaly model from the first 60 runs' traces
    n = site.fdc.baseline_size(tool, RECIPE)
    assert n == 59                         # the last run's trace is not in yet
    with pytest.raises(SiteError, match="must be fdc_model"):
        site.fit_fdc("eng-1", tool, RECIPE, approved(site, FDC_MODEL_KIND, f"{tool}|{RECIPE}|10"))
    site.fit_fdc("eng-1", tool, RECIPE, approved(site, FDC_MODEL_KIND, f"{tool}|{RECIPE}|{n}"))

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
    # caught within its first two runs; a run whose setpoints fall outside the
    # anomaly baseline is not judged, which can delay detection by one run
    assert fdc_alarms[0].run_id.endswith(("R000151", "R000152"))
    assert fdc_alarms[-1].severity is Severity.CRITICAL and "s1." in fdc_alarms[-1].message
    tickets = {("baseline" in t.title): t for t in site.tickets.open_tickets(tool)}
    ticket = tickets[False]
    assert ticket.priority == 1 and ticket.opened_by == "fdc"
    # the controller moved setpoints past the anomaly baseline: a refit is asked for
    assert tickets[True].priority == 2 and "refit" in tickets[True].title
    with pytest.raises(AccessError, match="has no account"):
        site.release_hold("fdc", hold.hold_id, note="auto")
    with pytest.raises(AccessError, match="lacks 'release_hold'"):
        site.release_hold("approver-1", hold.hold_id, note="looks fine")
    site.release_hold("technician-1", hold.hold_id, note="sensor s1 inspected")
    assert site.holds.all()[0].released_by == "technician-1"

    # every run so far traces to an applied automatic change
    changes = {c.target_id: c for c in site.changes.all()}
    for r in site.collection.runs():
        assert r.adjustment_id is not None
        c = changes[r.adjustment_id]
        assert c.automatic and c.status is ChangeStatus.APPLIED

    # restart: everything is rebuilt from the site folder
    status = site.status()
    alarm_count = len(site.alarms())
    with pytest.raises(SiteLocked):
        Site(tmp_path, [setup.tool], clock=clock)       # one process per site folder
    site.close()
    again = Site(tmp_path, [setup.tool], equipment=[site.equipment[tool]], clock=clock,
                 facility_assets=[])
    assert again.fdc.is_fitted(tool, RECIPE)
    assert again.spc.points("Y0-T1") == site.spc.points("Y0-T1")
    assert len(again.alarms()) == alarm_count
    assert again.status()["holds"] == status["holds"] == []
    ctrl = again.controllers[(tool, RECIPE)]               # re-attached on start
    assert ctrl.config == config(setup.plant)
    assert ctrl.observed == site.controllers[(tool, RECIPE)].observed
    assert ctrl.estimator.d_hat == pytest.approx(site.controllers[(tool, RECIPE)].estimator.d_hat)


def test_change_requests_are_looked_up_not_trusted(tmp_path):
    site, setup, _ = build(tmp_path)
    site.draft_recipe("eng-1", recipe_id=RECIPE, tool_type=setup.tool.tool_type,
                      setpoints=dict(setup.recipe.setpoints))
    proposed = site.propose_change("eng-1", target_kind=RECIPE_KIND,
                                   target_id=f"{RECIPE}@1", summary="s")
    with pytest.raises(SiteError, match="must be approved"):
        site.release_recipe("eng-1", RECIPE, 1, proposed.change_id)
    wrong = approved(site, RECIPE_KIND, f"{RECIPE}@2")
    with pytest.raises(RecipeError, match="not recipe"):
        site.release_recipe("eng-1", RECIPE, 1, wrong)
    assert site.changes.get(wrong).status is ChangeStatus.APPROVED, "a failed action applies nothing"
    with pytest.raises(Exception, match="no change"):
        site.release_recipe("eng-1", RECIPE, 1, "CHG-999999")


def test_without_a_standing_approval_the_controller_does_not_act(tmp_path):
    site, setup, clock = build(tmp_path)
    tool = setup.tool.tool_id
    standing = commission(site, setup)
    site.attach_controller("eng-1", tool, RECIPE, config(setup.plant))
    run(site, clock, tool, 5, 0)
    site.roll_back_change("eng-1", standing, note="controller under review")
    run(site, clock, tool, 5, 5)
    runs = site.collection.runs()
    assert all(r.adjustment_id for r in runs[:5])
    assert len({r.adjustment_id for r in runs[5:]}) == 1, "the last adjustment stays in force"


def test_spc_critical_alarm_holds_the_tool(tmp_path):
    site, setup, clock = build(tmp_path, faults=[Fault(start_run=40, output_shift={"y1": 25.0})])
    tool = setup.tool.tool_id
    commission(site, setup)
    site.set_control_limits("eng-1", approved(site, CHART_KIND, "Y1"), parameter="y1",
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
    alarms = site.ingest_facility("feed-1", [FacilityReading(asset_id="EXH-1", sensor="pressure",
                                                   value=-50.0, measured_at=EPOCH)])
    assert alarms[0].severity is Severity.CRITICAL
    assert site.tickets.open_tickets("EXH-1")[0].priority == 1
    assert site.holds.active() == ()
    silent = site.check_facility(EPOCH + timedelta(minutes=5))
    assert silent and site.tickets.open_tickets("EXH-1")


def test_people_can_only_do_what_their_roles_allow(tmp_path):
    site, setup, _ = build(tmp_path)
    site.draft_recipe("eng-1", recipe_id=RECIPE, tool_type=setup.tool.tool_type,
                      setpoints=dict(setup.recipe.setpoints))
    with pytest.raises(AccessError, match="lacks 'draft_recipe'"):
        site.draft_recipe("approver-1", recipe_id=RECIPE, tool_type=setup.tool.tool_type,
                          setpoints=dict(setup.recipe.setpoints))
    c = site.propose_change("eng-1", target_kind=RECIPE_KIND, target_id=f"{RECIPE}@1",
                            summary="Release v1")
    for actor in ("technician-1", "admin-1", "someone"):
        with pytest.raises(AccessError):
            site.approve_change(actor, c.change_id)
    site.approve_change("approver-1", c.change_id)
    with pytest.raises(AccessError, match="lacks 'apply:recipe'"):
        site.release_recipe("approver-1", RECIPE, 1, c.change_id)
    site.release_recipe("eng-1", RECIPE, 1, c.change_id)
    with pytest.raises(SiteError, match="applied by their own action"):
        site.apply_change("eng-1", c.change_id)

    denied = site.store.log("access").find(AccessDenied)
    assert [(d.actor, d.action) for d in denied] == [
        ("approver-1", "draft_recipe"), ("technician-1", "approve:recipe"),
        ("admin-1", "approve:recipe"), ("someone", "approve:recipe"),
        ("approver-1", "apply:recipe")]
    assert all(d.target and d.reason for d in denied)


def test_account_changes_are_changes_and_deactivation_takes_effect(tmp_path):
    site, setup, _ = build(tmp_path)
    c = site.propose_change("admin-1", target_kind=USER_ACCESS_KIND, target_id="admin-2",
                            summary="Give admin-2 approval rights")
    with pytest.raises(SiteError, match="its own user"):
        site.approve_change("admin-2", c.change_id)
    add_account(site, "approver-1", None, active=False)
    p = site.propose_change("eng-1", target_kind=RECIPE_KIND, target_id=f"{RECIPE}@1",
                            summary="s")
    with pytest.raises(AccessError, match="deactivated"):
        site.approve_change("approver-1", p.change_id)
    assert [a.active for a in site.access.history("approver-1")] == [True, False]
    applied = [x for x in site.changes.all() if x.target_kind == USER_ACCESS_KIND]
    assert all(x.status is ChangeStatus.APPLIED for x in applied if x.target_id != "admin-2")


def test_a_detached_controller_stays_detached_after_restart(tmp_path):
    site, setup, clock = build(tmp_path)
    tool = setup.tool.tool_id
    commission(site, setup)
    site.attach_controller("eng-1", tool, RECIPE, config(setup.plant))
    with pytest.raises(AccessError):
        site.detach_controller("technician-1", tool, RECIPE)
    site.detach_controller("eng-1", tool, RECIPE)
    with pytest.raises(SiteError, match="no controller"):
        site.detach_controller("eng-1", tool, RECIPE)
    site.close()
    with Site(tmp_path, [setup.tool], clock=clock) as again:
        assert again.controllers == {}
    with Site(tmp_path, [setup.tool], clock=clock) as again:   # the lock was released
        assert again.status()["holds"] == []


def test_an_unfitted_anomaly_baseline_survives_a_restart(tmp_path):
    site, setup, clock = build(tmp_path)
    tool = setup.tool.tool_id
    commission(site, setup)
    run(site, clock, tool, 12, 0)
    n = site.fdc.baseline_size(tool, RECIPE)
    assert n == 11
    site.close()
    with Site(tmp_path, [setup.tool], clock=clock) as again:
        assert again.fdc.baseline_size(tool, RECIPE) == n
        assert not again.fdc.is_fitted(tool, RECIPE)


def test_a_file_based_site_is_migrated_to_sqlite(tmp_path):
    from mfg_runtime import migrate_to_sqlite
    setup = build_line(seed=41, drift_std=0.1, noise_level=0.05)
    clock = Clock()
    site = Site(tmp_path, [setup.tool], equipment=[SimEquipment(setup.line)], clock=clock,
                storage="jsonl")
    staff(site)
    commission(site, setup)
    site.attach_controller("eng-1", setup.tool.tool_id, RECIPE, config(setup.plant))
    run(site, clock, setup.tool.tool_id, 20, 0)
    before = list(site.records())
    site.close()

    with pytest.raises(SiteError, match="migrate them first"):
        Site(tmp_path, [setup.tool], clock=clock)
    counts = migrate_to_sqlite(tmp_path)
    assert sum(counts.values()) == len(before)
    assert not list(tmp_path.glob("*.jsonl")) and list(tmp_path.glob("*.jsonl.migrated"))
    with Site(tmp_path, [setup.tool], clock=clock) as again:
        assert list(again.records()) == before
        assert (setup.tool.tool_id, RECIPE) in again.controllers
        assert again.collection.run_count() == 19
    with pytest.raises(SiteError, match="already holds records"):
        migrate_to_sqlite(tmp_path)


def test_opening_a_large_site_reads_no_log_in_full(tmp_path, monkeypatch):
    from mfg_contracts import SqliteLog
    fault = Fault(start_run=10_000, sensor="s1", sensor_shift=3.0)   # never active
    site, setup, clock = build(tmp_path, faults=[fault])
    tool = setup.tool.tool_id
    commission(site, setup)
    site.attach_controller("eng-1", tool, RECIPE, config(setup.plant))
    i = run(site, clock, tool, 40, 0)
    y0 = [m.mean for m in site.collection.measurements(parameter="y0")]
    center, sigma = estimate_limits(y0)
    site.set_control_limits("eng-1", approved(site, CHART_KIND, "Y0-T1"), parameter="y0",
                            tool_id=tool, center=center, sigma=sigma, rules=("beyond_3s",))
    n = site.fdc.baseline_size(tool, RECIPE)
    site.fit_fdc("eng-1", tool, RECIPE, approved(site, FDC_MODEL_KIND, f"{tool}|{RECIPE}|{n}"))
    run(site, clock, tool, 160, i)
    points = site.spc.points("Y0-T1")
    estimate = site.controllers[(tool, RECIPE)].estimator.d_hat.copy()
    site.close()

    def no_full_scan(self):
        raise AssertionError(f"log {self.name!r} was read in full")

    monkeypatch.setattr(SqliteLog, "__iter__", no_full_scan)
    with Site(tmp_path, [setup.tool], clock=clock) as again:
        assert again.fdc.is_fitted(tool, RECIPE)
        assert again.spc.points("Y0-T1") == points[-again.spc.max_points:]
        assert again.controllers[(tool, RECIPE)].estimator.d_hat == pytest.approx(estimate)
        assert again.status()["pending_changes"] == 0
        assert len(again.recent_alarms(10)) <= 10


def test_tickets_are_worked_by_people_with_the_right(tmp_path):
    site, setup, _ = build(tmp_path)
    t = site.open_ticket("eng-1", title="Replace probe", asset_id="SIM-TOOL-01", priority=3)
    with pytest.raises(AccessError, match="work_tickets"):
        site.start_ticket("quality-1", t.ticket_id)
    assert site.start_ticket("technician-1", t.ticket_id).assignee == "technician-1"
    done = site.close_ticket("technician-1", t.ticket_id, resolution="probe replaced")
    assert not done.is_open
    with pytest.raises(AccessError, match="feed_facility"):
        site.ingest_facility("technician-1", [])


def test_material_is_received_inspected_and_scored(tmp_path):
    from mfg_contracts import CertificateValue, Decision, MaterialLot, Measurement
    from mfg_quality import MaterialSpec, ParameterSpec
    site, setup, clock = build(tmp_path)
    clock.now = EPOCH
    spec = MaterialSpec("HF-49", {"assay": ParameterSpec(48.5, 49.5, coa_tolerance=0.2)})
    for i, (coa, ours) in enumerate([(49.0, 49.05), (49.4, 49.0)]):
        ml = f"ML{i}"
        site.receive_material("quality-1", MaterialLot(
            material_lot_id=ml, material_id="HF-49", supplier_id="SUP1",
            received_at=EPOCH, quantity=20), [CertificateValue(
                material_lot_id=ml, parameter="assay", value=coa, issued_at=EPOCH)])
        d = site.inspect_material("quality-1", ml, spec, [Measurement(
            measurement_id=f"IQC-M{i}", lot_id=ml, parameter="assay", values=(ours,),
            measured_at=EPOCH, source_tool_id="LAB")])
    assert [x.decision for x in (*site.dispositions("ML0"), *site.dispositions("ML1"))] == [
        Decision.ACCEPT, Decision.HOLD]
    score = site.supplier_scores()["SUP1"]
    assert score.lots == 2 and score.accepted == 1 and score.held == 1
    with pytest.raises(SiteError, match="already recorded"):
        site.receive_material("quality-1", MaterialLot(
            material_lot_id="ML0", material_id="HF-49", supplier_id="SUP1",
            received_at=EPOCH, quantity=1))
    with pytest.raises(AccessError, match="receive_material"):
        site.receive_material("eng-1", MaterialLot(
            material_lot_id="ML9", material_id="HF-49", supplier_id="SUP1",
            received_at=EPOCH, quantity=1))


def test_lots_are_released_traced_and_complaints_investigated(tmp_path):
    from mfg_contracts import Complaint, Decision, MaterialLot, MaterialUse
    site, setup, clock = build(tmp_path)
    tool = setup.tool.tool_id
    commission(site, setup)
    run(site, clock, tool, 12, 0)
    plant = setup.plant
    # a wide chart with specification limits on y0: the release rule uses them
    site.set_control_limits("eng-1", approved(site, CHART_KIND, "Y0-SPEC"), parameter="y0",
                            tool_id=tool, center=float(plant.nominal[0]), sigma=5.0,
                            lsl=float(plant.nominal[0]) - 50, usl=float(plant.nominal[0]) + 50,
                            rules=())
    clock.now = EPOCH
    site.receive_material("quality-1", MaterialLot(
        material_lot_id="ML7", material_id="HF-49", supplier_id="SUP2", received_at=EPOCH,
        quantity=10))
    runs = site.collection.runs(tool_id=tool)
    site.collection.ingest([MaterialUse(run_id=r.run_id, material_lot_id="ML7")
                            for r in runs[2:5]])
    lot = runs[3].lot_id

    with pytest.raises(AccessError, match="release_lot"):
        site.release_lot("eng-1", lot)
    d = site.release_lot("quality-1", lot)
    assert d.decision is Decision.ACCEPT and d.disposition_id == f"OQC-{lot}"
    tight = site.release_lot("quality-1", lot,
                             {"y0": ParameterSpec(usl=float(plant.nominal[0]) - 50)})
    assert tight.decision is Decision.REJECT
    assert [x.decision for x in site.dispositions(lot)] == [Decision.ACCEPT, Decision.REJECT]

    t = site.lot_trace(lot)
    assert [r.run_id for r in t.runs] == [runs[3].run_id]
    assert t.material_lots == {"ML7"} and t.suppliers == {"SUP2"}
    assert t.adjustments == [] and t.changes == []        # no controller in this test

    c = Complaint(complaint_id="CP1", customer_id="CU", product_id="PRODUCT-A",
                  lot_ids=(runs[2].lot_id, lot), description="field failures",
                  received_at=EPOCH)
    site.record_complaint("quality-1", c)
    report = site.investigate_complaint("CP1")
    assert report.shared["material_lots"] == [("ML7", 2)]
    assert report.containment["ML7"] == tuple(sorted(r.lot_id for r in runs[2:5]))
    assert site.complaints()[0].complaint_id == "CP1"


def test_a_drifting_tool_is_warned_about_and_refitted_from_recent_runs(tmp_path):
    site, setup, clock = build(tmp_path)
    tool = setup.tool.tool_id
    commission(site, setup)
    site.attach_controller("eng-1", tool, RECIPE, config(setup.plant))
    i = run(site, clock, tool, 41, 0)
    n = site.fdc.baseline_size(tool, RECIPE)
    site.fit_fdc("eng-1", tool, RECIPE, approved(site, FDC_MODEL_KIND, f"{tool}|{RECIPE}|{n}"))
    i = run(site, clock, tool, 200, i)
    before = site.fdc.unjudged_share(tool, RECIPE)
    warnings = [a for a in site.alarms() if a.alarm_id.startswith("FDC-BASELINE-")]
    assert before >= 0.25 and len(warnings) == 1          # warned once, not every run

    with pytest.raises(SiteError, match="needed"):
        site.refit_target(tool, RECIPE, 10_000)
    target = site.refit_target(tool, RECIPE, 100)
    assert target.startswith(f"{tool}|{RECIPE}|last:100:")
    with pytest.raises(SiteError, match="must be fdc_model"):
        site.refit_fdc("eng-1", tool, RECIPE, 100,
                       approved(site, FDC_MODEL_KIND, f"{tool}|{RECIPE}|last:99:x"))
    model = site.refit_fdc("eng-1", tool, RECIPE, 100, approved(site, FDC_MODEL_KIND, target))
    assert model.n_train == 100
    run(site, clock, tool, 60, i)
    after = site.fdc.unjudged_share(tool, RECIPE)
    assert after < before, (before, after)
    site.close()

    with Site(tmp_path, [setup.tool], clock=clock) as again:
        rebuilt = again.fdc._entries[(tool, RECIPE)].model
        assert rebuilt.n_train == 100 and rebuilt.features == model.features
        assert rebuilt.t2_limit == pytest.approx(model.t2_limit)


def station_cycles(tool, hour, units, failing, start, torque=2.0):
    """One hour of station cycles as a line system sends them."""
    from mfg_contracts import Lot, Run, TestResult, Unit
    t0 = EPOCH + timedelta(hours=hour)
    out = [Lot(lot_id=f"WO-{hour}", product_id="PHONE-A", created_at=t0)]
    for k in range(units):
        i, at = start + k, t0 + timedelta(seconds=50 * k)
        out += [Unit(unit_id=f"SN{i}", product_id="PHONE-A", lot_id=f"WO-{hour}", created_at=at),
                Run(run_id=f"CY{i}", lot_id=f"WO-{hour}", tool_id=tool, recipe_id=RECIPE,
                    recipe_version=1, setpoints_recommended={}, setpoints_used={},
                    started_at=at, ended_at=at, unit_ids=(f"SN{i}",)),
                TestResult(result_id=f"CY{i}-T0", unit_id=f"SN{i}", tool_id=tool,
                           test_name="cycle_ok", passed=k >= failing, tested_at=at,
                           run_id=f"CY{i}"),
                TestResult(result_id=f"CY{i}-T1", unit_id=f"SN{i}", tool_id=tool,
                           test_name="torque", passed=True, value=torque, tested_at=at,
                           run_id=f"CY{i}")]
    return out


def test_station_results_are_charted_and_hold_the_station(tmp_path):
    site, setup, clock = build(tmp_path)
    tool = setup.tool.tool_id
    commission(site, setup)
    add_account(site, "line-1", ("line_feed",), display_name="line-1")
    site.set_control_limits("eng-1", approved(site, CHART_KIND, "FAIL"), parameter="cycle_ok",
                            center=0.02, tool_id=tool, source="test_fail_share",
                            window_minutes=60)
    site.set_control_limits("eng-1", approved(site, CHART_KIND, "TQ"), parameter="torque",
                            center=2.0, sigma=0.05, tool_id=tool, source="test_value",
                            recipe_id=RECIPE, rules=("beyond_3s",))
    site.ingest_line("line-1", station_cycles(tool, 0, 60, 1, 0))
    site.ingest_line("line-1", station_cycles(tool, 1, 60, 10, 100))
    assert not site.holds.active(tool)
    site.ingest_line("line-1", station_cycles(tool, 2, 1, 0, 200))      # hour 1 is charted
    (hold,) = site.holds.active(tool)
    assert hold.placed_by == "spc" and "cycle_ok failed on 10 of 60 units" in hold.reason
    with pytest.raises(ToolOnHold):
        site.process_next(tool, RECIPE)
    assert site.spc.points("TQ") == pytest.approx([2.0] * 121)
    points = site.spc.chart_points("FAIL")
    alarms = site.alarms()
    site.close()

    reopened = Site(tmp_path, [setup.tool], equipment=[SimEquipment(setup.line)], clock=clock)
    assert reopened.spc.chart_points("FAIL") == points, "rebuilt, with hour 2 still open"
    assert len(reopened.spc.points("TQ")) == 121 and reopened.alarms() == alarms
    clock.now = EPOCH + timedelta(hours=4)
    reopened.tick(clock.now)                                    # hour 2 has ended: charted
    assert [p.size for p in reopened.spc.chart_points("FAIL")] == [60, 60, 1]
    assert reopened.alarms() == alarms
    reopened.close()


def test_lot_release_ignores_station_charts(tmp_path):
    site, setup, clock = build(tmp_path)
    tool = setup.tool.tool_id
    commission(site, setup)
    site.set_control_limits("eng-1", approved(site, CHART_KIND, "TQ"), parameter="torque",
                            center=2.0, sigma=0.05, lsl=1.8, usl=2.2, tool_id=tool,
                            source="test_value")
    add_account(site, "line-1", ("line_feed",), display_name="line-1")
    site.ingest_line("line-1", station_cycles(tool, 0, 2, 0, 0))
    with pytest.raises(SiteError, match="no final specifications"):
        site.release_lot("quality-1", "WO-0")


class ScrewStation:
    """A screwdriver cell that runs by itself; its delivered torque drifts down as
    the bit wears. Each cycle reports the unit, the run and a torque test."""

    autonomous = True
    tool = ToolDef(tool_id="SCREW-1", tool_type="screwdriver", parameters=(
        ParameterDef(name="torque_set", kind="setpoint", unit="N m", lower=1.0, upper=4.0),))

    def __init__(self, seed=3):
        self.tool_id = self.tool.tool_id
        self.rng = np.random.default_rng(seed)
        self.bias, self.dispatch, self.queue, self.cycles = 0.0, None, [], 0

    def next_lot(self):
        return None

    def process(self, dispatch):
        self.dispatch = dispatch

    def set_hold(self, held):
        pass

    def samples(self, ref):
        raise LookupError("no traces")

    def poll(self, now):
        out, self.queue = self.queue, []
        return out

    def cycle(self, at):
        from mfg_contracts import Lot, Run, TestResult, Unit
        i, d = self.cycles, self.dispatch
        self.cycles += 1
        self.bias -= 0.002 + self.rng.normal(0, 0.003)
        used = d.setpoints["torque_set"]
        value = used + self.bias + self.rng.normal(0, 0.03)
        self.queue += ([Lot(lot_id="WO-S", product_id="PHONE-A", created_at=at)] if i == 0
                       else []) + [
            Unit(unit_id=f"SN{i}", product_id="PHONE-A", lot_id="WO-S", created_at=at),
            Run(run_id=f"CY{i}", lot_id="WO-S", tool_id=self.tool_id, recipe_id="SCREW-A",
                recipe_version=d.recipe.version,
                adjustment_id=d.adjustment.adjustment_id if d.adjustment else None,
                setpoints_recommended={"torque_set": used}, setpoints_used={"torque_set": used},
                started_at=at, ended_at=at, unit_ids=(f"SN{i}",)),
            TestResult(result_id=f"CY{i}-T1", unit_id=f"SN{i}", tool_id=self.tool_id,
                       test_name="torque", passed=True, value=value, tested_at=at,
                       run_id=f"CY{i}")]
        return value


SCREW_CONFIG = ControllerConfig(targets={"torque": 2.0}, gain={"torque": {"torque_set": 1.0}},
                                output_sources={"torque": "test_value"}, process_noise=0.02,
                                meas_noise=0.03)


def screw_site(folder, clock, station):
    site = Site(folder, [ScrewStation.tool], equipment=[station], clock=clock)
    return site


def test_a_station_is_controlled_from_its_own_test_values(tmp_path):
    clock, station = Clock(), ScrewStation()
    site = screw_site(tmp_path, clock, station)
    staff(site)
    site.draft_recipe("eng-1", recipe_id="SCREW-A", tool_type="screwdriver",
                      setpoints={"torque_set": 2.0})
    site.release_recipe("eng-1", "SCREW-A", 1, approved(site, RECIPE_KIND, "SCREW-A@1"))
    site.set_adjustment_limits("eng-1", "SCREW-A", {"torque_set": 0.5},
                               approved(site, LIMITS_KIND, "SCREW-A"))
    site.apply_change("eng-1", approved(site, STANDING_KIND,
                                        standing_target(ADJUSTMENT_KIND, "control")))
    ctrl = site.attach_controller("eng-1", "SCREW-1", "SCREW-A", SCREW_CONFIG)

    values = []
    for i in range(300):
        clock.now = EPOCH + timedelta(seconds=40 * i)
        site.process_next("SCREW-1", "SCREW-A")
        values.append(station.cycle(clock.now))
        site.tick(clock.now)
    assert ctrl.observed == 300 and ctrl.skipped == []
    # The bit wears by about 0.6 N m over the run; the station stays on target.
    assert station.bias < -0.4
    assert abs(np.mean(values[-50:]) - 2.0) < 0.1
    assert station.dispatch.setpoints["torque_set"] > 2.3

    # One adjustment per run learned from, not one per dispatch.
    site.process_next("SCREW-1", "SCREW-A")              # learns from the last cycle
    adjustments = site.changes.count()
    site.process_next("SCREW-1", "SCREW-A")
    site.process_next("SCREW-1", "SCREW-A")
    assert site.changes.count() == adjustments
    site.close()

    again = screw_site(tmp_path, clock, ScrewStation())
    rebuilt = again.controllers[("SCREW-1", "SCREW-A")]
    assert rebuilt.observed == 300
    assert rebuilt.recommend().offsets["torque_set"] == pytest.approx(
        ctrl.last.offsets["torque_set"], abs=0.05)
    again.close()


def test_a_station_controller_waits_for_every_unit_of_a_run(tmp_path):
    from mfg_contracts import Lot, Run, TestResult, Unit
    clock = Clock()
    site = screw_site(tmp_path, clock, ScrewStation())
    staff(site)
    add_account(site, "line-1", ("line_feed",), display_name="line-1")
    site.draft_recipe("eng-1", recipe_id="SCREW-A", tool_type="screwdriver",
                      setpoints={"torque_set": 2.0})
    site.release_recipe("eng-1", "SCREW-A", 1, approved(site, RECIPE_KIND, "SCREW-A@1"))
    site.set_adjustment_limits("eng-1", "SCREW-A", {"torque_set": 0.5},
                               approved(site, LIMITS_KIND, "SCREW-A"))
    ctrl = site.attach_controller("eng-1", "SCREW-1", "SCREW-A", SCREW_CONFIG)
    at = EPOCH

    def result(unit, value, attempt=1):
        return TestResult(result_id=f"P1-{unit}-{attempt}", unit_id=unit, tool_id="SCREW-1",
                          test_name="torque", passed=True, value=value, tested_at=at,
                          attempt=attempt, run_id="P1")

    site.ingest_line("line-1", [
        Lot(lot_id="WO-P", product_id="PHONE-A", created_at=at),
        *[Unit(unit_id=u, product_id="PHONE-A", lot_id="WO-P", created_at=at)
          for u in ("A", "B")],
        Run(run_id="P1", lot_id="WO-P", tool_id="SCREW-1", recipe_id="SCREW-A",
            recipe_version=1, setpoints_recommended={"torque_set": 2.0},
            setpoints_used={"torque_set": 2.0}, started_at=at, ended_at=at,
            unit_ids=("A", "B")),
        result("A", 1.8)])
    assert ctrl.observed == 0                                  # B not tested yet
    site.ingest_line("line-1", [result("A", 2.5, attempt=2)])  # a retest does not count
    assert ctrl.observed == 0
    site.ingest_line("line-1", [result("B", 1.9)])
    assert ctrl.observed == 1
    assert ctrl.estimator.d_hat[0] == pytest.approx(1.85, abs=0.01)   # mean of A and B
    site.close()
