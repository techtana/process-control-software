"""The shared records validate themselves and survive a JSON round trip."""

import json
from datetime import datetime, timedelta, timezone

import pytest

from mfg_contracts import (RECORD_TYPES, SCHEMA_VERSION, AdjustmentLimits, Alarm, ChangeRequest, ChangeStatus,
                           ContractError, JsonlLog, Lot, Measurement, MemoryLog, ParameterDef, ParameterKind,
                           RecipeAdjustment, RecipeStatus, RecipeVersion, Run, Severity,
                           ToolDef, TraceRef, record_from_dict)

T0 = datetime(2026, 1, 1, 8, 0, tzinfo=timezone.utc)


def make_recipe(**over):
    args = dict(recipe_id="ETCH-A", version=1, tool_type="etcher",
                setpoints={"power": 300, "pressure": 12.5}, context={"load_port": "LP1"},
                collection=("rf_forward",), status=RecipeStatus.RELEASED, created_at=T0,
                created_by="engineer-1", change_id="CHG-1")
    args.update(over)
    return RecipeVersion(**args)


def make_run(**over):
    args = dict(run_id="R1", lot_id="L1", tool_id="T1", recipe_id="ETCH-A", recipe_version=1,
                setpoints_recommended={"power": 300.0}, setpoints_used={"power": 299.0},
                started_at=T0, ended_at=T0 + timedelta(minutes=5))
    args.update(over)
    return Run(**args)


def one_of_each():
    tool = ToolDef(tool_id="T1", tool_type="etcher", chambers=("A", "B"), parameters=(
        ParameterDef(name="power", kind=ParameterKind.SETPOINT, unit="W", lower=0, upper=500),
        ParameterDef(name="rf_forward", kind="sensor"),
    ))
    return [
        tool,
        tool.parameters[0],
        Lot(lot_id="L1", product_id="P1", created_at=T0),
        make_recipe(),
        RecipeAdjustment(adjustment_id="A1", recipe_id="ETCH-A", recipe_version=1, tool_id="T1",
                         offsets={"power": -2.5}, source="control", created_at=T0,
                         change_id="CHG-2"),
        AdjustmentLimits(recipe_id="ETCH-A", max_offset={"power": 10}, created_at=T0,
                         change_id="CHG-3"),
        make_run(chamber="A", adjustment_id="A1", context={"load_port": "LP1"}),
        Measurement(measurement_id="M1", lot_id="L1", run_id="R1", parameter="depth",
                    values=(1.0, 1.1, 0.9), unit="nm", measured_at=T0, source_tool_id="MET1"),
        Measurement(measurement_id="M2", lot_id="L1", parameter="film", values=[5],
                    measured_at=T0, source_tool_id="MET1"),
        TraceRef(trace_id="TR1", run_id="R1", tool_id="T1", sensors=("rf_forward",),
                 n_samples=600, sample_period_s=0.5, started_at=T0, uri="store://traces/R1"),
        Alarm(alarm_id="AL1", source="spc", severity=Severity.WARNING,
              message="depth above upper control limit", raised_at=T0, tool_id="T1",
              run_id="R1", parameter="depth"),
        ChangeRequest(change_id="CHG-1", target_kind="recipe", target_id="ETCH-A@1",
                      summary="Release ETCH-A v1", proposed_by="engineer-1", proposed_at=T0,
                      status=ChangeStatus.APPLIED, decided_by="approver-1",
                      decided_at=T0 + timedelta(hours=1), applied_at=T0 + timedelta(hours=2)),
    ]


def test_every_record_type_round_trips_through_json():
    from test_records_ops import more_records
    records = one_of_each() + more_records()
    assert {type(r).__name__ for r in records} == set(RECORD_TYPES)
    for rec in records:
        payload = json.loads(json.dumps(rec.to_dict()))
        assert payload["schema_version"] == SCHEMA_VERSION
        assert record_from_dict(payload) == rec


def test_records_are_immutable():
    recipe = make_recipe()
    with pytest.raises(AttributeError):
        recipe.version = 2
    with pytest.raises(TypeError):
        recipe.setpoints["power"] = 1.0
    source = {"power": 300.0}
    kept = make_recipe(setpoints=source)
    source["power"] = 999.0
    assert kept.setpoints["power"] == 300.0


