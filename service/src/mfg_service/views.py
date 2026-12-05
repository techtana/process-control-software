"""Read-only views of the site, shared by the API and the screens. Plain dicts."""

from __future__ import annotations

from mfg_contracts import Severity
from mfg_runtime import Site, SiteError

PERMISSIONS = ("draft_recipe", "release_hold", "attach_controller")
CHANGE_KINDS = ("recipe", "adjustment_limits", "control_limits", "fdc_model",
                "standing_approval", "procedure", "user_access")


def me(site: Site, uid: str) -> dict:
    acct = site.access.user(uid)
    perms = site.access.policy.permissions(acct.roles) if acct else frozenset()
    return {"user_id": uid, "display_name": acct.display_name if acct else uid,
            "roles": list(acct.roles) if acct else [], "permissions": sorted(perms)}


def can(site: Site, uid: str, permission: str) -> bool:
    return site.access.has(uid, permission)


def status(site: Site, health) -> dict:
    out = dict(site.status())
    out["loop"] = {
        "started_at": health.started_at.isoformat() if health.started_at else None,
        "last_tick": health.last_tick.isoformat() if health.last_tick else None,
        "dispatched": health.dispatched, "skipped_on_hold": health.skipped_on_hold,
        "errors": health.errors, "last_error": health.last_error}
    out["tools"] = sorted(site.tools)
    return out


def recent_alarms(site: Site, limit: int = 100, severity: Severity | None = None):
    return site.recent_alarms(limit, severity)


def runs(site: Site, tool: str | None, limit: int) -> list[dict]:
    out = []
    for r in reversed(site.collection.runs(tool_id=tool, limit=limit)):
        meas = {m.parameter: round(m.mean, 6) for m in site.collection.measurements(run_id=r.run_id)}
        out.append({"run_id": r.run_id, "lot_id": r.lot_id, "tool_id": r.tool_id,
                    "recipe": f"{r.recipe_id}@{r.recipe_version}",
                    "adjustment_id": r.adjustment_id, "started_at": r.started_at.isoformat(),
                    "setpoints_used": dict(r.setpoints_used), "results": meas})
    return out


def recipes(site: Site) -> list[dict]:
    out = []
    for rid in site.recipes.recipe_ids():
        released = site.recipes.released(rid)
        versions = site.recipes.versions(rid)
        out.append({"recipe_id": rid, "tool_type": versions[0].tool_type,
                    "versions": len(versions),
                    "released": released.version if released else None})
    return out


def recipe(site: Site, recipe_id: str) -> dict:
    versions = site.recipes.versions(recipe_id)
    if not versions:
        raise SiteError(f"no recipe {recipe_id!r}")
    limits = site.recipes.limits(recipe_id)
    adjustments = {}
    for tool_id in site.tools:
        adj = site.recipes.adjustment(tool_id, recipe_id)
        if adj is not None:
            adjustments[tool_id] = adj.to_dict()
    return {"recipe_id": recipe_id, "versions": [v.to_dict() for v in versions],
            "limits": limits.to_dict() if limits else None, "adjustments": adjustments}


def tool(site: Site, tool_id: str) -> dict:
    if tool_id not in site.tools:
        raise SiteError(f"no tool {tool_id!r}")
    controllers = []
    for (tid, rid), ctrl in site.controllers.items():
        if tid != tool_id:
            continue
        last = ctrl.last
        controllers.append({
            "recipe_id": rid, "recipe_version": ctrl.recipe.version,
            "observed_runs": ctrl.observed, "skipped_runs": len(ctrl.skipped),
            "outputs": {o: ctrl.source(o) for o in ctrl.outputs},
            "disturbance": {o: float(v) for o, v in zip(ctrl.outputs, ctrl.estimator.d_hat)},
            "last_offsets": dict(last.offsets) if last else None,
            "at_limit": list(last.at_limit) if last else []})
    fdc = []
    for rid in site.recipes.recipe_ids():
        n = site.fdc.baseline_size(tool_id, rid)
        if n or site.fdc.is_fitted(tool_id, rid):
            share = site.fdc.unjudged_share(tool_id, rid)
            fdc.append({"recipe_id": rid, "baseline_runs": n,
                        "fitted": site.fdc.is_fitted(tool_id, rid),
                        "unjudged_share": share})
    return {"tool_id": tool_id, "tool_type": site.tools[tool_id].tool_type,
            "holds": [h.to_dict() for h in site.holds.active(tool_id)],
            "controllers": controllers, "anomaly_models": fdc,
            "charts": [c.chart_id for c in site.spc.charts() if c.tool_id in (None, tool_id)],
            "open_tickets": [t.to_dict() for t in site.tickets.open_tickets(tool_id)]}


def chart(site: Site, chart_id: str) -> dict:
    limits = next((c for c in site.spc.charts() if c.chart_id == chart_id), None)
    if limits is None:
        raise SiteError(f"no chart {chart_id!r}")
    detail = site.spc.chart_points(chart_id)
    return {"limits": limits.to_dict(), "points": [p.value for p in detail],
            "detail": [{"point_id": p.point_id, "run_id": p.run_id, "value": p.value,
                        "size": p.size, "lcl": p.lcl, "ucl": p.ucl, "beyond": p.beyond}
                       for p in detail],
            "late_results": site.spc.late_results(chart_id)}


