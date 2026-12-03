from datetime import datetime, timedelta, timezone

import pytest

from mfg_contracts import (Alarm, CertificateValue, ChangeRequest, Complaint, Decision, Hold,
                           MaterialLot, MaterialUse, Measurement, RecipeAdjustment, Run, Severity)
from mfg_quality import (Genealogy, MaterialSpec, ParameterSpec, inspect_material, investigate,
                         release_lot, supplier_scorecard, zero_acceptance_sample_size)

T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
SPEC = MaterialSpec("HF-49", {"assay": ParameterSpec(48.5, 49.5, coa_tolerance=0.2),
                              "metals": ParameterSpec(usl=10.0, required=False)})


def mlot(i, supplier="SUP1"):
    return MaterialLot(material_lot_id=f"ML{i}", material_id="HF-49", supplier_id=supplier,
                       received_at=T0, quantity=20)


def coa(i, assay, metals=1.0):
    return [CertificateValue(material_lot_id=f"ML{i}", parameter="assay", value=assay, issued_at=T0),
            CertificateValue(material_lot_id=f"ML{i}", parameter="metals", value=metals, issued_at=T0)]


def meas(lot, parameter, value, run_id=None, i=0):
    return Measurement(measurement_id=f"M-{lot}-{parameter}-{i}", lot_id=lot, run_id=run_id,
                       parameter=parameter, values=(value,), measured_at=T0, source_tool_id="LAB")


def inspect(i, coa_assay, our_assay, metals=1.0):
    return inspect_material(mlot(i), SPEC, coa(i, coa_assay, metals),
                            [] if our_assay is None else [meas(f"ML{i}", "assay", our_assay)],
                            decided_by="iqc-1", decided_at=T0)


def test_incoming_decisions():
    assert inspect(1, 49.0, 49.1).decision is Decision.ACCEPT
    d = inspect(2, 49.0, 48.0)
    assert d.decision is Decision.REJECT and "measured 48" in d.reasons[0]
    d = inspect(3, 49.4, 49.0)
    assert d.decision is Decision.HOLD and "differs" in d.reasons[0]
    assert inspect(4, 49.0, None).reasons == ("assay not measured",)
    assert inspect(5, 49.0, 49.0, metals=12).decision is Decision.REJECT
    with pytest.raises(ValueError, match="spec is for"):
        inspect_material(MaterialLot(material_lot_id="X", material_id="NH3", supplier_id="S",
                                     received_at=T0, quantity=1), SPEC, [], [],
                         decided_by="q", decided_at=T0)


def test_scorecard_shows_a_supplier_whose_certificates_read_high():
    lots, dispositions, certs, ours = [], [], [], []
    for i in range(10):
        supplier = "SUP1" if i < 5 else "SUP2"
        lots.append(mlot(i, supplier))
        bias = 0.0 if supplier == "SUP1" else 0.15
        certs += coa(i, 49.0 + bias)
        ours.append(meas(f"ML{i}", "assay", 49.0))
        dispositions.append(inspect_material(lots[-1], SPEC, coa(i, 49.0 + bias), [ours[-1]],
                                             decided_by="q", decided_at=T0))
    card = supplier_scorecard(lots, dispositions, certs, ours)
    assert card["SUP1"].acceptance_rate == 1.0 and card["SUP1"].coa_bias["assay"] == pytest.approx(0)
    assert card["SUP2"].coa_bias["assay"] == pytest.approx(0.15) and card["SUP2"].coa_pairs["assay"] == 5


def test_zero_acceptance_sample_size():
    assert zero_acceptance_sample_size(0.01, 0.95) == 299
    assert zero_acceptance_sample_size(0.05, 0.90) == 45
    with pytest.raises(ValueError):
        zero_acceptance_sample_size(0, 0.9)


def line_records():
    """Three lots; LOT-2 and LOT-3 used material lot ML7 and a critical alarm hit LOT-3."""
    recs = []
    for i in (1, 2, 3):
        run = Run(run_id=f"R{i}", lot_id=f"LOT-{i}", tool_id="T1", recipe_id="RC",
                  recipe_version=1 if i == 1 else 2, adjustment_id=f"A{i}",
                  setpoints_recommended={"u": 1.0}, setpoints_used={"u": 1.0},
                  started_at=T0 + timedelta(hours=i), ended_at=T0 + timedelta(hours=i, minutes=5))
        recs += [run,
                 RecipeAdjustment(adjustment_id=f"A{i}", recipe_id="RC",
                                  recipe_version=run.recipe_version, tool_id="T1",
                                  offsets={"u": 0.1}, source="control", created_at=T0,
                                  change_id=f"C{i}"),
                 ChangeRequest(change_id=f"C{i}", target_kind="adjustment", target_id=f"A{i}",
                               summary="s", proposed_by="control", proposed_at=T0),
                 MaterialUse(run_id=f"R{i}", material_lot_id="ML7" if i > 1 else "ML6"),
                 meas(f"LOT-{i}", "yield", 0.95, run_id=f"R{i}", i=i)]
    recs += [mlot(6), mlot(7, "SUP2"),
             Alarm(alarm_id="AL1", source="fdc", severity=Severity.CRITICAL, message="m",
                   raised_at=T0, tool_id="T1", run_id="R3")]
    return recs


def test_lot_release():
    recs = line_records()
    runs = [r for r in recs if isinstance(r, Run)]
    meas_ = [r for r in recs if isinstance(r, Measurement)]
    alarms = [r for r in recs if isinstance(r, Alarm)]
    specs = {"yield": ParameterSpec(lsl=0.9), "thickness": ParameterSpec(1, 2, required=False)}
    ok = release_lot("LOT-1", runs, meas_, alarms, [], specs, decided_by="oqc", decided_at=T0)
    assert ok.decision is Decision.ACCEPT
    held = release_lot("LOT-3", runs, meas_, alarms, [], specs, decided_by="oqc", decided_at=T0)
    assert held.decision is Decision.HOLD and "AL1" in held.reasons[0]
    hold = Hold(hold_id="H1", tool_id="T1", reason="r", placed_by="spc",
                placed_at=T0 + timedelta(minutes=90))
    during = release_lot("LOT-2", runs, meas_, [], [hold], specs, decided_by="oqc", decided_at=T0)
    assert "while T1 was on hold" in during.reasons[0]
    bad = release_lot("LOT-1", runs, [meas("LOT-1", "yield", 0.5, "R1")], [], [], specs,
                      decided_by="oqc", decided_at=T0)
    assert bad.decision is Decision.REJECT


def test_complaint_finds_shared_factors_and_containment():
    g = Genealogy(line_records())
    t = g.trace("LOT-3")
    assert t.recipe_versions == {"RC@2"} and t.material_lots == {"ML7"} and t.suppliers == {"SUP2"}
    assert [c.change_id for c in t.changes] == ["C3"] and t.alarms[0].alarm_id == "AL1"
    c = Complaint(complaint_id="CP1", customer_id="CU", product_id="P",
                  lot_ids=("LOT-2", "LOT-3", "LOT-9"), description="field failures",
                  received_at=T0)
    rep = investigate(c, g)
    assert rep.missing_lots == ["LOT-9"]
    assert rep.shared["material_lots"] == [("ML7", 2)]
    assert rep.shared["recipe_versions"] == [("RC@2", 2)]
    assert rep.containment == {"ML7": ("LOT-2", "LOT-3")}
    assert g.lots_run_on("T1", T0, T0 + timedelta(hours=2, minutes=30)) == ("LOT-1", "LOT-2")
