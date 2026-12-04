"""The operator screen: pages render, forms act, buttons follow permissions."""

from service_helpers import RECIPE, TOOL, commission, make, sign_in


def test_pages_render_for_a_signed_in_user(tmp_path):
    app, client = make(tmp_path)
    commission(client, app)
    for _ in range(5):
        app.state.runner.step()
    sign_in(client, "eng-1")
    for path, text in [("/", "Overview"), ("/changes", "Propose a change"),
                       ("/recipes", RECIPE), (f"/recipes/{RECIPE}", "Adjustment limits"),
                       (f"/tools/{TOOL}", "Recent runs"), ("/fragments/overview", "tools on hold")]:
        r = client.get(path)
        assert r.status_code == 200 and text in r.text, path
    assert "Accounts</a>" not in client.get("/").text        # not an administrator
    r = client.get("/accounts")
    assert r.status_code in (200, 303)
    sign_in(client, "admin-1")
    assert "Accounts</a>" in client.get("/").text
    assert "Recent refusals" in client.get("/accounts").text


def test_forms_act_and_report_errors(tmp_path):
    app, client = make(tmp_path)
    commission(client, app)
    with app.state.runner.locked() as site:
        hold = site.holds.place(TOOL, reason="probe check", placed_by="fdc")

    csrf = sign_in(client, "approver-1")
    assert "Propose a change" not in client.get("/changes").text   # may not propose
    page = client.get("/").text
    assert "probe check" in page and f"Release {hold.hold_id}" not in page   # no right

    csrf = sign_in(client, "technician-1")
    assert f"Release {hold.hold_id}" in client.get("/").text
    r = client.post(f"/ui/holds/{hold.hold_id}/release",
                    data={"csrf": "wrong", "note": "fixed"})
    assert r.status_code == 403
    r = client.post(f"/ui/holds/{hold.hold_id}/release", data={"csrf": csrf, "note": "fixed"},
                    headers={"referer": "/"})
    assert r.status_code == 200 and "released" in r.text and "No tool is on hold" in r.text

    csrf = sign_in(client, "eng-1")
    r = client.post("/ui/changes", data={"csrf": csrf, "target_kind": "recipe",
                                         "target_id": f"{RECIPE}@2", "summary": "try v2"})
    assert r.status_code == 200 and "Proposed CHG-" in r.text
    # a rule error comes back as a message on the page, not a crash
    r = client.post(f"/ui/recipes/{RECIPE}/release",
                    data={"csrf": csrf, "version": "2", "change_id": "CHG-000001"},
                    headers={"referer": f"/recipes/{RECIPE}"})
    assert r.status_code == 200 and 'class="flash error"' in r.text
