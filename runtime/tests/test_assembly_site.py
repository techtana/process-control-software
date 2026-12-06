"""A whole site running the simulated consumer-device assembly line.

One simulated shift (eight hours) of the "demo" scenario runs once, through
the real runtime: accounts, approvals, the supplier feed, the torque
controller, a fail-share chart that holds the tester, rework, incoming
inspection, work-order release and a field return. Each test then checks one
part of what happened against the line's hidden truth.
"""

from collections import Counter
from dataclasses import dataclass, field
from datetime import timedelta

import numpy as np
import pytest

from mfg_change import STANDING_KIND, standing_target
from mfg_contracts import Complaint, Decision, Run, TestResult
from mfg_quality import MaterialSpec, ParameterSpec
from mfg_recipe import ADJUSTMENT_KIND, LIMITS_KIND, RECIPE_KIND
from mfg_runtime import Site, ToolOnHold, resume_assembly_line
from mfg_sim import EPOCH
from mfg_sim.assembly import (ASSY, FCT, RWK, SCR, FixtureWear, TorqueShift,
                              build_assembly_line)
from mfg_spc import LIMITS_KIND as CHART_KIND
from r2r_control.online import ControllerConfig
from test_site import Clock, add_account, approved, staff

SEED = 2
TORQUE = ControllerConfig(targets={"torque": 2.0}, gain={"torque": {"torque_set": 1.0}},
                          output_sources={"torque": "test_value"}, process_noise=0.02,
                          meas_noise=0.03)
BOARD_SPEC = MaterialSpec(material_id="BOARD-A", parameters={
    "board_current_ma": ParameterSpec(lsl=80.0, usl=120.0, coa_tolerance=4.0)})
IDLE_SPEC = {"idle_current_ma": ParameterSpec(lsl=80.0, usl=120.0)}


@dataclass
class Shift:
    site: Site
    setup: object
    clock: Clock
    reports: list = field(default_factory=list)
    held_steps: int = 0
    holds_seen: dict = field(default_factory=dict)       # hold id -> line held right away
    released: dict = field(default_factory=dict)         # hold id -> released at
    held_after_release: dict = field(default_factory=dict)   # hold id -> line still held


def open_site(folder, clock, setup):
    return Site(folder, setup.tools, equipment=setup.stations, clock=clock,
                ticket_sources=("fdc", "facility", "spc"))


def commission(site, setup):
    """Accounts, recipes, limits, control and the tester's fail-share chart."""
    staff(site)
    add_account(site, "ems-feed", ("line_feed",), display_name="supplier feed")
    for r in setup.recipes:
        site.draft_recipe("eng-1", recipe_id=r.recipe_id, tool_type=r.tool_type,
                          setpoints=dict(r.setpoints))
        site.release_recipe("eng-1", r.recipe_id, 1,
                            approved(site, RECIPE_KIND, f"{r.recipe_id}@1"))
    site.set_adjustment_limits("eng-1", "SCR-A", {"torque_set": 1.0},
                               approved(site, LIMITS_KIND, "SCR-A"))
    site.apply_change("eng-1", approved(site, STANDING_KIND,
                                        standing_target(ADJUSTMENT_KIND, "control")))
    site.attach_controller("eng-1", SCR, "SCR-A", TORQUE)
    site.set_control_limits("eng-1", approved(site, CHART_KIND, "FCT-BOOT"), parameter="boot",
                            center=0.02, tool_id=FCT, source="test_fail_share",
                            window_minutes=60)


