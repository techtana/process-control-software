"""The collector joins, de-duplicates, holds and pushes records."""

import dataclasses
from datetime import datetime, timedelta, timezone

import pytest

from mfg_collection import CollectionError, Collector
from mfg_contracts import JsonlLog, Lot, MaterialUse, Measurement, MemoryLog, Run, TraceRef

T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)


def lot(i=1):
    return Lot(lot_id=f"L{i}", product_id="P", created_at=T0)


def run(i=1, lot_id="L1", tool="T1"):
    return Run(run_id=f"R{i}", lot_id=lot_id, tool_id=tool, recipe_id="RC", recipe_version=1,
               setpoints_recommended={"u": 1.0}, setpoints_used={"u": 1.0},
               started_at=T0 + timedelta(hours=i), ended_at=T0 + timedelta(hours=i, minutes=5))


def meas(i=1, run_id="R1", lot_id="L1", parameter="y"):
    return Measurement(measurement_id=f"M{i}", lot_id=lot_id, run_id=run_id, parameter=parameter,
                       values=(1.0, 2.0), measured_at=T0, source_tool_id="MET")


def trace(run_id="R1", tool="T1"):
    return TraceRef(trace_id=f"{run_id}-T", run_id=run_id, tool_id=tool, sensors=("s",),
                    n_samples=10, sample_period_s=1.0, started_at=T0, uri=f"x://{run_id}")


def test_records_in_order_are_accepted_and_queryable():
    c = Collector(MemoryLog())
    incoming = meas(9, run_id=None, parameter="x")
    rep = c.ingest([lot(), incoming, run(), trace(), meas(), MaterialUse(run_id="R1",
                                                                          material_lot_id="ML")])
    assert len(rep.accepted) == 6 and not (rep.held or rep.refused or rep.duplicates)
    assert c.run("R1").lot_id == "L1" and c.lot("L1").product_id == "P"
    assert c.measurements(run_id="R1") == (meas(),)
    assert c.incoming("L1") == (incoming,)
    assert c.measurements(lot_id="L1", parameter="x") == (incoming,)
    assert c.traces("R1") == (trace(),)
    assert c.material_uses("R1")[0].material_lot_id == "ML"
    assert c.runs(tool_id="T1") == (run(),) and c.runs(tool_id="T2") == ()


def test_out_of_order_records_are_held_then_released():
    c = Collector(MemoryLog())
    seen = []
    c.subscribe(seen.append)
    rep = c.ingest([meas(), trace(), run()])
    assert rep.accepted == [] and len(rep.held) == 3 and len(c.held()) == 3
    rep = c.ingest([lot()])
    assert [type(r).__name__ for r in rep.accepted] == ["Lot", "Run", "Measurement", "TraceRef"]
    assert rep.held == [] and c.held() == ()
    assert seen == rep.accepted


def test_duplicates_are_ignored_and_conflicts_refused():
    c = Collector(MemoryLog())
    c.ingest([lot(), run(), meas()])
    rep = c.ingest([meas(), dataclasses.replace(meas(), values=(5.0,))])
    assert rep.duplicates == [meas()]
    assert "different content" in rep.refused[0][1]
    assert c.measurements(run_id="R1")[0].values == (1.0, 2.0)


def test_joins_that_disagree_are_refused():
    c = Collector(MemoryLog())
    c.ingest([lot(1), lot(2), run(1, lot_id="L1")])
    rep = c.ingest([meas(1, run_id="R1", lot_id="L2"), trace("R1", tool="T9"), "not a record"])
    reasons = [r for _, r in rep.refused]
    assert "processed lot 'L1'" in reasons[0]
    assert "ran on 'T1'" in reasons[1]
    assert "does not take" in reasons[2]


def test_lot_history_spans_tools_in_time_order():
    c = Collector(MemoryLog())
    c.ingest([lot(), run(2, tool="T2"), run(1, tool="T1")])
    assert [r.tool_id for r in c.lot_history("L1")] == ["T1", "T2"]
    with pytest.raises(CollectionError):
        c.run("R9")


def test_a_failing_subscriber_does_not_stop_collection():
    c = Collector(MemoryLog())

    def boom(record):
        raise RuntimeError("downstream down")

    c.subscribe(boom)
    rep = c.ingest([lot(), run()])
    assert len(rep.accepted) == 2 and len(c.subscriber_errors) == 2


def test_state_is_rebuilt_from_the_file_but_held_records_are_not(tmp_path):
    path = tmp_path / "collection.jsonl"
    c = Collector(JsonlLog(path))
    c.ingest([lot(), run(), meas(), meas(2, run_id="R7")])
    again = Collector(JsonlLog(path))
    assert list(again.records()) == list(c.records()) and again.held() == ()
    assert again.ingest([meas()]).duplicates == [meas()]


def test_sqlite_collector_answers_without_loading_the_log(tmp_path, monkeypatch):
    from mfg_contracts import SqliteLog, SqliteStore
    store = SqliteStore(tmp_path / "site.db")
    c = Collector(store.log("collection"))
    c.ingest([lot(), run(), meas()])
    for i in range(2, 300):
        c.ingest([lot(i), run(i, lot_id=f"L{i}"), meas(i, run_id=f"R{i}", lot_id=f"L{i}")])
    store.close()

    def no_full_scan(self):
        raise AssertionError("the collector read the whole log")

    monkeypatch.setattr(SqliteLog, "__iter__", no_full_scan)
    again = Collector(SqliteStore(tmp_path / "site.db").log("collection"))
    assert again.run("R150").lot_id == "L150"
    assert [r.run_id for r in again.runs(tool_id="T1", limit=2)] == ["R298", "R299"]
    assert again.measurements(run_id="R7")[0].measurement_id == "M7"
    assert again.ingest([meas(7, run_id="R7", lot_id="L7")]).duplicates
    assert again.run_count(tool_id="T1") == 299
