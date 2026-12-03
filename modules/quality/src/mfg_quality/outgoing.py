"""Outgoing quality and field complaints.

Outgoing: a product lot ships only if every run it went through is clean.
Complaints: a genealogy built from the line's records answers "what touched
these lots?" and "which other lots shared it?", which is the first step of any
investigation of a customer return.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from typing import Iterable, Mapping

from mfg_contracts import (Alarm, ChangeRequest, Complaint, Decision, Hold, MaterialLot,
                           MaterialUse, Measurement, QualityDisposition, RecipeAdjustment, Record,
                           Run, Severity)

from .incoming import ParameterSpec, _outside


def release_lot(lot_id: str, runs: Iterable[Run], measurements: Iterable[Measurement],
                alarms: Iterable[Alarm], holds: Iterable[Hold],
                final_specs: Mapping[str, ParameterSpec], *, decided_by: str,
                decided_at: datetime) -> QualityDisposition:
    """Decide whether a finished product lot may ship.

    Reject: a final measurement out of specification.
    Hold: a required final measurement is missing; a critical alarm (active or
    not) was raised on one of the lot's runs; or a run happened on a tool
    while it was on hold.
    """
    runs = [r for r in runs if r.lot_id == lot_id]
    run_ids = {r.run_id for r in runs}
    meas = {m.parameter: m.mean for m in measurements if m.lot_id == lot_id}
    reject, hold = [], []
    if not runs:
        hold.append("no runs recorded for this lot")
    for name, spec in final_specs.items():
        if name not in meas:
            if spec.required:
                hold.append(f"{name} not measured")
        elif _outside(meas[name], spec):
            reject.append(f"{name} = {meas[name]:g}, outside [{spec.lsl}, {spec.usl}]")
    for a in alarms:
        if a.run_id in run_ids and a.severity is Severity.CRITICAL:
            hold.append(f"critical alarm {a.alarm_id} on run {a.run_id}")
    latest_holds: dict[str, Hold] = {}
    for h in holds:
        latest_holds[h.hold_id] = h
    for r in runs:
        for h in latest_holds.values():
            released = h.released_at
            if h.tool_id == r.tool_id and h.placed_at <= r.started_at and (
                    released is None or r.started_at < released):
                hold.append(f"run {r.run_id} ran while {h.tool_id} was on hold {h.hold_id}")
    decision = Decision.REJECT if reject else Decision.HOLD if hold else Decision.ACCEPT
    return QualityDisposition(disposition_id=f"OQC-{lot_id}", subject_kind="product_lot",
                              subject_id=lot_id, decision=decision, reasons=tuple(reject + hold),
                              decided_by=decided_by, decided_at=decided_at)


@dataclass
class LotTrace:
    lot_id: str
    runs: list[Run] = field(default_factory=list)
    recipe_versions: set[str] = field(default_factory=set)
    tools: set[str] = field(default_factory=set)
    adjustments: list[RecipeAdjustment] = field(default_factory=list)
    changes: list[ChangeRequest] = field(default_factory=list)
    alarms: list[Alarm] = field(default_factory=list)
    material_lots: set[str] = field(default_factory=set)
    suppliers: set[str] = field(default_factory=set)


class Genealogy:
    """Who and what touched each lot, built from any mix of stored records."""

    def __init__(self, records: Iterable[Record]) -> None:
        self._runs_by_lot: dict[str, list[Run]] = {}
        self._adjust: dict[str, RecipeAdjustment] = {}
        self._changes: dict[str, ChangeRequest] = {}
        self._alarms_by_run: dict[str, list[Alarm]] = {}
        self._uses_by_run: dict[str, list[MaterialUse]] = {}
        self._material: dict[str, MaterialLot] = {}
        for r in records:
            if isinstance(r, Run):
                self._runs_by_lot.setdefault(r.lot_id, []).append(r)
            elif isinstance(r, RecipeAdjustment):
                self._adjust[r.adjustment_id] = r
            elif isinstance(r, ChangeRequest):
                self._changes[r.change_id] = r          # latest state wins
            elif isinstance(r, Alarm) and r.run_id:
                self._alarms_by_run.setdefault(r.run_id, []).append(r)
            elif isinstance(r, MaterialUse):
                self._uses_by_run.setdefault(r.run_id, []).append(r)
            elif isinstance(r, MaterialLot):
                self._material[r.material_lot_id] = r

    def trace(self, lot_id: str) -> LotTrace:
        t = LotTrace(lot_id)
        for run in sorted(self._runs_by_lot.get(lot_id, ()), key=lambda r: r.started_at):
            t.runs.append(run)
            t.tools.add(run.tool_id)
            t.recipe_versions.add(f"{run.recipe_id}@{run.recipe_version}")
            adj = self._adjust.get(run.adjustment_id) if run.adjustment_id else None
            if adj is not None:
                t.adjustments.append(adj)
                if adj.change_id in self._changes:
                    t.changes.append(self._changes[adj.change_id])
            t.alarms.extend(self._alarms_by_run.get(run.run_id, ()))
            for use in self._uses_by_run.get(run.run_id, ()):
                t.material_lots.add(use.material_lot_id)
                ml = self._material.get(use.material_lot_id)
                if ml is not None:
                    t.suppliers.add(ml.supplier_id)
        return t

    def lots_using_material(self, material_lot_id: str) -> tuple[str, ...]:
        """Every product lot that used a material lot: the containment list."""
        out = set()
        for lot_id, runs in self._runs_by_lot.items():
            for run in runs:
                if any(u.material_lot_id == material_lot_id
                       for u in self._uses_by_run.get(run.run_id, ())):
                    out.add(lot_id)
        return tuple(sorted(out))

    def lots_run_on(self, tool_id: str, start: datetime, end: datetime) -> tuple[str, ...]:
        """Product lots processed on a tool in a time window."""
        return tuple(sorted({r.lot_id for runs in self._runs_by_lot.values() for r in runs
                             if r.tool_id == tool_id and start <= r.started_at < end}))


@dataclass
class ComplaintReport:
    complaint: Complaint
    traces: dict[str, LotTrace]
    missing_lots: list[str]
    shared: dict[str, list[tuple[str, int]]]      # factor -> [(value, lots having it)]
    containment: dict[str, tuple[str, ...]]       # shared material lot -> all lots using it


def investigate(complaint: Complaint, genealogy: Genealogy) -> ComplaintReport:
    """First pass on a complaint: what the complained lots have in common.

    A factor shared by every complained lot (a material lot, a recipe
    version, a tool) is a lead, not a cause. For each shared material lot the
    report lists every other product lot that used it, so they can be
    contained while the investigation runs.
    """
    traces, missing = {}, []
    for lot in complaint.lot_ids:
        t = genealogy.trace(lot)
        if t.runs:
            traces[lot] = t
        else:
            missing.append(lot)
    shared: dict[str, list[tuple[str, int]]] = {}
    for factor in ("material_lots", "recipe_versions", "tools", "suppliers"):
        counts = Counter(v for t in traces.values() for v in getattr(t, factor))
        shared[factor] = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
    n = len(traces)
    containment = {ml: genealogy.lots_using_material(ml)
                   for ml, c in shared["material_lots"] if n and c == n}
    return ComplaintReport(complaint=complaint, traces=traces, missing_lots=missing,
                           shared=shared, containment=containment)