def drive(shift: Shift, minutes: int, start: int = 0) -> None:
    """Run the line a minute at a time, as the service loop would."""
    site, setup, clock = shift.site, shift.setup, shift.clock
    for m in range(start + 1, start + minutes + 1):
        clock.now = EPOCH + timedelta(minutes=m)
        pending = setup.feed.pending(clock.now)
        if pending:
            shift.reports.append(site.ingest_line("ems-feed", pending))
            setup.feed.commit(pending)
        for r in setup.recipes:
            try:
                site.process_next(r.tool_id, r.recipe_id)
            except ToolOnHold:
                shift.held_steps += 1
        site.tick(clock.now)
        for hold in site.holds.active():
            shift.holds_seen.setdefault(hold.hold_id, setup.line.held(hold.tool_id))
            if clock.now - hold.placed_at >= timedelta(minutes=30):    # the technician's fix
                site.release_hold("technician-1", hold.hold_id, note="pins changed")
                shift.released[hold.hold_id] = clock.now
                shift.held_after_release[hold.hold_id] = setup.line.held(hold.tool_id)


@pytest.fixture(scope="module")
def day(tmp_path_factory):
    clock = Clock()
    clock.now = EPOCH
    setup = build_assembly_line(seed=SEED, scenario="demo", start=EPOCH)
    site = open_site(tmp_path_factory.mktemp("assembly"), clock, setup)
    commission(site, setup)
    shift = Shift(site, setup, clock)
    drive(shift, 8 * 60)
    for s in setup.feed.shipments:                       # incoming inspection
        site.receive_material("quality-1", s.material_lot, s.certificate)
        site.inspect_material("quality-1", s.material_lot.material_lot_id, BOARD_SPEC, s.sample)
    yield shift
    site.close()


def first_results(site, tool_id, test_name):
    return [r for r in site.collection.test_results(tool_id=tool_id, test_name=test_name)
            if r.attempt == 1]


def test_a_shift_runs_without_refused_or_stranded_records(day):
    site, line = day.site, day.setup.line
    assert all(not r.refused for r in day.reports) and day.reports
    assert not [a for a in site.alarms() if a.alarm_id.startswith("RT-")]
    assert site.collection.held() == ()
    assert site.collection.subscriber_errors == []
    devices = site.collection.run_count(tool_id=ASSY)
    assert devices > 450 and line.devices >= devices
    assert len(line.truth.shipped) > 400


def test_boards_from_the_supplier_feed_are_traced_into_devices(day):
    site, truth = day.site, day.setup.line.truth
    device = "DV0000001"
    kinds = {c.position: c.child_id for c in site.collection.components(device)}
    assert kinds["MLB"] == truth.board_of[device] and kinds["BAT"] == "BAT-L0001"
    board = {c.position: c.child_id for c in site.collection.components(kinds["MLB"])}
    assert set(board) == {"U1", "U2", "U7"}
    assert site.collection.where_used(kinds["MLB"]) == (device,)
    # Every device built on a board from the bad reel is found from the lot,
    # whether or not its board was one of the weak ones.
    on_reel = {d for d, b in truth.board_of.items() if 61 <= int(b[3:]) <= 120}
    stored = set(site.collection.where_used(truth.bad_lot))
    assert stored and stored <= on_reel and set(truth.escapes) <= stored
    stations = site.line_yield(limit=100_000)["stations"]
    ict = stations["EMS-1-ICT"]
    assert ict.fpy < 1.0 and ict.final_yield == 1.0


def test_the_controller_keeps_torque_on_target_as_the_bit_wears(day):
    site, truth = day.site, day.setup.line.truth
    torques = [r.value for r in first_results(site, SCR, "torque")]
    assert min(truth.torque_bias.values()) < -0.4          # the bit really wore
    assert abs(np.mean(torques[-50:]) - 2.0) < 0.1
    ctrl = site.controllers[(SCR, "SCR-A")]
    assert ctrl.observed >= len(torques) - 2
    assert ctrl.last.offsets["torque_set"] > 0.3
    fails = [r for r in site.collection.test_results(tool_id=SCR, test_name="torque")
             if not r.passed]
    assert len(fails) < 0.02 * len(torques)


