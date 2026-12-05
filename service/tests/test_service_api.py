"""The service in developer mode: API, permissions, CSRF, scheduler, restart, lock."""

import pytest

from mfg_contracts import AccessDenied, JsonlLog
from mfg_runtime import SiteLocked
from mfg_service import AuthConfig, ConfigError, load
from service_helpers import RECIPE, SECRET, TOOL, commission, config, make, post, sign_in


def controller_body(app, setpoints):
    with app.state.runner.locked() as site:
        sim = site.equipment[TOOL].line.tool.plant
    return {"tool_id": TOOL, "recipe_id": RECIPE,
            "targets": dict(zip(sim.outputs, map(float, sim.nominal))),
            "gain": {o: {s: float(sim.gain[i, j]) for j, s in enumerate(sim.setpoints)}
                     for i, o in enumerate(sim.outputs)}}


def test_configuration_checks(tmp_path):
    assert config(tmp_path).check() == []
    bad = config(tmp_path, host="0.0.0.0")
    assert any("only allowed with server.host" in p for p in bad.check())
    oidc = config(tmp_path, auth=AuthConfig(mode="oidc", issuer="http://idp", client_id="c",
                                            redirect_url="https://x/cb"))
    problems = oidc.check()
    assert any("https" in p for p in problems)
    assert any("MFG_OIDC_CLIENT_SECRET" in p for p in problems)
    no_secret = config(tmp_path)
    object.__setattr__(no_secret, "session_secret", "short")
    assert any("MFG_SESSION_SECRET" in p for p in no_secret.check())


