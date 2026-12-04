"""Serialized units: boards into devices, tests with retries, defects, where-used."""

import dataclasses
from datetime import datetime, timedelta, timezone

import pytest

from mfg_collection import CollectionError, Collector
from mfg_contracts import (Assembly, Defect, DefectStatus, Lot, MemoryLog, Run, SqliteStore,
                           TestResult, Unit)

T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)


def t(minutes):
    return T0 + timedelta(minutes=minutes)


def run(run_id, tool, units, minute, lot="WO1"):
    return Run(run_id=run_id, lot_id=lot, tool_id=tool, recipe_id="RC", recipe_version=1,
               setpoints_recommended={}, setpoints_used={}, started_at=t(minute),
               ended_at=t(minute + 1), unit_ids=tuple(units))


def result(i, unit, tool, passed, attempt=1, run_id=None, value=None):
    return TestResult(result_id=f"TR{i}", unit_id=unit, tool_id=tool, test_name="vbat",
                      passed=passed, value=value, attempt=attempt, run_id=run_id,
                      tested_at=t(10 + i))


def build(store):
    """Two boards on one panel, each built into a phone; reel REEL7 placed at U12."""
    c = Collector(store)
    rep = c.ingest([
        Lot(lot_id="WO1", product_id="PHONE-A", created_at=T0),
        Unit(unit_id="BRD1", product_id="BOARD-A", lot_id="WO1", panel_id="PNL1", created_at=T0),
        Unit(unit_id="BRD2", product_id="BOARD-A", lot_id="WO1", panel_id="PNL1", created_at=T0),
        run("SMT-1", "PLACE-1", ["BRD1", "BRD2"], 1),
        Assembly(parent_unit_id="BRD1", child_kind="material_lot", child_id="REEL7",
                 position="U12", run_id="SMT-1", assembled_at=t(1)),
        Assembly(parent_unit_id="BRD2", child_kind="material_lot", child_id="REEL7",
                 position="U12", run_id="SMT-1", assembled_at=t(1)),
        Unit(unit_id="PH1", product_id="PHONE-A", lot_id="WO1", created_at=t(5)),
        Unit(unit_id="PH2", product_id="PHONE-A", lot_id="WO1", created_at=t(5)),
        Assembly(parent_unit_id="PH1", child_kind="unit", child_id="BRD1", assembled_at=t(5)),
        Assembly(parent_unit_id="PH2", child_kind="unit", child_id="BRD2", assembled_at=t(5)),
        run("FCT-1", "FCT", ["PH1"], 10),
        result(1, "PH1", "FCT", False, run_id="FCT-1"),
        Defect(defect_id="D1", unit_id="PH1", tool_id="FCT", code="NO_BOOT", run_id="FCT-1",
               found_at=t(11)),
        result(2, "PH1", "FCT", True, attempt=2),
    ])
    assert not rep.refused and not rep.held, (rep.refused, rep.held)
    return c


@pytest.fixture(params=["memory", "sqlite"])
def store(request, tmp_path):
    return MemoryLog() if request.param == "memory" else \
        SqliteStore(tmp_path / "site.db").log("collection")


def test_unit_history_components_and_where_used(store):
    c = build(store)
    h = c.unit_history("PH1")
    assert [r.run_id for r in h["runs"]] == ["FCT-1"]
    assert [(x.attempt, x.passed) for x in h["tests"]] == [(1, False), (2, True)]
    assert [d.code for d in h["defects"]] == ["NO_BOOT"]
    assert [a.child_id for a in h["components"]] == ["BRD1"]
    assert c.unit_history("BRD1")["used_in"] == ("PH1",)
    assert [r.run_id for r in c.unit_runs("BRD2")] == ["SMT-1"]
    # a bad reel: every finished phone that contains it, through the boards
    assert c.where_used("REEL7") == ("PH1", "PH2")
    assert c.where_used("BRD2") == ("PH2",)
    assert [u.unit_id for u in c.units(panel_id="PNL1")] == ["BRD1", "BRD2"]
    with pytest.raises(CollectionError, match="no unit"):
        c.unit("SN-404")


def test_defect_closure_is_an_update_other_changes_conflict(store):
    c = build(store)
    open_d = c.defects(unit_id="PH1", open_only=True)[0]
    repaired = dataclasses.replace(open_d, status=DefectStatus.REPAIRED, closed_by="tech-1",
                                   closed_at=t(20), note="reseated connector")
    assert c.ingest([repaired]).accepted == [repaired]
    assert c.defects(unit_id="PH1", open_only=True) == ()
    assert c.defects(code="NO_BOOT")[0].status is DefectStatus.REPAIRED
    assert c.ingest([repaired]).duplicates == [repaired]
    other = dataclasses.replace(open_d, code="SCRATCH")
    assert "different content" in c.ingest([other]).refused[0][1]


def test_references_are_checked_and_held(store):
    c = build(store)
    rep = c.ingest([result(9, "PH2", "FCT", True, run_id="FCT-1")])
    assert "did not process that unit" in rep.refused[0][1]
    rep = c.ingest([result(10, "PH1", "ICT", True, run_id="FCT-1")])
    assert "ran on 'FCT'" in rep.refused[0][1]
    rep = c.ingest([result(11, "PH9", "FCT", True)])          # unit not known yet: held
    assert rep.held and not rep.accepted
    rep = c.ingest([Unit(unit_id="PH9", product_id="PHONE-A", lot_id="WO1", created_at=t(30))])
    assert [type(r).__name__ for r in rep.accepted] == ["Unit", "TestResult"]
    rep = c.ingest([run("FCT-2", "FCT", ["PH7"], 40)])       # run before its unit: held
    assert rep.held


def test_lots_and_units_restated_by_another_station_are_duplicates(store):
    c = build(store)
    later = t(500)
    rep = c.ingest([Lot(lot_id="WO1", product_id="PHONE-A", created_at=later),
                    Unit(unit_id="PH1", product_id="PHONE-A", lot_id="WO1", created_at=later)])
    assert len(rep.duplicates) == 2 and not rep.refused
    assert c.unit("PH1").created_at == t(5)                   # the first one stands
    rep = c.ingest([Unit(unit_id="PH1", product_id="PHONE-B", lot_id="WO1", created_at=later)])
    assert "different content" in rep.refused[0][1]
