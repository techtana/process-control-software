"""The simulated assembly line on its own, without a site."""

from collections import Counter
from datetime import timedelta
from types import SimpleNamespace

import pytest

from mfg_contracts import Defect, DefectStatus, Record, Run, TestResult, Unit
from mfg_sim import EPOCH
from mfg_sim.assembly import (ASSY, FCT, RECIPES, RWK, SCR, BadComponentLot, FixtureWear,
                              TorqueShift, build_assembly_line)


def dispatch(recipe, setpoints=None):
    return SimpleNamespace(tool_id=recipe.tool_id, setpoints=setpoints or recipe.setpoints,
                           recipe=SimpleNamespace(recipe_id=recipe.recipe_id, version=1),
                           adjustment=None)


def started(setup):
    for r in setup.recipes:
        setup.station(r.tool_id).process(dispatch(r))
    return setup


def run(setup, minutes, *, every=1, offset=0):
    """Poll every station each ``every`` minutes; return the records in order."""
    out = []
    for m in range(offset + every, offset + minutes + 1, every):
        now = EPOCH + timedelta(minutes=m)
        for view in setup.stations:
            got = view.poll(now)
            assert all(_time(r) <= now for r in got), "released before it existed"
            out += got
    return out


def _time(r: Record):
    for name in ("closed_at", "ended_at", "tested_at", "found_at", "measured_at",
                 "assembled_at", "created_at"):
        v = getattr(r, name, None)
        if v is not None:
            return v
    return EPOCH


def keyed(records):
    return [r.to_dict() for r in records]


def test_the_same_seed_gives_the_same_line_however_often_it_is_polled():
    a = run(started(build_assembly_line(seed=4, scenario="demo", start=EPOCH)), 240)
    b = run(started(build_assembly_line(seed=4, scenario="demo", start=EPOCH)), 240, every=10)
    assert len(a) > 1000
    by_tool = lambda rs: sorted(keyed(rs), key=lambda d: sorted(d.items()).__repr__())
    assert by_tool(a) == by_tool(b)
    c = run(started(build_assembly_line(seed=5, scenario="demo", start=EPOCH)), 240)
    assert keyed(c) != keyed(a)


def test_records_are_valid_and_ids_are_not_reused():
    records = run(started(build_assembly_line(seed=2, scenario="demo", start=EPOCH)), 480)
    for r in records:
        assert type(r).from_dict(r.to_dict()) == r
    for kind, key in ((Run, "run_id"), (TestResult, "result_id")):
        ids = Counter(getattr(r, key) for r in records if isinstance(r, kind))
        assert ids and max(ids.values()) == 1, kind
    units = Counter(r.unit_id for r in records if isinstance(r, Unit))
    assert max(units.values()) == 1
    defects = {}
    for d in (r for r in records if isinstance(r, Defect)):
        if d.status is DefectStatus.OPEN:
            assert d.defect_id not in defects, "opened twice"
            defects[d.defect_id] = d
        else:
            opened = defects.pop(d.defect_id)            # closed after it was opened
            assert d.closed_at >= opened.found_at and d.tool_id == opened.tool_id


def test_retests_follow_rework_and_count_attempts():
    setup = started(build_assembly_line(seed=3, scenario="demo", start=EPOCH))
    records = run(setup, 480)
    results = [r for r in records if isinstance(r, TestResult) and r.tool_id == FCT
               and r.test_name == "boot"]
    by_unit = {}
    for r in results:
        by_unit.setdefault(r.unit_id, []).append(r.attempt)
    assert all(a == list(range(1, len(a) + 1)) for a in by_unit.values())
    retested = {u for u, a in by_unit.items() if len(a) > 1}
    closed = {d.unit_id for d in records if isinstance(d, Defect) and d.status is not
              DefectStatus.OPEN and d.status is not DefectStatus.SCRAPPED}
    assert retested and retested <= closed
    assert set(setup.line.truth.scrapped).isdisjoint(setup.line.truth.shipped)
    rework_runs = [r for r in records if isinstance(r, Run) and r.tool_id == RWK]
    assert rework_runs and all(len(r.unit_ids) == 1 for r in rework_runs)


def test_a_station_waits_for_its_recipe_and_obeys_a_hold():
    setup = build_assembly_line(seed=1, start=EPOCH)
    assert run(setup, 30) == []                          # nothing dispatched: nothing runs
    with pytest.raises(ValueError, match="dispatch is for"):
        setup.station(FCT).process(dispatch(RECIPES[0]))
    with pytest.raises(ValueError, match="takes setpoints"):
        setup.station(SCR).process(dispatch(RECIPES[1], {"speed": 1.0}))
    started(setup)
    run(setup, 60, offset=30)
    setup.station(FCT).set_hold(True)
    held_at = setup.line.t
    later = run(setup, 60, offset=90)
    fct_starts = [r.started_at for r in later if isinstance(r, Run) and r.tool_id == FCT]
    assert all(s < held_at for s in fct_starts), "a held tester started a cycle"
    status = setup.line.status()
    assert status[FCT]["held"] and status[FCT]["queue"] == setup.line.buffer
    assert not status[ASSY]["busy"]                      # blocked: nowhere to put its unit
    setup.station(FCT).set_hold(False)
    again = run(setup, 30, offset=150)
    assert any(isinstance(r, Run) and r.tool_id == FCT for r in again)


