"""Serialized units through the service: a test-station feed, lookups, repair, yield."""

from datetime import datetime, timedelta, timezone

import pytest

from mfg_contracts import Assembly, Defect, Lot, Run, TestResult, Unit
from service_helpers import make, post, sign_in

T0 = datetime(2027, 1, 1, tzinfo=timezone.utc)


def records():
    out = [Lot(lot_id="WO1", product_id="PHONE-A", created_at=T0)]
    for i in (1, 2, 3):
        out += [Unit(unit_id=f"BRD{i}", product_id="BOARD-A", lot_id="WO1", created_at=T0),
                Unit(unit_id=f"PH{i}", product_id="PHONE-A", lot_id="WO1", created_at=T0),
                Assembly(parent_unit_id=f"BRD{i}", child_kind="material_lot", child_id="REEL7",
                         position="U12", assembled_at=T0),
                Assembly(parent_unit_id=f"PH{i}", child_kind="unit", child_id=f"BRD{i}",
                         assembled_at=T0),
                Run(run_id=f"FCT-{i}", lot_id="WO1", tool_id="FCT", recipe_id="TEST",
                    recipe_version=1, setpoints_recommended={}, setpoints_used={},
                    started_at=T0 + timedelta(minutes=i), ended_at=T0 + timedelta(minutes=i),
                    unit_ids=(f"PH{i}",)),
                TestResult(result_id=f"TR{i}", unit_id=f"PH{i}", tool_id="FCT",
                           test_name="boot", passed=i != 2, run_id=f"FCT-{i}",
                           tested_at=T0 + timedelta(minutes=i))]
    out += [Defect(defect_id="D1", unit_id="PH2", tool_id="FCT", code="NO_BOOT",
                   run_id="FCT-2", found_at=T0 + timedelta(minutes=2)),
            TestResult(result_id="TR2b", unit_id="PH2", tool_id="FCT", test_name="boot",
                       passed=True, attempt=2, tested_at=T0 + timedelta(minutes=9))]
    return [r.to_dict() for r in out]


def test_line_feed_unit_lookup_repair_and_yield(tmp_path):
    app, client = make(tmp_path, dispatch=False)
    tech = sign_in(client, "technician-1")
    r = post(client, "/api/v1/line/records", tech, {"records": records()})
    assert r.status_code == 403 and "feed_line" in r.json()["detail"]
    feed = sign_in(client, "line-1")
    r = post(client, "/api/v1/line/records", feed, {"records": records()})
    assert r.status_code == 200, r.text
    assert r.json()["accepted"] == len(records()) and r.json()["refused"] == []
    assert post(client, "/api/v1/line/records", feed,
                {"records": records()}).json()["duplicates"] == len(records())
    bad = post(client, "/api/v1/line/records", feed,
               {"records": [{"record": "Unit", "unit_id": "x"}]})          # incomplete
    assert bad.status_code == 422 and "record 0 cannot be read" in bad.json()["detail"]
    from mfg_contracts import Ticket
    ticket = Ticket(ticket_id="TK1", title="t", asset_id="A", priority=3, opened_by="x",
                    opened_at=T0).to_dict()
    wrong = post(client, "/api/v1/line/records", feed, {"records": [ticket]})
    assert wrong.status_code == 409 and "does not take" in wrong.json()["detail"]

    tech = sign_in(client, "technician-1")
    h = client.get("/api/v1/units/PH2").json()
    assert [t["attempt"] for t in h["tests"]] == [1, 2]
    assert h["defects"][0]["status"] == "open" and h["components"][0]["child_id"] == "BRD2"
    assert client.get("/api/v1/units/NOPE").status_code == 404
    assert client.get("/api/v1/where-used/REEL7").json()["units"] == ["PH1", "PH2", "PH3"]

    r = post(client, "/api/v1/defects/D1/close", tech, {"status": "repaired",
                                                       "note": "reflowed U12"})
    assert r.status_code == 200 and r.json()["closed_by"] == "technician-1"
    assert post(client, "/api/v1/defects/D1/close", tech,
                {"status": "scrapped"}).status_code == 409
    qe = sign_in(client, "quality-1")
    assert post(client, "/api/v1/defects/D1/close", qe, {"status": "scrapped"}).status_code == 403

    y = client.get("/api/v1/yield").json()
    fct = y["stations"][0]
    assert (fct["units"], fct["first_pass"], fct["final_pass"]) == (3, 2, 3)
    assert y["rolled_throughput_yield"] == fct["fpy"]
    assert y["pareto"][0]["code"] == "NO_BOOT"


def test_a_fail_share_chart_is_approved_and_drawn(tmp_path):
    from service_helpers import TOOL
    app, client = make(tmp_path, dispatch=False)
    eng = sign_in(client, "eng-1")
    cid = post(client, "/api/v1/changes", eng, {"target_kind": "control_limits",
                                                "target_id": "FAIL", "summary": "fail share"}
               ).json()["change_id"]
    post(client, f"/api/v1/changes/{cid}/approve", sign_in(client, "approver-1"))
    eng = sign_in(client, "eng-1")
    r = post(client, "/api/v1/control-limits", eng,
             {"change_id": cid, "parameter": "cycle_ok", "center": 0.05, "tool_id": TOOL,
              "source": "test_fail_share", "window_minutes": 60})
    assert r.status_code == 200, r.text
    assert r.json()["sigma"] == pytest.approx((0.05 * 0.95) ** 0.5)
    out = [Lot(lot_id="WO1", product_id="PHONE-A", created_at=T0)]
    for i, h in enumerate([0] * 20 + [1]):
        at = T0 + timedelta(hours=h, minutes=i)
        out += [Unit(unit_id=f"SN{i}", product_id="PHONE-A", lot_id="WO1", created_at=at),
                Run(run_id=f"CY{i}", lot_id="WO1", tool_id=TOOL, recipe_id="SCREW",
                    recipe_version=1, setpoints_recommended={}, setpoints_used={},
                    started_at=at, ended_at=at, unit_ids=(f"SN{i}",)),
                TestResult(result_id=f"CY{i}-T0", unit_id=f"SN{i}", tool_id=TOOL,
                           test_name="cycle_ok", passed=i % 10 != 3, run_id=f"CY{i}",
                           tested_at=at)]
    feed = sign_in(client, "line-1")
    r = post(client, "/api/v1/line/records", feed, {"records": [x.to_dict() for x in out]})
    assert r.status_code == 200, r.text
    sign_in(client, "technician-1")
    chart = client.get("/api/v1/charts/FAIL").json()
    assert chart["points"] == [0.1] and chart["detail"][0]["size"] == 20
    page = client.get(f"/tools/{TOOL}").text
    assert "share failing, per 60 min" in page and "1 points" in page
