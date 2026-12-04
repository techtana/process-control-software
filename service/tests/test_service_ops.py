"""Tickets, the facility feed and quality through the API and the screens."""

from service_helpers import RECIPE, TOOL, commission, make, post, sign_in

T = "2027-01-01T00:00:00+00:00"


def test_tickets_through_api_and_screen(tmp_path):
    app, client = make(tmp_path)
    eng = sign_in(client, "eng-1")
    r = post(client, "/api/v1/tickets", eng,
             {"title": "Chiller noisy", "asset_id": TOOL, "priority": 2})
    assert r.status_code == 201
    tid = r.json()["ticket_id"]
    qe = sign_in(client, "quality-1")
    assert post(client, f"/api/v1/tickets/{tid}/start", qe).status_code == 403
    tech = sign_in(client, "technician-1")
    assert post(client, f"/api/v1/tickets/{tid}/start", tech).json()["assignee"] == "technician-1"
    page = client.get("/tickets").text
    assert "Chiller noisy" in page and "Resolution" in page
    r = client.post(f"/ui/tickets/{tid}/close", data={"csrf": tech, "resolution": "bearing"})
    assert r.status_code == 200 and f"{tid} closed." in r.text
    assert client.get("/api/v1/tickets").json()["backlog"] == []
    assert post(client, "/api/v1/tickets", tech,
                {"title": "x", "asset_id": TOOL, "priority": 9}).status_code == 422


def test_facility_feed_needs_a_feed_account(tmp_path):
    app, client = make(tmp_path)
    reading = {"asset_id": "EXH-1", "sensor": "pressure", "value": -50, "measured_at": T}
    tech = sign_in(client, "technician-1")
    r = post(client, "/api/v1/facility/readings", tech, {"readings": [reading]})
    assert r.status_code == 403 and "feed_facility" in r.json()["detail"]
    feed = sign_in(client, "feed-1")
    r = post(client, "/api/v1/facility/readings", feed, {"readings": [reading]})
    # no facility assets configured in this test site: the sensor is unknown
    assert r.status_code == 404 and "unknown sensor" in r.json()["detail"]
    r = post(client, "/api/v1/facility/readings", feed, {"readings": []})
    assert r.status_code == 200 and r.json() == {"accepted": 0, "alarms": []}


def test_material_inspection_lot_release_and_complaint(tmp_path):
    app, client = make(tmp_path)
    commission(client, app)
    for _ in range(6):
        app.state.runner.step()
    qe = sign_in(client, "quality-1")
    r = post(client, "/api/v1/quality/material-lots", qe,
             {"material_lot_id": "ML1", "material_id": "HF-49", "supplier_id": "SUP1",
              "quantity": 20, "received_at": T, "certificate": {"assay": 49.4}})
    assert r.status_code == 201
    r = post(client, "/api/v1/quality/material-lots/ML1/inspect", qe,
             {"spec": {"assay": {"lsl": 48.5, "usl": 49.5, "coa_tolerance": 0.2}},
              "measurements": {"assay": [49.0, 49.02]}, "measured_at": T})
    assert r.status_code == 200 and r.json()["decision"] == "hold"
    assert client.get("/api/v1/quality/suppliers").json()[0]["held"] == 1

    with app.state.runner.locked() as site:
        lots = [r.lot_id for r in site.collection.runs(tool_id=TOOL)]
    lot = lots[1]
    # no SPC chart with specification limits yet: the release must be told the specs
    r = post(client, f"/api/v1/quality/lots/{lot}/release", qe, {})
    assert r.status_code == 409 and "has no final specifications" in r.json()["detail"]
    r = post(client, f"/api/v1/quality/lots/{lot}/release", qe,
             {"specs": {"y0": {"lsl": -1000, "usl": 1000}}})
    assert r.status_code == 200 and r.json()["decision"] == "accept"
    info = client.get(f"/api/v1/quality/lots/{lot}").json()
    assert info["trace"]["recipe_versions"] == [f"{RECIPE}@1"]
    assert [d["decision"] for d in info["dispositions"]] == ["accept"]
    assert client.get("/api/v1/quality/lots/LOT-404").status_code == 404

    r = post(client, "/api/v1/quality/complaints", qe,
             {"complaint_id": "CP1", "customer_id": "CU1", "product_id": "PRODUCT-A",
              "lot_ids": [lot, "LOT-404"], "description": "parametric fails", "received_at": T})
    assert r.status_code == 201
    rep = client.get("/api/v1/quality/complaints/CP1").json()
    assert rep["missing_lots"] == ["LOT-404"] and lot in rep["lots"]

    page = client.get(f"/quality?lot={lot}").text
    assert "Decide release" not in page and "must" in page          # no chart has specs
    assert "accept" in page and "SUP1" in page
    assert "CP1" in client.get("/quality").text
    assert "Not found at this site: LOT-404" in client.get("/quality/complaints/CP1").text
    eng = sign_in(client, "eng-1")
    assert "must" not in client.get(f"/quality?lot={lot}").text      # no release right
    assert post(client, f"/api/v1/quality/lots/{lot}/release", eng, {}).status_code == 403