def test_faults_leave_their_marks_and_the_truth_says_where():
    setup = started(build_assembly_line(
        seed=6, start=EPOCH, faults=(BadComponentLot(position="U7", reel=1, share=1.0),
                                     TorqueShift(start_cycle=50, end_cycle=80, shift=-0.5),
                                     FixtureWear(start_cycle=100, rate=0.5)),
        reel_size=30))
    records = run(setup, 300)
    truth = setup.line.truth
    assert truth.bad_lot == "EMS-1-U7-L0001"
    assert truth.weak_boards == {f"BRD{b:07d}" for b in range(1, 31)}
    torque_fails = [r for r in records if isinstance(r, TestResult) and r.test_name == "torque"
                    and not r.passed]
    assert len(torque_fails) >= 25
    causes = Counter(truth.causes.values())
    assert causes["bad_lot"] >= 10 and causes["torque"] >= 25 and causes["false_call"] >= 10
    assert all(truth.outcomes[d] == "false_call" for d, c in truth.causes.items()
               if c == "false_call" and truth.outcomes.get(d) != "scrapped"
               and d in truth.outcomes)
    assert set(truth.escapes) <= set(truth.shipped)
    assert all(truth.board_of[s] in truth.weak_boards for s in truth.escapes)


def test_supplier_shipments_come_through_the_feed():
    setup = started(build_assembly_line(seed=1, start=EPOCH, shipment_size=40))
    run(setup, 60)
    now = EPOCH + timedelta(minutes=60)
    pending = setup.feed.pending(now)
    assert pending == setup.feed.pending(now)             # offered again until committed
    lots = [r for r in pending if type(r).__name__ == "Lot"]
    assert [l.lot_id for l in lots] == [f"SHP-{k:05d}" for k in range(1, len(lots) + 1)]
    assert len(setup.feed.shipments) == len(lots)
    boards = [r for r in pending if isinstance(r, Unit)]
    assert len(boards) == 40 * len(lots) and all(b.panel_id for b in boards)
    setup.feed.commit(pending)
    assert setup.feed.pending(now) == []
    with pytest.raises(ValueError, match="commit"):
        setup.feed.commit(pending[:1])


def test_a_resumed_line_continues_instead_of_starting_over():
    first = started(build_assembly_line(seed=7, start=EPOCH))
    before = run(first, 120)
    runs = [r for r in before if isinstance(r, Run)]
    cycles = {t: sum(r.tool_id == t for r in runs) for t in (ASSY, SCR, FCT, RWK)}
    lots = {r.lot_id for r in first.feed.pending(EPOCH + timedelta(minutes=120))
            if type(r).__name__ == "Lot" and r.lot_id.startswith("SHP")}
    second = build_assembly_line(seed=7)
    second.line.resume(at=EPOCH + timedelta(minutes=121), devices=cycles[ASSY], cycles=cycles,
                       shipments=len(lots))
    started(second)
    after = run(second, 120, offset=121)
    ids = Counter(r.run_id for r in (*runs, *(r for r in after if isinstance(r, Run))))
    assert max(ids.values()) == 1
    first_new = min(r.unit_id for r in after if isinstance(r, Unit))
    assert first_new == f"DV{cycles[ASSY] + 1:07d}"
    c = cycles[SCR]
    assert min(second.line.truth.torque_bias) == c                # cycles carry on ...
    assert second.line.truth.torque_bias[c] == pytest.approx(-0.001 * c)   # ... and so does wear
    with pytest.raises(RuntimeError):
        second.line.resume(at=EPOCH, devices=0, cycles={}, shipments=0)


def test_a_long_gap_is_not_filled_with_cycles_when_capped():
    setup = started(build_assembly_line(seed=1, start=EPOCH, max_gap_s=600))
    run(setup, 10)
    before = setup.line.status()[ASSY]["cycles"]
    for view in setup.stations:
        view.poll(EPOCH + timedelta(days=3))
    assert setup.line.status()[ASSY]["cycles"] - before <= 2


def test_unknown_options_and_scenarios_are_refused():
    with pytest.raises(ValueError, match="unknown assembly line options"):
        build_assembly_line(speed=2)
    with pytest.raises(ValueError, match="unknown scenario"):
        build_assembly_line(scenario="chaos")
    with pytest.raises(ValueError, match="wo_size"):
        build_assembly_line(wo_size=0)
    for bad in ({"cycle_s": {"SCR-01": 0}}, {"cycle_s": {"SCR-01": -10.0}},
                {"transport_s": -1.0}, {"p_hard": 2.0}, {"bit_life": True},
                {"max_gap_s": 0}, {"cycle_s": 5}, {"seed": -1}, {"seed": 1.5},
                {"transport_s": 1e15}, {"max_gap_s": 1e15}, {"cycle_s": {"SCR-01": 1e13}}):
        with pytest.raises(ValueError):
            build_assembly_line(**bad)
    with pytest.raises(ValueError, match="unknown scenario"):
        build_assembly_line(scenario=["demo"])