def test_worn_test_pins_hold_the_tester_and_the_hold_reaches_it_at_once(day):
    site, line = day.site, day.setup.line
    holds = [h for h in site.holds.all() if h.tool_id == FCT]
    assert holds and holds[0].placed_by == "spc" and "boot failed on" in holds[0].reason
    hold = holds[0]
    assert day.holds_seen[hold.hold_id] is True             # held before the next dispatch
    assert day.held_after_release[hold.hold_id] is False    # and let go at the release
    released = day.released[hold.hold_id]
    starts = [r.started_at for r in site.collection.runs(tool_id=FCT)]
    assert not [s for s in starts if hold.placed_at < s < released]
    assert line.truth.fixture_cleared_at is not None
    assert day.held_steps >= 25
    assert site.tickets.open_tickets(FCT)                    # for maintenance to close
    # After the pins were changed, the tester's fail share is back to normal.
    late = [r for r in first_results(site, FCT, "boot") if r.tested_at > released]
    assert late and sum(not r.passed for r in late) / len(late) < 0.05


def test_rework_turns_failures_into_retests_and_yield_shows_both(day):
    site, truth = day.site, day.setup.line.truth
    fct = site.line_yield(limit=100_000)["stations"][FCT]
    assert fct.fpy < fct.final_yield <= 1.0 and fct.retest_rate > 0
    defects = site.collection.defects(tool_id=FCT)
    status = {d.defect_id: d.status.value for d in defects}
    for defect_id, outcome in truth.outcomes.items():
        if defect_id in status and status[defect_id] != "open":
            assert status[defect_id] == outcome
    false_calls = [d for d, c in truth.causes.items() if c == "false_call" and d in status]
    assert false_calls and all(status[d] in ("false_call", "scrapped", "open")
                               for d in false_calls)
    codes = {d.code for d in defects}
    assert {"NO_BOOT", "RF_LOW", "IDLE_HIGH"} <= codes
    rework = site.collection.runs(tool_id=RWK)
    assert rework and all(r.unit_ids for r in rework)
    scrapped = {d.unit_id for d in defects if d.status.value == "scrapped"}
    assert scrapped <= set(truth.scrapped)


def test_work_orders_are_released_rejected_or_held(day):
    site = day.site
    ok = site.release_lot("quality-1", "WO-00001", final_specs=IDLE_SPEC)
    assert ok.decision is Decision.ACCEPT
    bad = site.release_lot("quality-1", "WO-00003", final_specs=IDLE_SPEC)  # bad firmware
    assert bad.decision is Decision.REJECT and any("idle_current_ma" in r for r in bad.reasons)
    alarm = next(a for a in site.alarms() if a.tool_id == FCT and a.run_id)
    wo = site.collection.run(alarm.run_id).lot_id
    held = site.release_lot("quality-1", wo, final_specs=IDLE_SPEC)
    assert held.decision is not Decision.ACCEPT


def test_board_shipments_are_inspected_and_the_supplier_scored(day):
    site, truth = day.site, day.setup.line.truth
    shipments = day.setup.feed.shipments
    assert len(shipments) >= 5
    for s in shipments:
        lot_id = s.material_lot.material_lot_id
        decision = site.dispositions(lot_id)[-1].decision
        assert decision is (Decision.HOLD if lot_id in truth.coa_bias else Decision.ACCEPT), lot_id
    score = site.supplier_scores()["EMS-1"]
    assert score.held == 1 and score.accepted == len(shipments) - 1


def test_a_field_return_traces_back_to_the_bad_component_lot(day):
    site, truth, clock = day.site, day.setup.line.truth, day.clock
    serial = truth.escapes[0]
    wo = site.collection.unit(serial).lot_id
    site.record_complaint("quality-1", Complaint(
        complaint_id="CMP-1", customer_id="CUST-1", product_id="PHONE-A", lot_ids=(wo,),
        description=f"{serial}: weak signal", received_at=clock.now))
    report = site.investigate_complaint("CMP-1")
    assert "EMS-1" in {v for v, _ in report.shared["suppliers"]}
    shipment = site.collection.unit(truth.board_of[serial]).lot_id
    assert shipment in report.containment
    # By serial: device -> board -> component lots; the bad lot is among them
    # and names every device built with it.
    board = truth.board_of[serial]
    lots = {c.child_id for c in site.collection.components(board)}
    assert truth.bad_lot in lots
    assert serial in site.collection.where_used(truth.bad_lot)


