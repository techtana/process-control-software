"""The operator screen: server-rendered pages and the forms behind them.

Daily operations (holds, alarms, tickets, deciding changes, releasing and
rolling back recipes, accounts) have forms here. Engineering set-up
(drafting recipes, limits, anomaly models, controllers) uses the API.
"""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from mfg_contracts import ChangeStatus, Severity

from . import views

router = APIRouter(include_in_schema=False)


def _render(request: Request, name: str, uid: str, site, **ctx) -> HTMLResponse:
    app = request.app
    flash = request.session.pop("flash", None)
    return app.state.templates.TemplateResponse(request, name, {
        "config": app.state.config, "me": views.me(site, uid),
        "can": lambda perm: views.can(site, uid, perm), "csrf": request.session.get("csrf"),
        "flash": flash, **ctx})


def _page(request: Request, name: str, build):
    uid = request.app.state.user_id(request)
    with request.app.state.runner.locked() as site:
        return _render(request, name, uid, site, **build(site, uid))


async def _act(request: Request, action, done: str, back: str | None = None):
    """Run a form action as the signed-in user and redirect with a message."""
    form = await request.form()
    request.state.form_csrf = str(form.get("csrf", ""))
    uid = request.app.state.user_id(request)
    with request.app.state.runner.locked() as site:
        result = action(site, uid, form)
    request.session["flash"] = ("ok", done.format(result=result))
    return RedirectResponse(back or request.headers.get("referer") or "/", 303)


# ----- pages -----

def _overview(site, uid):
    return {"status": site.status(),
            "holds": site.holds.active(),
            "alarms": [a for a in views.recent_alarms(site, 30)
                       if a.severity is not Severity.INFO][:15],
            "backlog": site.tickets.backlog()[:15], "ageing": site.tickets.ageing(),
            "pending": site.changes.pending(), "tools": sorted(site.tools)}


@router.get("/")
def overview(request: Request):
    return _page(request, "overview.html", _overview)


@router.get("/fragments/overview")
def overview_fragment(request: Request):
    return _page(request, "_overview_body.html", _overview)


@router.get("/changes")
def changes(request: Request):
    return _page(request, "changes.html", lambda site, uid: {
        "pending": site.changes.pending(),
        "recent": [c for c in site.changes.all(newest_first=True, automatic=False, limit=60)
                   if c.status is not ChangeStatus.PROPOSED][:50],
        "kinds": [k for k in views.CHANGE_KINDS if site.access.has(uid, f"propose:{k}")]})


@router.get("/changes/{change_id}")
def change(request: Request, change_id: str):
    return _page(request, "change.html", lambda site, uid: {
        "history": site.changes.history(change_id), "change": site.changes.get(change_id)})


@router.get("/recipes")
def recipes(request: Request):
    return _page(request, "recipes.html", lambda site, uid: {"recipes": views.recipes(site)})


@router.get("/recipes/{recipe_id}")
def recipe(request: Request, recipe_id: str):
    return _page(request, "recipe.html", lambda site, uid: {"r": views.recipe(site, recipe_id)})


@router.get("/tools/{tool_id}")
def tool(request: Request, tool_id: str):
    def build(site, uid):
        t = views.tool(site, tool_id)
        charts = []
        for chart_id in t["charts"]:
            c = views.chart(site, chart_id)
            lim = c["limits"]
            fail_share = lim["source"] == "test_fail_share"
            kind = {"measurement": "measurement",
                    "test_value": "station test value, first attempts",
                    "test_fail_share": f"share failing, per {lim['window_minutes']} min"
                    }[lim["source"]]
            charts.append({"id": chart_id, "parameter": lim["parameter"], "kind": kind,
                           "svg": views.chart_svg(c["points"], lim["center"], lim["sigma"],
                                                  lim["lsl"], lim["usl"],
                                                  detail=c["detail"] if fail_share else None),
                           "n": len(c["points"]), "late": c["late_results"]})
        return {"t": t, "charts": charts, "runs": views.runs(site, tool_id, 20)}
    return _page(request, "tool.html", build)


@router.get("/accounts")
def accounts(request: Request):
    def build(site, uid):
        site.access.check(uid, "propose:user_access", "accounts")
        return {"accounts": site.access.users(), "roles": sorted(site.access.policy.roles),
                "pending": site.changes.all(ChangeStatus.APPROVED, target_kind="user_access"),
                "denials": site.access.recent_denials(30)}
    return _page(request, "accounts.html", build)


# ----- forms -----

@router.post("/ui/changes")
async def propose(request: Request):
    return await _act(request, lambda site, uid, f: site.propose_change(
        uid, target_kind=str(f["target_kind"]), target_id=str(f["target_id"]).strip(),
        summary=str(f["summary"])).change_id, "Proposed {result}.", "/changes")


@router.post("/ui/changes/{change_id}/approve")
async def approve(request: Request, change_id: str):
    return await _act(request, lambda site, uid, f: site.approve_change(
        uid, change_id, str(f.get("note", ""))).change_id, "Approved {result}.")