def test_naive_datetimes_are_refused_and_others_become_utc():
    with pytest.raises(ContractError, match="timezone"):
        Lot(lot_id="L1", product_id="P1", created_at=datetime(2026, 1, 1))
    plus7 = timezone(timedelta(hours=7))
    lot = Lot(lot_id="L1", product_id="P1", created_at=datetime(2026, 1, 1, 15, tzinfo=plus7))
    assert lot.created_at == T0 and lot.created_at.utcoffset() == timedelta(0)


@pytest.mark.parametrize("bad", ["", " T1", None, 7])
def test_ids_must_be_clean_non_empty_strings(bad):
    with pytest.raises(ContractError):
        make_run(tool_id=bad)


def test_unknown_fields_and_other_schema_versions_are_refused():
    payload = make_run().to_dict()
    with pytest.raises(ContractError, match="unknown fields"):
        Run.from_dict({**payload, "operator": "x"})
    with pytest.raises(ContractError, match="schema version"):
        Run.from_dict({**payload, "schema_version": SCHEMA_VERSION + 1})
    with pytest.raises(ContractError, match="expected a Lot"):
        Lot.from_dict(payload)
    with pytest.raises(ContractError, match="unknown record type"):
        record_from_dict({"record": "Nope"})


def test_recipe_beyond_draft_needs_a_change_request():
    make_recipe(status=RecipeStatus.DRAFT, change_id=None)
    for status in (RecipeStatus.RELEASED, RecipeStatus.RETIRED):
        with pytest.raises(ContractError, match="change_id"):
            make_recipe(status=status, change_id=None)


@pytest.mark.parametrize("value", [float("nan"), float("inf"), "300", True, None])
def test_setpoints_must_be_finite_numbers(value):
    with pytest.raises(ContractError):
        make_recipe(setpoints={"power": value})


def test_recipe_version_must_be_a_positive_integer():
    for version in (0, -1, 1.0, True):
        with pytest.raises(ContractError):
            make_recipe(version=version)


def test_adjustment_adds_offsets_and_refuses_the_wrong_recipe():
    recipe = make_recipe()
    adj = RecipeAdjustment(adjustment_id="A1", recipe_id="ETCH-A", recipe_version=1,
                           tool_id="T1", offsets={"power": -2.5}, source="control",
                           created_at=T0, change_id="CHG-2")
    assert adj.apply(recipe) == {"power": 297.5, "pressure": 12.5}
    with pytest.raises(ContractError, match="not"):
        adj.apply(make_recipe(version=2))
    stray = RecipeAdjustment(adjustment_id="A2", recipe_id="ETCH-A", recipe_version=1,
                             tool_id="T1", offsets={"flow": 1.0}, source="control",
                             created_at=T0, change_id="CHG-3")
    with pytest.raises(ContractError, match="unknown setpoints"):
        stray.apply(recipe)


def test_adjustment_always_needs_a_change_request():
    with pytest.raises(ContractError):
        RecipeAdjustment(adjustment_id="A1", recipe_id="ETCH-A", recipe_version=1,
                         tool_id="T1", offsets={}, source="control", created_at=T0,
                         change_id=None)


def test_run_keeps_recommended_and_used_setpoints_aligned():
    with pytest.raises(ContractError, match="different parameters"):
        make_run(setpoints_used={"pressure": 1.0})
    with pytest.raises(ContractError, match="ends before"):
        make_run(ended_at=T0 - timedelta(seconds=1))


def test_measurement_has_at_least_one_finite_value():
    args = dict(measurement_id="M1", lot_id="L1", parameter="depth", measured_at=T0,
                source_tool_id="MET1")
    assert Measurement(values=(1.0, 2.0, 3.0), **args).mean == pytest.approx(2.0)
    for values in ((), (1.0, float("nan"))):
        with pytest.raises(ContractError):
            Measurement(values=values, **args)


