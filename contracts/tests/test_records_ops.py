"""Operations and quality records."""

from datetime import datetime, timedelta, timezone

import pytest

from mfg_contracts import (AccessDenied, Assembly, CertificateValue, Complaint, ContractError,
                           ControllerSetting, ControlLimits, Decision, Defect, FacilityReading,
                           Hold, MaterialLot, MaterialUse, QualityDisposition, Run, TestResult,
                           Ticket, TicketStatus, Unit, UnitRun, UserAccount)

T0 = datetime(2026, 1, 1, 8, 0, tzinfo=timezone.utc)


def more_records():
    return [
        ControlLimits(chart_id="CH1", parameter="depth", tool_id="T1", center=1.0, sigma=0.1,
                      lsl=0.5, usl=1.5, rules=("beyond_3s",), created_at=T0, change_id="C1"),
        Hold(hold_id="H1", tool_id="T1", reason="SPC alarm", placed_by="spc", placed_at=T0,
             alarm_id="AL1", released_by="tech-1", released_at=T0 + timedelta(hours=1),
             release_note="probe replaced"),
        Ticket(ticket_id="TK1", title="Replace probe", asset_id="T1", priority=2,
               opened_by="fdc", opened_at=T0, status=TicketStatus.DONE,
               closed_at=T0 + timedelta(hours=2), resolution="replaced"),
        FacilityReading(asset_id="EXH-1", sensor="pressure", value=-1.2, measured_at=T0,
                        unit="kPa"),
        MaterialLot(material_lot_id="ML1", material_id="HF-49", supplier_id="SUP1",
                    received_at=T0, quantity=20, unit="L"),
        CertificateValue(material_lot_id="ML1", parameter="assay", value=49.1, issued_at=T0),
        MaterialUse(run_id="R1", material_lot_id="ML1", quantity=0.5),
        QualityDisposition(disposition_id="D1", subject_kind="material_lot", subject_id="ML1",
                           decision=Decision.HOLD, reasons=("assay disagrees with CoA",),
                           decided_by="qe-1", decided_at=T0),
        Complaint(complaint_id="CP1", customer_id="CUST1", product_id="P1", lot_ids=("L1",),
                  description="parametric failures", received_at=T0),
        UserAccount(user_id="u1", display_name="Engineer One", roles=("process_engineer",),
                    changed_at=T0, change_id="BOOTSTRAP"),
        AccessDenied(actor="u1", action="approve:recipe", target="CHG-1",
                     reason="no permission", at=T0),
        ControllerSetting(tool_id="T1", recipe_id="RC", settings='{"targets": {"y": 1.0}}',
                          attached_by="u1", attached_at=T0),
        Unit(unit_id="SN1", product_id="PHONE-A", created_at=T0, lot_id="WO1", panel_id="PNL1"),
        Assembly(parent_unit_id="SN1", child_kind="material_lot", child_id="REEL7",
                 assembled_at=T0, position="U12", run_id="R1"),
        TestResult(result_id="TR1", unit_id="SN1", tool_id="FCT1", test_name="vbat",
                   passed=True, value=3.7, lsl=3.6, usl=3.9, unit="V", tested_at=T0),
        Defect(defect_id="D1", unit_id="SN1", tool_id="AOI1", code="BRIDGE", location="U12",
               found_at=T0, status="repaired", closed_by="tech-1",
               closed_at=T0 + timedelta(minutes=5)),
        UnitRun(unit_id="SN1", run_id="R1"),
    ]


def test_control_limits_match_their_context():
    lim = more_records()[0]
    assert lim.matches("depth", "T1", "ANY")
    assert not lim.matches("depth", "T2", "ANY")
    assert not lim.matches("width", "T1", "ANY")
    with pytest.raises(ContractError, match="positive"):
        ControlLimits(chart_id="C", parameter="p", center=0, sigma=0, created_at=T0, change_id="C")
    with pytest.raises(ContractError, match="below usl"):
        ControlLimits(chart_id="C", parameter="p", center=0, sigma=1, lsl=2, usl=1,
                      created_at=T0, change_id="C")