def test_each_work_order_is_measured_once_every_device_is_done():
    setup = started(build_assembly_line(seed=1, start=EPOCH, wo_size=10, wear_per_cycle=0.0,
                                        torque_noise=0.12, max_attempts=1))
    records = run(setup, 600)
    truth = setup.line.truth
    measured = {m.lot_id: m for m in records if type(m).__name__ == "Measurement"}
    firsts: dict[str, list[float]] = {}
    tested = set()
    wo_of = {u.unit_id: u.lot_id for u in records if isinstance(u, Unit) and u.lot_id
             and u.lot_id.startswith("WO-")}
    for r in records:
        if isinstance(r, TestResult) and r.tool_id == FCT and r.attempt == 1:
            tested.add(r.unit_id)
            if r.test_name == "idle_current_ma":
                firsts.setdefault(wo_of[r.unit_id], []).append(r.value)
    done = Counter(wo_of[u] for u in tested | set(truth.scrapped))
    complete = {wo for wo, n in done.items() if n == 10}
    assert complete and set(measured) == complete           # every finished order, only those
    for wo, m in measured.items():
        assert sorted(m.values) == sorted(firsts[wo])       # every first idle current, no other


def test_rework_backs_up_into_assembly_instead_of_growing_without_end():
    setup = started(build_assembly_line(seed=1, start=EPOCH, p_hard=1.0, rework_buffer=3))
    run(setup, 240)
    status = setup.line.status()
    assert status[RWK]["queue"] <= 3 + 2 * (setup.line.buffer + 1) + 2


def test_a_resume_resends_missing_shipments_and_keeps_maintenance():
    setup = build_assembly_line(seed=1, scenario="demo")
    setup.line.resume(at=EPOCH, devices=30, cycles={ASSY: 30, SCR: 30, FCT: 250, RWK: 0},
                      shipments=0, held_at={FCT: [210]})
    started(setup)
    run(setup, 30)
    pending = setup.feed.pending(EPOCH + timedelta(minutes=30))
    boards = [r.unit_id for r in pending if isinstance(r, Unit)]
    assert boards[0] == "BRD0000001"                        # the boards the site never got
    assert "false_call" not in setup.line.truth.causes.values()   # the pins stay changed
    assert setup.line.truth.causes                                 # (and units were tested)


def test_the_order_in_progress_at_a_resume_is_measured_from_the_new_devices():
    setup = build_assembly_line(seed=1, wo_size=20, wear_per_cycle=0.0)
    setup.line.resume(at=EPOCH, devices=12, cycles={ASSY: 12, SCR: 12, FCT: 12, RWK: 0},
                      shipments=1)
    records = run(started(setup), 120)
    measured = [m for m in records if type(m).__name__ == "Measurement"
                and m.lot_id == "WO-00001"]
    firsts = [r.value for r in records if isinstance(r, TestResult) and r.tool_id == FCT
              and r.attempt == 1 and r.test_name == "idle_current_ma"
              and 13 <= int(r.unit_id[2:]) <= 20]
    assert len(measured) == 1 and firsts
    assert sorted(measured[0].values) == sorted(firsts)    # devices 13 to 20 only


def test_the_screwdriver_bit_is_changed_every_thousand_cycles_by_default():
    setup = build_assembly_line(seed=1)
    setup.line.resume(at=EPOCH, devices=0, cycles={SCR: 990}, shipments=0)
    run(started(setup), 30)
    bias = setup.line.truth.torque_bias
    assert bias[999] == pytest.approx(-0.999)                # worn ...
    assert bias[1000] == pytest.approx(0.0)                  # ... and a new bit


def test_a_resumed_line_finds_each_boards_shipment_when_shipments_differ_in_size():
    setup = build_assembly_line(seed=1)
    setup.line.resume(at=EPOCH, devices=10, cycles={ASSY: 10}, shipments=2,
                      shipment_boards=[30, 50])
    records = run(started(setup), 120)
    used = {r.run_id: r.material_lot_id for r in records if type(r).__name__ == "MaterialUse"
            and r.material_lot_id.startswith("SHP")}
    assert len(used) > 80
    for run_id, lot in used.items():
        n = int(run_id.rsplit("DV", 1)[1])
        assert lot == ("SHP-00001" if n <= 30 else "SHP-00002" if n <= 80 else "SHP-00003"), n
    boards = [r.unit_id for r in setup.feed.pending(EPOCH + timedelta(minutes=120))
              if isinstance(r, Unit)]
    assert boards[0] == "BRD0000081"                         # shipment 3 starts after 80