def chart_svg(points, center: float, sigma: float, lsl=None, usl=None,
              width: int = 640, height: int = 160, detail=None) -> str:
    """A small control chart as inline SVG (server-drawn, no JavaScript).

    ``detail`` (from :func:`chart`) gives each point its own limits, as on a
    fail-share chart; without it the limits are center ± 3 sigma.
    """
    pts = list(points)[-100:]
    detail = list(detail)[-100:] if detail else None
    if detail:
        lcls, ucls = [d["lcl"] for d in detail], [d["ucl"] for d in detail]
        outs = [d["beyond"] for d in detail]
    else:
        lcls = [center - 3 * sigma] * len(pts)
        ucls = [center + 3 * sigma] * len(pts)
        outs = [abs(v - center) > 3 * sigma for v in pts]
    lines = ([center - 3 * sigma, center + 3 * sigma] if not detail else [*lcls, *ucls]) \
        + [v for v in (lsl, usl) if v is not None]
    lo = min([*pts, *lines]) if pts else center - 4 * sigma
    hi = max([*pts, *lines]) if pts else center + 4 * sigma
    span = (hi - lo) or 1.0
    pad = 8

    def y(v):
        return pad + (hi - v) / span * (height - 2 * pad)

    def x(i):
        return pad + i * (width - 2 * pad) / max(len(pts) - 1, 1)

    parts = [f'<svg viewBox="0 0 {width} {height}" class="chart" role="img" '
             f'aria-label="control chart">']
    flat = [(center, "center"), (lsl, "spec"), (usl, "spec")]
    if not detail:
        flat += [(center - 3 * sigma, "limit"), (center + 3 * sigma, "limit")]
    for v, cls in flat:
        if v is not None:
            parts.append(f'<line class="{cls}" x1="{pad}" x2="{width - pad}" '
                         f'y1="{y(v):.1f}" y2="{y(v):.1f}"/>')
    if detail and len(pts) > 1:
        for limit in (lcls, ucls):
            path = " ".join(f"{x(i):.1f},{y(v):.1f}" for i, v in enumerate(limit))
            parts.append(f'<polyline class="limit" fill="none" points="{path}"/>')
    if pts:
        path = " ".join(f"{x(i):.1f},{y(v):.1f}" for i, v in enumerate(pts))
        parts.append(f'<polyline class="data" points="{path}"/>')
        for i, v in enumerate(pts):
            out = outs[i]
            parts.append(f'<circle class="{"out" if out else "pt"}" cx="{x(i):.1f}" '
                         f'cy="{y(v):.1f}" r="{3 if out else 2}"/>')
    parts.append("</svg>")
    return "".join(parts)


# ----- tickets and quality -----

def supplier_scores(site: Site) -> list[dict]:
    return [{"supplier_id": s.supplier_id, "lots": s.lots, "accepted": s.accepted,
             "held": s.held, "rejected": s.rejected, "acceptance_rate": s.acceptance_rate,
             "coa_bias": dict(s.coa_bias), "coa_pairs": dict(s.coa_pairs)}
            for s in sorted(site.supplier_scores().values(), key=lambda s: s.supplier_id)]


def lot_trace(trace) -> dict:
    return {"lot_id": trace.lot_id,
            "runs": [r.to_dict() for r in trace.runs],
            "recipe_versions": sorted(trace.recipe_versions), "tools": sorted(trace.tools),
            "adjustments": [a.adjustment_id for a in trace.adjustments],
            "changes": [c.change_id for c in trace.changes],
            "alarms": [a.to_dict() for a in trace.alarms],
            "material_lots": sorted(trace.material_lots), "suppliers": sorted(trace.suppliers)}


def lot(site: Site, lot_id: str) -> dict:
    return {"trace": lot_trace(site.lot_trace(lot_id)),
            "dispositions": [d.to_dict() for d in site.dispositions(lot_id)]}


def investigation(site: Site, complaint_id: str) -> dict:
    rep = site.investigate_complaint(complaint_id)
    return {"complaint": rep.complaint.to_dict(), "missing_lots": rep.missing_lots,
            "shared": {k: [[v, n] for v, n in vals] for k, vals in rep.shared.items()},
            "containment": {k: list(v) for k, v in rep.containment.items()},
            "lots": {k: lot_trace(t) for k, t in rep.traces.items()}}


# ----- serialized units -----

def unit_history(site: Site, unit_id: str) -> dict:
    h = site.collection.unit_history(unit_id)
    return {"unit": h["unit"].to_dict(),
            "runs": [r.to_dict() for r in h["runs"]],
            "tests": [t.to_dict() for t in h["tests"]],
            "defects": [d.to_dict() for d in h["defects"]],
            "components": [a.to_dict() for a in h["components"]],
            "used_in": list(h["used_in"])}


def line_yield(site: Site, limit: int, by: str) -> dict:
    y = site.line_yield(limit=limit, by=by)
    return {"results_used": y["results_used"],
            "rolled_throughput_yield": y["rolled_throughput_yield"],
            "stations": [{"station": s.station, "units": s.units, "first_pass": s.first_pass,
                          "final_pass": s.final_pass, "fpy": s.fpy,
                          "final_yield": s.final_yield} for s in y["stations"].values()],
            "pareto": [{"code": c, "count": n, "cumulative": cum} for c, n, cum in y["pareto"]]}