def test_config_file_and_environment(tmp_path):
    (tmp_path / "site.toml").write_text(
        '[site]\nfolder = "data"\n[equipment]\nkind = "sim"\nseed = 4\ndrift_std = 0.1\n'
        '[loop]\ntick_seconds = 5\n[[loop.dispatch]]\ntool = "T"\nrecipe = "R"\n'
        '[auth]\nmode = "oidc"\nissuer = "https://idp.example/"\nclient_id = "site"\n'
        'redirect_url = "https://site.example/auth/callback"\n', encoding="utf-8")
    cfg = load(tmp_path / "site.toml", env={"MFG_SESSION_SECRET": SECRET,
                                            "MFG_OIDC_CLIENT_SECRET": "cs"})
    assert cfg.site_folder == (tmp_path / "data").resolve()
    assert cfg.sim_seed == 4 and cfg.sim_options == {"drift_std": 0.1}
    assert cfg.dispatch[0].tool == "T" and cfg.auth.issuer == "https://idp.example"
    assert cfg.auth.client_secret == "cs" and cfg.check() == []
    (tmp_path / "secret.txt").write_text(SECRET + "\n", encoding="utf-8")
    from_file = load(tmp_path / "site.toml",
                     env={"MFG_SESSION_SECRET_FILE": str(tmp_path / "secret.txt")})
    assert from_file.session_secret == SECRET
    (tmp_path / "bad.toml").write_text("[equipment]\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="site.folder"):
        load(tmp_path / "bad.toml", env={})


def test_signed_out_requests_are_refused(tmp_path):
    app, client = make(tmp_path)
    assert client.get("/api/v1/status").status_code == 401
    r = client.get("/", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/login"
    assert client.get("/login", follow_redirects=False).headers["location"] == "/dev-login"
    assert client.get("/healthz").json()["ok"] is True       # no sign-in needed
    r = client.post("/dev-login", data={"user_id": "nobody"}, follow_redirects=False)
    assert client.get("/api/v1/me").status_code == 401


def test_permissions_csrf_and_refusals_through_the_api(tmp_path):
    app, client = make(tmp_path)
    eng = sign_in(client, "eng-1")
    r = post(client, "/api/v1/changes", eng,
             {"target_kind": "recipe", "target_id": f"{RECIPE}@1", "summary": "release v1"})
    change_id = r.json()["change_id"]
    # no CSRF token: refused before anything happens
    r = client.post("/api/v1/changes", json={"target_kind": "recipe", "target_id": "X@1",
                                              "summary": "s"})
    assert r.status_code == 403 and r.json()["error"] == "csrf"
    # engineers and technicians lack approval rights; an approver has them
    assert post(client, f"/api/v1/changes/{change_id}/approve", eng).status_code == 403
    tech = sign_in(client, "technician-1")
    r = post(client, f"/api/v1/changes/{change_id}/approve", tech)
    assert r.status_code == 403 and "lacks 'approve:recipe'" in r.json()["detail"]
    appr = sign_in(client, "approver-1")
    assert post(client, f"/api/v1/changes/{change_id}/approve", appr).status_code == 200
    # rule errors are 409, unknown things 404
    r = post(client, f"/api/v1/recipes/{RECIPE}/release", appr,
             {"version": 1, "change_id": change_id})
    assert r.status_code == 403
    eng = sign_in(client, "eng-1")
    r = post(client, f"/api/v1/recipes/{RECIPE}/release", eng,
             {"version": 1, "change_id": change_id})
    assert r.status_code == 404 and "no recipe" in r.json()["detail"]
    assert client.get("/api/v1/changes/CHG-999999").status_code == 404
    with app.state.runner.locked() as site:
        denied = site.store.log("access").find(AccessDenied)
    assert [(d.actor, d.action) for d in denied] == [
        ("eng-1", "approve:recipe"), ("technician-1", "approve:recipe"),
        ("approver-1", "apply:recipe")]
    # accounts are for administrators only
    assert client.get("/api/v1/accounts").status_code == 403


def test_scheduler_runs_the_line_and_skips_a_held_tool(tmp_path):
    app, client = make(tmp_path)
    setpoints, eng = commission(client, app)
    r = post(client, "/api/v1/controllers", eng, controller_body(app, setpoints))
    assert r.status_code == 201 and r.json()["controllers"][0]["recipe_id"] == RECIPE
    runner = app.state.runner
    for _ in range(25):
        runner.step()
    status = client.get("/api/v1/status").json()
    assert status["loop"]["dispatched"] == 25 and status["loop"]["errors"] == 0
    runs = client.get(f"/api/v1/runs?tool={TOOL}&limit=5").json()
    assert len(runs) == 5 and all(r["adjustment_id"] for r in runs)
    tool = client.get(f"/api/v1/tools/{TOOL}").json()
    assert tool["controllers"][0]["observed_runs"] >= 20
    assert set(tool["controllers"][0]["outputs"].values()) == {"measurement"}
    page = client.get(f"/tools/{TOOL}").text
    assert "Learns from:" in page and "(measurement)" in page
    bad = dict(controller_body(app, setpoints), output_sources={"nothing": "test_value"})
    r = post(client, "/api/v1/controllers", eng, bad)
    assert r.status_code == 409 and "without a target" in r.json()["detail"]

    # put the tool on hold by hand, as an alarm would
    with runner.locked() as site:
        hold = site.holds.place(TOOL, reason="test hold", placed_by="spc")
    runner.step()
    assert runner.health.skipped_on_hold == 1
    assert client.get("/api/v1/holds").json()[0]["hold_id"] == hold.hold_id
    tech = sign_in(client, "technician-1")
    r = post(client, f"/api/v1/holds/{hold.hold_id}/release", tech, {"note": "checked"})
    assert r.status_code == 200 and r.json()["released_by"] == "technician-1"
    runner.step()
    assert runner.health.dispatched == 26


def test_restart_reattaches_controllers_and_continues_run_numbers(tmp_path):
    app, client = make(tmp_path)
    setpoints, eng = commission(client, app)
    post(client, "/api/v1/controllers", eng, controller_body(app, setpoints))
    for _ in range(10):
        app.state.runner.step()
    with pytest.raises(SiteLocked):
        make(tmp_path)                                    # one process per site folder
    app.state.runner.close()

    app2, client2 = make(tmp_path)
    runner = app2.state.runner
    with runner.locked() as site:
        assert (TOOL, RECIPE) in site.controllers
    for _ in range(5):
        runner.step()
    sign_in(client2, "eng-1")
    status = client2.get("/api/v1/status").json()
    assert status["held_records"] == 0 and status["loop"]["errors"] == 0
    with runner.locked() as site:
        runs = site.collection.runs(tool_id=TOOL)
        # 10 before the restart (the last collected on shutdown), then 5 more of
        # which the newest is still on its way from the tool
        assert len(runs) == 14 and len({r.run_id for r in runs}) == 14
        assert runs[-1].run_id.endswith("R000014")
        assert not [a for a in site.alarms() if a.alarm_id.startswith("RT-")]


def test_control_limits_and_charts(tmp_path):
    app, client = make(tmp_path)
    setpoints, eng = commission(client, app)
    for _ in range(5):
        app.state.runner.step()
    eng = sign_in(client, "eng-1")
    r = post(client, "/api/v1/changes", eng, {"target_kind": "control_limits",
                                               "target_id": "Y0", "summary": "chart y0"})
    cid = r.json()["change_id"]
    post(client, f"/api/v1/changes/{cid}/approve", sign_in(client, "approver-1"))
    eng = sign_in(client, "eng-1")
    r = post(client, "/api/v1/control-limits", eng,
             {"change_id": cid, "parameter": "y0", "center": 10.0, "sigma": 0.5,
              "tool_id": TOOL, "rules": ["beyond_3s"]})
    assert r.status_code == 200, r.text
    chart = client.get("/api/v1/charts/Y0").json()
    assert chart["limits"]["sigma"] == 0.5 and len(chart["points"]) >= 3


def test_backup_command_copies_a_running_site(tmp_path, monkeypatch):
    from mfg_contracts import Run, SqliteStore
    from mfg_service.cli import main
    app, client = make(tmp_path / "site")
    commission(client, app)
    for _ in range(5):
        app.state.runner.step()
    (tmp_path / "site.toml").write_text('[site]\nfolder = "site"\n[auth]\nmode = "dev"\n',
                                        encoding="utf-8")
    monkeypatch.setenv("MFG_SESSION_SECRET", SECRET)
    assert main(["backup", "--config", str(tmp_path / "site.toml"),
                 "--to", str(tmp_path / "copy.db")]) == 0          # while the site is open
    copy = SqliteStore(tmp_path / "copy.db")
    assert copy.log("collection").count(Run) == 4
    copy.close()
    app.state.runner.close()


def test_migrate_storage_command(tmp_path, monkeypatch, capsys):
    from mfg_contracts import JsonlLog, Lot
    from mfg_service.cli import main
    from datetime import datetime, timezone
    JsonlLog(tmp_path / "site" / "collection.jsonl").append(
        Lot(lot_id="L1", product_id="P", created_at=datetime(2026, 1, 1, tzinfo=timezone.utc)))
    (tmp_path / "site.toml").write_text('[site]\nfolder = "site"\n[auth]\nmode = "dev"\n',
                                        encoding="utf-8")
    monkeypatch.setenv("MFG_SESSION_SECRET", SECRET)
    assert main(["migrate-storage", "--config", str(tmp_path / "site.toml")]) == 0
    assert "collection: 1 records" in capsys.readouterr().out
    assert (tmp_path / "site" / "site.db").exists()


def test_anomaly_refit_through_the_api(tmp_path):
    app, client = make(tmp_path)
    setpoints, eng = commission(client, app)
    for _ in range(30):
        app.state.runner.step()
    eng = sign_in(client, "eng-1")
    r = client.get(f"/api/v1/fdc/{TOOL}/{RECIPE}/refit-target?runs=25")
    assert r.status_code == 200
    target = r.json()["target_id"]
    assert target.startswith(f"{TOOL}|{RECIPE}|last:25:")
    cid = post(client, "/api/v1/changes", eng, {"target_kind": "fdc_model", "target_id": target,
                                                 "summary": "refit from recent runs"}).json()[
        "change_id"]
    post(client, f"/api/v1/changes/{cid}/approve", sign_in(client, "approver-1"))
    eng = sign_in(client, "eng-1")
    r = post(client, f"/api/v1/fdc/{TOOL}/{RECIPE}/refit", eng, {"runs": 25, "change_id": cid})
    assert r.status_code == 200 and r.json()["baseline_runs"] == 25
    assert post(client, f"/api/v1/fdc/{TOOL}/{RECIPE}/refit", eng,
                {"runs": 5, "change_id": cid}).status_code == 422
    model = client.get(f"/api/v1/tools/{TOOL}").json()["anomaly_models"][0]
    assert model["fitted"] is True