@router.post("/ui/changes/{change_id}/reject")
async def reject(request: Request, change_id: str):
    return await _act(request, lambda site, uid, f: site.reject_change(
        uid, change_id, str(f.get("note", ""))).change_id, "Rejected {result}.")


@router.post("/ui/changes/{change_id}/apply")
async def apply(request: Request, change_id: str):
    return await _act(request, lambda site, uid, f: site.apply_change(
        uid, change_id).change_id, "{result} is now in force.")


@router.post("/ui/changes/{change_id}/roll-back")
async def roll_back(request: Request, change_id: str):
    return await _act(request, lambda site, uid, f: site.roll_back_change(
        uid, change_id, str(f.get("note", ""))).change_id, "{result} rolled back.")


@router.post("/ui/holds/{hold_id}/release")
async def release_hold(request: Request, hold_id: str):
    return await _act(request, lambda site, uid, f: site.release_hold(
        uid, hold_id, note=str(f.get("note", ""))).hold_id, "{result} released.")


@router.post("/ui/recipes/{recipe_id}/release")
async def release(request: Request, recipe_id: str):
    return await _act(request, lambda site, uid, f: site.release_recipe(
        uid, recipe_id, int(f["version"]), str(f["change_id"]).strip()).ref,
        "{result} released.")


@router.post("/ui/recipes/{recipe_id}/rollback")
async def rollback(request: Request, recipe_id: str):
    return await _act(request, lambda site, uid, f: site.rollback_recipe(
        uid, recipe_id, str(f["change_id"]).strip()).ref, "Rolled back to {result}.")


@router.post("/ui/accounts/{change_id}")
async def account(request: Request, change_id: str):
    def action(site, uid, f):
        roles = f.getlist("roles")
        active = {"yes": True, "no": False}.get(str(f.get("active", "")))
        name = str(f.get("display_name", "")).strip() or None
        return site.change_account(uid, change_id, display_name=name,
                                   roles=roles or None, active=active).user_id
    return await _act(request, action, "Account {result} updated.", "/accounts")


# ----- tickets -----

@router.get("/tickets")
def tickets(request: Request):
    return _page(request, "tickets.html", lambda site, uid: {
        "backlog": site.tickets.backlog(), "ageing": site.tickets.ageing(),
        "assets": sorted(site.tools)})


@router.post("/ui/tickets")
async def open_ticket(request: Request):
    return await _act(request, lambda site, uid, f: site.open_ticket(
        uid, title=str(f["title"]), asset_id=str(f["asset_id"]).strip(),
        priority=int(f["priority"])).ticket_id, "Opened {result}.", "/tickets")


@router.post("/ui/tickets/{ticket_id}/start")
async def start_ticket(request: Request, ticket_id: str):
    return await _act(request, lambda site, uid, f: site.start_ticket(uid, ticket_id).ticket_id,
                      "{result} started.", "/tickets")


@router.post("/ui/tickets/{ticket_id}/close")
async def close_ticket(request: Request, ticket_id: str):
    return await _act(request, lambda site, uid, f: site.close_ticket(
        uid, ticket_id, resolution=str(f.get("resolution", "")),
        cancelled=f.get("cancelled") == "yes").ticket_id, "{result} closed.", "/tickets")


# ----- quality -----

@router.get("/quality")
def quality(request: Request, lot: str = ""):
    def build(site, uid):
        found, error = None, None
        if lot.strip():
            try:
                found = views.lot(site, lot.strip())
            except Exception as exc:              # noqa: BLE001 - shown on the page
                error = str(exc)
        spec_charts = [c.chart_id for c in site.spc.charts() if c.source == "measurement"
                       and (c.lsl is not None or c.usl is not None)]
        return {"lot_id": lot.strip(), "found": found, "error": error,
                "spec_charts": spec_charts,
                "complaints": site.complaints(20), "suppliers": views.supplier_scores(site)}
    return _page(request, "quality.html", build)


@router.get("/quality/complaints/{complaint_id}")
def complaint(request: Request, complaint_id: str):
    return _page(request, "complaint.html",
                 lambda site, uid: {"r": views.investigation(site, complaint_id)})


@router.post("/ui/quality/lots/{lot_id}/release")
async def release_lot(request: Request, lot_id: str):
    return await _act(request, lambda site, uid, f: site.release_lot(uid, lot_id).decision.value,
                      "Lot decision: {result}.", f"/quality?lot={lot_id}")


@router.post("/ui/quality/complaints")
async def record_complaint(request: Request):
    from datetime import datetime, timezone
    from mfg_contracts import Complaint

    def action(site, uid, f):
        lots = tuple(x for x in str(f["lot_ids"]).replace(",", " ").split() if x)
        c = Complaint(complaint_id=str(f["complaint_id"]).strip(),
                      customer_id=str(f["customer_id"]).strip(),
                      product_id=str(f["product_id"]).strip(), lot_ids=lots,
                      description=str(f["description"]), received_at=datetime.now(timezone.utc))
        return site.record_complaint(uid, c).complaint_id
    return await _act(request, action, "Recorded complaint {result}.", "/quality")