def test_hold_release_needs_a_person_and_a_note():
    args = dict(hold_id="H", tool_id="T1", reason="r", placed_by="spc", placed_at=T0)
    assert Hold(**args).active
    with pytest.raises(ContractError, match="needs released_by"):
        Hold(released_at=T0, released_by="tech-1", **args)
    assert not more_records()[1].active


def test_ticket_closing_rules():
    args = dict(ticket_id="T", title="t", asset_id="A", opened_by="x", opened_at=T0)
    assert Ticket(priority=4, **args).is_open
    for p in (0, 5, 1.0):
        with pytest.raises(ContractError, match="priority"):
            Ticket(priority=p, **args)
    with pytest.raises(ContractError, match="closed_at"):
        Ticket(priority=1, status="done", resolution="x", **args)
    with pytest.raises(ContractError, match="resolution"):
        Ticket(priority=1, status="done", closed_at=T0, **args)


def test_quality_records_rules():
    with pytest.raises(ContractError, match="reason"):
        QualityDisposition(disposition_id="D", subject_kind="product_lot", subject_id="L",
                           decision="reject", decided_by="q", decided_at=T0)
    with pytest.raises(ContractError, match="subject_kind"):
        QualityDisposition(disposition_id="D", subject_kind="tool", subject_id="L",
                           decision="accept", decided_by="q", decided_at=T0)
    with pytest.raises(ContractError, match="at least one lot"):
        Complaint(complaint_id="C", customer_id="X", product_id="P", lot_ids=(),
                  description="d", received_at=T0)
    with pytest.raises(ContractError, match="positive"):
        MaterialLot(material_lot_id="M", material_id="m", supplier_id="s", received_at=T0,
                    quantity=0)


def test_account_roles_are_sorted_and_checked():
    acct = UserAccount(user_id="u1", display_name="U", roles=("b", "a", "a"), changed_at=T0,
                       change_id="C1")
    assert acct.roles == ("a", "b") and acct.active
    with pytest.raises(ContractError, match="display_name"):
        UserAccount(user_id="u1", display_name=" ", changed_at=T0, change_id="C1")
    with pytest.raises(ContractError, match="True or False"):
        UserAccount(user_id="u1", display_name="U", active=1, changed_at=T0, change_id="C1")
    with pytest.raises(ContractError, match="reason"):
        AccessDenied(actor="u1", action="x", reason="", at=T0)


def test_discrete_record_rules():
    with pytest.raises(ContractError, match="disagrees"):
        TestResult(result_id="T", unit_id="SN", tool_id="FCT", test_name="v", passed=True,
                   value=4.0, lsl=3.6, usl=3.9, tested_at=T0)
    assert not TestResult(result_id="T", unit_id="SN", tool_id="FCT", test_name="v",
                          passed=False, value=4.0, usl=3.9, tested_at=T0).passed
    with pytest.raises(ContractError, match="attempt"):
        TestResult(result_id="T", unit_id="SN", tool_id="FCT", test_name="v", passed=True,
                   attempt=0, tested_at=T0)
    with pytest.raises(ContractError, match="itself"):
        Assembly(parent_unit_id="SN", child_kind="unit", child_id="SN", assembled_at=T0)
    with pytest.raises(ContractError, match="closed_by and closed_at"):
        Defect(defect_id="D", unit_id="SN", tool_id="AOI", code="X", found_at=T0,
               status="scrapped")
    with pytest.raises(ContractError, match="twice"):
        Run(run_id="R", lot_id="L", tool_id="T", recipe_id="RC", recipe_version=1,
            setpoints_recommended={}, setpoints_used={}, started_at=T0, ended_at=T0,
            unit_ids=("SN1", "SN1"))
