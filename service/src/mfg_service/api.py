"""JSON API, version 1. Every route maps onto one runtime call."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from mfg_contracts import ChangeStatus, Severity
from r2r_control.online import ControllerConfig

from . import views

router = APIRouter(prefix="/api/v1")


def actor(request: Request) -> str:
    return request.app.state.user_id(request)


def runner(request: Request):
    return request.app.state.runner


# ----- request bodies -----

class ProposeBody(BaseModel):
    target_kind: str
    target_id: str
    summary: str


class NoteBody(BaseModel):
    note: str = ""


class DraftBody(BaseModel):
    tool_type: str
    setpoints: dict[str, float]
    context: dict[str, str] = Field(default_factory=dict)
    collection: list[str] = Field(default_factory=list)


class ReleaseBody(BaseModel):
    version: int
    change_id: str


class ChangeIdBody(BaseModel):
    change_id: str


class LimitsBody(BaseModel):
    change_id: str
    max_offset: dict[str, float]


class ControlLimitsBody(BaseModel):
    change_id: str
    parameter: str
    center: float
    sigma: float | None = None          # follows from center on a test_fail_share chart
    source: str = "measurement"
    window_minutes: int | None = None
    tool_id: str | None = None
    recipe_id: str | None = None
    lsl: float | None = None
    usl: float | None = None
    rules: list[str] | None = None


class RefitBody(BaseModel):
    runs: int = Field(ge=20)
    change_id: str


class ControllerBody(BaseModel):
    tool_id: str
    recipe_id: str
    targets: dict[str, float]
    gain: dict[str, dict[str, float]]
    ff_gain: dict[str, dict[str, float]] = Field(default_factory=dict)
    process_noise: float = 0.1
    meas_noise: float = 0.1
    mpc_Q: float = 1.0
    mpc_R: float = 0.01
    move_limit: float | None = None
    horizon: int = 1
    output_sources: dict[str, str] = Field(default_factory=dict)   # output -> test_value


class AccountBody(BaseModel):
    display_name: str | None = None
    roles: list[str] | None = None
    active: bool | None = None


# ----- reading -----

@router.get("/me")
def me(request: Request, uid: str = Depends(actor)) -> dict[str, Any]:
    """The signed-in user. For a browser session it includes the CSRF token
    that scripts must send as ``X-CSRF-Token`` on changes."""
    with runner(request).locked() as site:
        out = views.me(site, uid)
    if request.session.get("user") == uid:
        out["csrf"] = request.session.get("csrf")
    return out


@router.get("/status")
def status(request: Request, uid: str = Depends(actor)) -> dict[str, Any]:
    r = runner(request)
    with r.locked() as site:
        return views.status(site, r.health)


@router.get("/holds")
def holds(request: Request, active: bool = True, uid: str = Depends(actor)):
    with runner(request).locked() as site:
        found = site.holds.active() if active else site.holds.all()
        return [h.to_dict() for h in found]


@router.get("/alarms")
def alarms(request: Request, limit: int = 100, severity: Severity | None = None,
           uid: str = Depends(actor)):
    with runner(request).locked() as site:
        return [a.to_dict() for a in views.recent_alarms(site, limit, severity)]


@router.get("/tickets")
def tickets(request: Request, uid: str = Depends(actor)):
    with runner(request).locked() as site:
        return {"backlog": [t.to_dict() for t in site.tickets.backlog()],
                "ageing": site.tickets.ageing()}


@router.get("/changes")
def changes(request: Request, status: ChangeStatus | None = None, limit: int = 200,
            uid: str = Depends(actor)):
    with runner(request).locked() as site:
        return [c.to_dict() for c in site.changes.all(status, newest_first=True, limit=limit)]


@router.get("/changes/{change_id}")
def change(request: Request, change_id: str, uid: str = Depends(actor)):
    with runner(request).locked() as site:
        return [c.to_dict() for c in site.changes.history(change_id)]


@router.get("/runs")
def runs(request: Request, tool: str | None = None, limit: int = 50,
         uid: str = Depends(actor)):
    with runner(request).locked() as site:
        return views.runs(site, tool, limit)


@router.get("/recipes")
def recipes(request: Request, uid: str = Depends(actor)):
    with runner(request).locked() as site:
        return views.recipes(site)


@router.get("/recipes/{recipe_id}")
def recipe(request: Request, recipe_id: str, uid: str = Depends(actor)):
    with runner(request).locked() as site:
        return views.recipe(site, recipe_id)


@router.get("/tools/{tool_id}")
def tool(request: Request, tool_id: str, uid: str = Depends(actor)):
    with runner(request).locked() as site:
        return views.tool(site, tool_id)


@router.get("/charts")
def charts(request: Request, uid: str = Depends(actor)):
    with runner(request).locked() as site:
        return [views.chart(site, c.chart_id) for c in site.spc.charts()]


@router.get("/charts/{chart_id}")
def chart(request: Request, chart_id: str, uid: str = Depends(actor)):
    with runner(request).locked() as site:
        return views.chart(site, chart_id)


@router.get("/accounts")
def accounts(request: Request, uid: str = Depends(actor)):
    with runner(request).locked() as site:
        site.access.check(uid, "propose:user_access", "accounts")
        return [a.to_dict() for a in site.access.users()]


# ----- acting -----

@router.post("/changes", status_code=201)
def propose(request: Request, body: ProposeBody, uid: str = Depends(actor)):
    with runner(request).locked() as site:
        return site.propose_change(uid, target_kind=body.target_kind, target_id=body.target_id,
                                   summary=body.summary).to_dict()


@router.post("/changes/{change_id}/approve")
def approve(request: Request, change_id: str, body: NoteBody, uid: str = Depends(actor)):
    with runner(request).locked() as site:
        return site.approve_change(uid, change_id, body.note).to_dict()


@router.post("/changes/{change_id}/reject")
def reject(request: Request, change_id: str, body: NoteBody, uid: str = Depends(actor)):
    with runner(request).locked() as site:
        return site.reject_change(uid, change_id, body.note).to_dict()


@router.post("/changes/{change_id}/apply")
def apply(request: Request, change_id: str, uid: str = Depends(actor)):
    with runner(request).locked() as site:
        return site.apply_change(uid, change_id).to_dict()


@router.post("/changes/{change_id}/roll-back")
def roll_back(request: Request, change_id: str, body: NoteBody, uid: str = Depends(actor)):
    with runner(request).locked() as site:
        return site.roll_back_change(uid, change_id, body.note).to_dict()


@router.post("/recipes/{recipe_id}/drafts", status_code=201)
def draft(request: Request, recipe_id: str, body: DraftBody, uid: str = Depends(actor)):
    with runner(request).locked() as site:
        return site.draft_recipe(uid, recipe_id=recipe_id, tool_type=body.tool_type,
                                 setpoints=body.setpoints, context=body.context,
                                 collection=body.collection).to_dict()


@router.post("/recipes/{recipe_id}/release")
def release(request: Request, recipe_id: str, body: ReleaseBody, uid: str = Depends(actor)):
    with runner(request).locked() as site:
        return site.release_recipe(uid, recipe_id, body.version, body.change_id).to_dict()


@router.post("/recipes/{recipe_id}/rollback")
def rollback(request: Request, recipe_id: str, body: ChangeIdBody, uid: str = Depends(actor)):
    with runner(request).locked() as site:
        return site.rollback_recipe(uid, recipe_id, body.change_id).to_dict()


@router.post("/recipes/{recipe_id}/retire")
def retire(request: Request, recipe_id: str, body: ChangeIdBody, uid: str = Depends(actor)):
    with runner(request).locked() as site:
        return site.retire_recipe(uid, recipe_id, body.change_id).to_dict()


@router.post("/recipes/{recipe_id}/adjustment-limits")
def adjustment_limits(request: Request, recipe_id: str, body: LimitsBody,
                      uid: str = Depends(actor)):
    with runner(request).locked() as site:
        return site.set_adjustment_limits(uid, recipe_id, body.max_offset,
                                          body.change_id).to_dict()


@router.post("/control-limits")
def control_limits(request: Request, body: ControlLimitsBody, uid: str = Depends(actor)):
    extra = body.model_dump(exclude={"change_id"}, exclude_none=True)
    with runner(request).locked() as site:
        return site.set_control_limits(uid, body.change_id, **extra).to_dict()


@router.post("/fdc/{tool_id}/{recipe_id}/fit")
def fit_fdc(request: Request, tool_id: str, recipe_id: str, body: ChangeIdBody,
            uid: str = Depends(actor)):
    with runner(request).locked() as site:
        model = site.fit_fdc(uid, tool_id, recipe_id, body.change_id)
        return {"tool_id": tool_id, "recipe_id": recipe_id, "baseline_runs": model.n_train,
                "features": list(model.features), "uses_spe": model.uses_spe}


@router.get("/fdc/{tool_id}/{recipe_id}/refit-target")
def refit_target(request: Request, tool_id: str, recipe_id: str, runs: int = 100,
                 uid: str = Depends(actor)):
    """The ``fdc_model`` change target for a refit from the most recent runs."""
    with runner(request).locked() as site:
        return {"target_kind": "fdc_model",
                "target_id": site.refit_target(tool_id, recipe_id, runs)}


@router.post("/fdc/{tool_id}/{recipe_id}/refit")
def refit_fdc(request: Request, tool_id: str, recipe_id: str, body: RefitBody,
              uid: str = Depends(actor)):
    with runner(request).locked() as site:
        model = site.refit_fdc(uid, tool_id, recipe_id, body.runs, body.change_id)
        return {"tool_id": tool_id, "recipe_id": recipe_id, "baseline_runs": model.n_train,
                "features": list(model.features), "uses_spe": model.uses_spe}


@router.post("/controllers", status_code=201)
def attach(request: Request, body: ControllerBody, uid: str = Depends(actor)):
    cfg = ControllerConfig(**body.model_dump(exclude={"tool_id", "recipe_id"}))
    with runner(request).locked() as site:
        site.attach_controller(uid, body.tool_id, body.recipe_id, cfg)
        return views.tool(site, body.tool_id)


@router.delete("/controllers/{tool_id}/{recipe_id}")
def detach(request: Request, tool_id: str, recipe_id: str, uid: str = Depends(actor)):
    with runner(request).locked() as site:
        site.detach_controller(uid, tool_id, recipe_id)
        return views.tool(site, tool_id)


@router.post("/holds/{hold_id}/release")
def release_hold(request: Request, hold_id: str, body: NoteBody, uid: str = Depends(actor)):
    with runner(request).locked() as site:
        return site.release_hold(uid, hold_id, note=body.note).to_dict()


@router.post("/accounts/{change_id}")
def change_account(request: Request, change_id: str, body: AccountBody,
                   uid: str = Depends(actor)):
    with runner(request).locked() as site:
        return site.change_account(uid, change_id, display_name=body.display_name,
                                   roles=body.roles, active=body.active).to_dict()
