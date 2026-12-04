"""Every record store answers the same lookups the same way."""

import dataclasses
from datetime import datetime, timedelta, timezone

import pytest

from mfg_contracts import (INDEX, RECORD_TYPES, ChangeRequest, ChangeStatus, ContractError,
                           JsonlLog, MemoryLog, Run, SqliteStore)

T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)


def run(i, tool="T1", lot=None):
    return Run(run_id=f"R{i}", lot_id=lot or f"L{i}", tool_id=tool, recipe_id="RC",
               recipe_version=1, setpoints_recommended={"u": 1.0}, setpoints_used={"u": 1.0},
               started_at=T0 + timedelta(minutes=i), ended_at=T0 + timedelta(minutes=i))


def change(i, status=ChangeStatus.PROPOSED, kind="recipe"):
    extra = {} if status is ChangeStatus.PROPOSED else dict(decided_by="a", decided_at=T0)
    if status is ChangeStatus.APPLIED:
        extra["applied_at"] = T0
    return ChangeRequest(change_id=f"C{i}", target_kind=kind, target_id=f"X{i}", summary="s",
                         proposed_by="p", proposed_at=T0, status=status, **extra)


@pytest.fixture(params=["memory", "jsonl", "sqlite"])
def log(request, tmp_path):
    if request.param == "memory":
        return MemoryLog()
    if request.param == "jsonl":
        return JsonlLog(tmp_path / "log.jsonl")
    return SqliteStore(tmp_path / "site.db").log("collection")


def test_every_record_type_has_an_index():
    assert set(RECORD_TYPES) <= set(INDEX)


def test_find_latest_count(log):
    log.append(*(run(i, tool="T1" if i % 2 else "T2") for i in range(10)))
    assert len(log) == 10
    assert [r.run_id for r in log.find(Run, tool_id="T1")] == ["R1", "R3", "R5", "R7", "R9"]
    assert [r.run_id for r in log.find(Run, tool_id="T2", newest_first=True, limit=2)] == [
        "R8", "R6"]
    assert log.latest(Run, tool_id="T1").run_id == "R9"
    assert log.latest(Run, run_id="nope") is None
    assert log.count(Run, tool_id="T2") == 5 and log.count(Run) == 10
    assert log.find(ChangeRequest) == []
    assert [r.run_id for r in log] == [f"R{i}" for i in range(10)]
    with pytest.raises(ContractError, match="cannot be looked up by"):
        log.find(Run, chamber="A")


def test_current_is_the_latest_copy_of_each_record(log):
    log.append(change(1), change(2), change(3))
    log.append(change(1, ChangeStatus.APPROVED), change(3, ChangeStatus.APPROVED))
    log.append(change(1, ChangeStatus.APPLIED))
    assert [c.change_id for c in log.current(ChangeRequest)] == ["C1", "C2", "C3"]
    assert [c.change_id for c in log.current(ChangeRequest, status="proposed")] == ["C2"]
    assert [c.change_id for c in log.current(ChangeRequest, status=ChangeStatus.APPROVED)] == [
        "C3"]
    assert [c.change_id for c in log.current(ChangeRequest, newest_first=True, limit=2)] == [
        "C3", "C2"]
    assert log.distinct(ChangeRequest) == 3 and log.count(ChangeRequest) == 6
    assert [c.status.value for c in log.find(ChangeRequest, change_id="C1")] == [
        "proposed", "approved", "applied"]


def test_refused_appends_leave_nothing(log):
    with pytest.raises(ContractError, match="only records"):
        log.append(run(1), "not a record")
    assert len(log) == 0


def test_sqlite_logs_share_one_file_and_survive_reopening(tmp_path):
    store = SqliteStore(tmp_path / "site.db")
    store.log("a").append(run(1))
    store.log("b").append(run(2), run(3))
    store.close()
    again = SqliteStore(tmp_path / "site.db")
    assert [r.run_id for r in again.log("a")] == ["R1"]
    assert again.log("b").count(Run) == 2 and again.logs() == ["a", "b"]
    again.backup(tmp_path / "copy" / "site.db")
    copy = SqliteStore(tmp_path / "copy" / "site.db")
    assert [r.run_id for r in copy.log("b")] == ["R2", "R3"]


def test_sqlite_iterates_in_batches_without_loading_everything(tmp_path):
    log = SqliteStore(tmp_path / "site.db").log("x")
    log.append(*(run(i) for i in range(2500)))
    it = iter(log)
    assert next(it).run_id == "R0"
    assert sum(1 for _ in it) == 2499
    assert log.latest(Run, lot_id="L1234").run_id == "R1234"


def test_none_keys_match_missing_values(log):
    from mfg_contracts import Measurement
    m1 = Measurement(measurement_id="M1", lot_id="L1", parameter="x", values=(1.0,),
                     measured_at=T0, source_tool_id="S")
    m2 = dataclasses.replace(m1, measurement_id="M2", run_id="R1")
    log.append(m1, m2)
    assert [m.measurement_id for m in log.find(Measurement, lot_id="L1", run_id=None)] == ["M1"]
