"""Shared set-up for the service tests: a simulated site with staff accounts."""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi.testclient import TestClient

from mfg_access import USER_ACCESS_KIND
from mfg_service import AuthConfig, Dispatch, ServiceConfig, build

TOOL = "SIM-TOOL-01"
RECIPE = "PROC-A"
SECRET = "s" * 40
STAFF = {"eng-1": ("process_engineer", "process_control_engineer", "equipment_engineer"),
         "approver-1": ("change_approver",),
         "technician-1": ("technician",),
         "quality-1": ("quality_engineer",),
         "feed-1": ("facility_feed",),
         "line-1": ("line_feed",)}


class Clock:
    def __init__(self):
        self.now = datetime(2027, 1, 1, tzinfo=timezone.utc)

    def __call__(self):
        return self.now


def config(folder, *, auth: AuthConfig | None = None, dispatch=True, **kw) -> ServiceConfig:
    args = dict(site_folder=folder, equipment="sim", sim_seed=3,
                sim_options={"drift_std": 0.05, "noise_level": 0.05}, tick_seconds=1.0,
                dispatch=(Dispatch(TOOL, RECIPE, 0.0),) if dispatch else (),
                auth=auth or AuthConfig(mode="dev"), host="127.0.0.1",
                secure_cookies=False, session_secret=SECRET)
    args.update(kw)
    return ServiceConfig(**args)


def staff(site) -> None:
    site.access.bootstrap({"admin-1": "Admin One", "admin-2": "Admin Two"})
    for uid, roles in STAFF.items():
        c = site.propose_change("admin-1", target_kind=USER_ACCESS_KIND, target_id=uid,
                                summary=f"account for {uid}")
        site.approve_change("admin-2", c.change_id)
        site.change_account("admin-1", c.change_id, display_name=uid, roles=roles)


def make(folder, **kw):
    """App and client on a fresh site with staff accounts (scheduler not started)."""
    app = build(config(folder, **kw), run_loop=False)
    with app.state.runner.locked() as site:
        if not site.access.users():
            staff(site)
    return app, TestClient(app)


def sign_in(client: TestClient, uid: str) -> str:
    """Sign in through the developer page; return the session's CSRF token."""
    client.cookies.clear()
    r = client.post("/dev-login", data={"user_id": uid}, follow_redirects=False)
    assert r.status_code == 303, r.text
    return client.get("/api/v1/me").json()["csrf"]


def post(client, path, csrf, json=None):
    return client.post(path, json=json or {}, headers={"X-CSRF-Token": csrf})


def commission(client, app):
    """Draft, release and limit the recipe, and allow automatic control, through the API."""
    with app.state.runner.locked() as site:
        sim_tool = site.tools[TOOL]
        setpoints = {p.name: (p.lower + p.upper) / 2 for p in sim_tool.parameters
                     if p.kind.value == "setpoint"}
        sensors = [p.name for p in sim_tool.parameters if p.kind.value == "sensor"]
    eng = sign_in(client, "eng-1")
    r = post(client, f"/api/v1/recipes/{RECIPE}/drafts", eng,
             {"tool_type": sim_tool.tool_type, "setpoints": setpoints, "collection": sensors})
    assert r.status_code == 201, r.text
    ids = {}
    for kind, target in [("recipe", f"{RECIPE}@1"), ("adjustment_limits", RECIPE),
                         ("standing_approval", "adjustment:control")]:
        eng = sign_in(client, "eng-1")
        r = post(client, "/api/v1/changes", eng,
                 {"target_kind": kind, "target_id": target, "summary": f"{kind} for test"})
        assert r.status_code == 201, r.text
        ids[kind] = r.json()["change_id"]
        appr = sign_in(client, "approver-1")
        assert post(client, f"/api/v1/changes/{ids[kind]}/approve", appr,
                    {"note": "ok"}).status_code == 200
    eng = sign_in(client, "eng-1")
    assert post(client, f"/api/v1/recipes/{RECIPE}/release", eng,
                {"version": 1, "change_id": ids["recipe"]}).status_code == 200
    assert post(client, f"/api/v1/recipes/{RECIPE}/adjustment-limits", eng,
                {"change_id": ids["adjustment_limits"],
                 "max_offset": {k: 2.0 for k in setpoints}}).status_code == 200
    assert post(client, f"/api/v1/changes/{ids['standing_approval']}/apply",
                eng).status_code == 200
    return setpoints, eng