def test_the_line_carries_on_after_a_restart(tmp_path):
    clock = Clock()
    clock.now = EPOCH
    setup = build_assembly_line(seed=SEED + 1, scenario="demo", start=EPOCH)
    site = open_site(tmp_path, clock, setup)
    commission(site, setup)
    first = Shift(site, setup, clock)
    drive(first, 120)
    built = site.collection.run_count(tool_id=ASSY)
    site.close()

    again = build_assembly_line(seed=SEED + 1, scenario="demo")
    site = open_site(tmp_path, clock, again)
    found = resume_assembly_line(site, again.line)
    assert found["devices"] == built and found["shipments"] >= 1
    assert found["shipment_boards"] == [100] * found["shipments"]
    observed = site.controllers[(SCR, "SCR-A")].observed
    second = Shift(site, again, clock)
    drive(second, 60, start=120)
    assert all(not r.refused for r in second.reports)
    assert not [a for a in site.alarms() if a.alarm_id.startswith("RT-")]
    assert site.collection.held() == ()
    runs = site.collection.runs(tool_id=ASSY)
    assert len({r.run_id for r in runs}) == len(runs) > built
    assert f"DV{built + 1:07d}" in runs[-1].run_id or any(
        r.run_id == f"{ASSY}-DV{built + 1:07d}" for r in runs)
    assert site.controllers[(SCR, "SCR-A")].observed > observed      # learns from new runs
    site.close()


def test_the_controller_skips_each_retest_run_once(tmp_path):
    clock = Clock()
    clock.now = EPOCH
    # A loose clutch for 20 cycles: units fail torque and come back as retests.
    setup = build_assembly_line(seed=SEED, scenario="demo", start=EPOCH,
                                faults=(TorqueShift(start_cycle=50, end_cycle=70, shift=-0.5),))
    site = open_site(tmp_path, clock, setup)
    commission(site, setup)
    drive(Shift(site, setup, clock), 150)
    ctrl = site.controllers[(SCR, "SCR-A")]
    retests = {r.run_id for r in site.collection.runs(tool_id=SCR)
               if not r.run_id.endswith("-A1")}
    assert retests                                           # the shift made some
    skipped = Counter(run_id for run_id, _ in ctrl.skipped)
    assert max(skipped.values()) == 1                        # each skipped once only
    assert retests <= {run_id for run_id, why in ctrl.skipped if why == "retest run"}
    site.close()


def test_pins_changed_during_a_hold_stay_changed_after_a_restart(tmp_path):
    clock = Clock()
    clock.now = EPOCH
    faults = (FixtureWear(start_cycle=40),)
    setup = build_assembly_line(seed=SEED + 1, start=EPOCH, faults=faults)
    site = open_site(tmp_path, clock, setup)
    commission(site, setup)
    first = Shift(site, setup, clock)
    drive(first, 120)
    hold = next(h for h in site.holds.all() if h.tool_id == FCT)
    assert hold.hold_id in first.released                    # released before the restart
    site.close()

    again = build_assembly_line(seed=SEED + 1, faults=faults)
    site = open_site(tmp_path, clock, again)
    found = resume_assembly_line(site, again.line)
    assert len(found["held_at"][FCT]) == 1 and found["held_at"][FCT][0] >= 40
    drive(Shift(site, again, clock), 60, start=120)
    assert len(again.line.truth.shipped) > 20                # units were tested ...
    assert "false_call" not in again.line.truth.causes.values()   # ... on the new pins
    site.close()