def test_change_request_status_needs_its_evidence():
    args = dict(change_id="C1", target_kind="recipe", target_id="X", summary="s",
                proposed_by="e1", proposed_at=T0)
    proposed = ChangeRequest(**args)
    assert not proposed.permits_write
    with pytest.raises(ContractError, match="decided_by"):
        ChangeRequest(status=ChangeStatus.APPROVED, **args)
    approved = ChangeRequest(status="approved", decided_by="a1", decided_at=T0, **args)
    assert approved.permits_write
    with pytest.raises(ContractError, match="applied_at"):
        ChangeRequest(status=ChangeStatus.APPLIED, decided_by="a1", decided_at=T0, **args)
    with pytest.raises(ContractError, match="before it is proposed"):
        ChangeRequest(status=ChangeStatus.REJECTED, decided_by="a1",
                      decided_at=T0 - timedelta(days=1), **args)
    rejected = ChangeRequest(status=ChangeStatus.REJECTED, decided_by="a1", decided_at=T0, **args)
    assert not rejected.permits_write


def test_tool_definition_lookups_and_limits():
    tool = one_of_each()[0]
    assert tool.names(ParameterKind.SETPOINT) == ("power",)
    assert tool.names("sensor") == ("rf_forward",)
    power = tool.parameter("power")
    assert power.clip(900) == 500 and power.clip(-5) == 0 and power.in_range(250)
    assert not power.in_range(501)
    with pytest.raises(KeyError):
        tool.parameter("flow")
    with pytest.raises(ContractError, match="duplicate"):
        ToolDef(tool_id="T1", tool_type="etcher", parameters=(power, power))
    with pytest.raises(ContractError, match="above upper"):
        ParameterDef(name="p", kind="setpoint", lower=2, upper=1)


def test_alarm_and_trace_rules():
    alarm = next(r for r in one_of_each() if isinstance(r, Alarm))
    assert alarm.active
    with pytest.raises(ContractError, match="cleared before"):
        Alarm(alarm_id="A", source="spc", severity="info", message="m", raised_at=T0,
              cleared_at=T0 - timedelta(seconds=1))
    with pytest.raises(ContractError, match="twice"):
        TraceRef(trace_id="TR", run_id="R1", tool_id="T1", sensors=("a", "a"), n_samples=1,
                 sample_period_s=1.0, started_at=T0, uri="u")


def test_recipe_ref_names_the_version():
    assert make_recipe(version=3).ref == "ETCH-A@3"


def test_adjustment_limits_flag_offsets_beyond_them():
    limits = AdjustmentLimits(recipe_id="ETCH-A", max_offset={"power": 10, "pressure": 0},
                              created_at=T0, change_id="C")
    assert limits.violations({"power": 10.0, "pressure": 0.0}) == {}
    assert limits.violations({"power": -10.5, "flow": 0.1}) == {"power": -10.5, "flow": 0.1}
    with pytest.raises(ContractError, match="negative"):
        AdjustmentLimits(recipe_id="ETCH-A", max_offset={"power": -1}, created_at=T0,
                         change_id="C")


def test_jsonl_log_survives_reopening_and_keeps_order(tmp_path):
    path = tmp_path / "nested" / "records.jsonl"
    records = one_of_each()
    log = JsonlLog(path)
    log.append(*records[:4])
    log.append(records[4])
    log.append()
    assert list(log) == records[:5]
    reopened = JsonlLog(path)
    assert list(reopened) == records[:5] and len(reopened) == 5
    reopened.append(*records[5:])
    assert list(JsonlLog(path)) == records
    assert len(path.read_text(encoding="utf-8").splitlines()) == len(records)


def test_logs_refuse_non_records_and_damaged_files(tmp_path):
    for log in (MemoryLog(), JsonlLog(tmp_path / "a.jsonl")):
        with pytest.raises(ContractError, match="only records"):
            log.append(make_run(), {"record": "Run"})
        assert len(log) == 0, "a refused group must leave nothing behind"
    path = tmp_path / "b.jsonl"
    JsonlLog(path).append(make_run())
    with path.open("a", encoding="utf-8") as fh:
        fh.write('{"record": "Run", "run_id": "half')
    with pytest.raises(ContractError, match="line 2"):
        JsonlLog(path)
