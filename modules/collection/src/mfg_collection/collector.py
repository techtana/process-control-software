"""The fast-path collector.

Receives lots, runs, measurements, trace references and material use from
the line, checks that each record joins on what it refers to, stores the
accepted ones, and pushes them to subscribers (control, SPC, anomaly
detection) as soon as they are accepted.

Delivery from the line is assumed to be at least once and possibly out of
order:

- A record whose ID is already stored with the same content is a duplicate
  and is ignored. The same ID with different content is a conflict and is
  refused.
- A record that refers to something not yet received (a measurement before
  its run, a run before its lot) is held in memory and accepted as soon as the
  missing record arrives. Held records are not stored; the sender must resend
  anything not acknowledged in ``IngestReport.accepted`` after a restart.

Nothing is cached: every question is answered by a lookup in the store, so
memory does not grow with the number of lots. With the SQLite store those
lookups are indexed.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Callable, Iterable, Iterator

from mfg_contracts import (Assembly, ChildKind, Defect, DefectStatus, Lot, MaterialUse,
                           Measurement, Record, Run, TestResult, TraceRef, Unit, UnitRun)

ACCEPTED_TYPES = (Lot, Run, Measurement, TraceRef, MaterialUse, Unit, Assembly, TestResult,
                  Defect)


class CollectionError(ValueError):
    """A record was refused by the collector."""


def record_key(record: Record) -> tuple[str, str]:
    """(type, id) that identifies a record in the collector."""
    if isinstance(record, Lot):
        return ("Lot", record.lot_id)
    if isinstance(record, Run):
        return ("Run", record.run_id)
    if isinstance(record, Measurement):
        return ("Measurement", record.measurement_id)
    if isinstance(record, TraceRef):
        return ("TraceRef", record.trace_id)
    if isinstance(record, MaterialUse):
        return ("MaterialUse", f"{record.run_id}/{record.material_lot_id}")
    if isinstance(record, Unit):
        return ("Unit", record.unit_id)
    if isinstance(record, Assembly):
        return ("Assembly", f"{record.parent_unit_id}/{record.child_kind.value}/"
                            f"{record.child_id}/{record.position}")
    if isinstance(record, TestResult):
        return ("TestResult", record.result_id)
    if isinstance(record, Defect):
        return ("Defect", record.defect_id)
    raise CollectionError(f"the collector does not take {type(record).__name__} records")


@dataclass
class IngestReport:
    """What happened to the records given to one ``ingest`` call (and any they released)."""

    accepted: list[Record] = field(default_factory=list)
    duplicates: list[Record] = field(default_factory=list)
    held: list[Record] = field(default_factory=list)
    refused: list[tuple[Record, str]] = field(default_factory=list)


class Collector:
    """Stores line records and answers questions about runs and lots."""

    def __init__(self, store) -> None:
        self._store = store
        self._held: dict[tuple[str, str], Record] = {}
        self._subscribers: list[Callable[[Record], None]] = []
        self.subscriber_errors: list[tuple[Record, Exception]] = []

    def _stored(self, record: Record) -> Record | None:
        """The stored record with the same identity, if any."""
        if isinstance(record, MaterialUse):
            return self._store.latest(MaterialUse, run_id=record.run_id,
                                      material_lot_id=record.material_lot_id)
        if isinstance(record, Assembly):
            for a in self._store.find(Assembly, parent_unit_id=record.parent_unit_id,
                                      child_id=record.child_id):
                if (a.child_kind, a.position) == (record.child_kind, record.position):
                    return a
            return None
        field = {Lot: "lot_id", Run: "run_id", Measurement: "measurement_id",
                 TraceRef: "trace_id", Unit: "unit_id", TestResult: "result_id",
                 Defect: "defect_id"}[type(record)]
        return self._store.latest(type(record), **{field: getattr(record, field)})

    def _lot(self, lot_id: str) -> Lot | None:
        return self._store.latest(Lot, lot_id=lot_id)

    def _run(self, run_id: str) -> Run | None:
        return self._store.latest(Run, run_id=run_id)

    # ----- input -----

    def subscribe(self, callback: Callable[[Record], None]) -> None:
        """Call ``callback(record)`` for every record accepted from now on.

        A subscriber that raises does not stop collection; the error is kept
        in ``subscriber_errors`` for the operator to see.
        """
        self._subscribers.append(callback)

    def ingest(self, records: Iterable[Record]) -> IngestReport:
        report = IngestReport()
        for record in records:
            self._ingest_one(record, report)
        return report

    def _ingest_one(self, record: Record, report: IngestReport) -> None:
        try:
            key = record_key(record)
        except CollectionError as exc:
            report.refused.append((record, str(exc)))
            return
        stored = self._stored(record)
        if stored is not None and self._is_defect_closure(stored, record):
            stored = None                       # a closure is a new copy, not a conflict
        if stored is not None:
            if stored == record or self._is_restatement(stored, record):
                report.duplicates.append(record)
            else:
                report.refused.append((record, f"{key[0]} {key[1]!r} already exists with "
                                               "different content"))
            return
        problem, missing = self._check(record)
        if problem:
            report.refused.append((record, problem))
            return
        if missing:
            if key in self._held and self._held[key] != record:
                report.refused.append((record, f"{key[0]} {key[1]!r} is already held with "
                                               "different content"))
                return
            self._held[key] = record
            report.held.append(record)
            return
        self._held.pop(key, None)
        if isinstance(record, Run) and record.unit_ids:
            self._store.append(record, *(UnitRun(unit_id=u, run_id=record.run_id)
                                         for u in record.unit_ids))
        else:
            self._store.append(record)
        report.accepted.append(record)
        for callback in self._subscribers:
            try:
                callback(record)
            except Exception as exc:          # noqa: BLE001 - kept for the operator
                self.subscriber_errors.append((record, exc))
        self._release_held(report)

    def _release_held(self, report: IngestReport) -> None:
        for key, held in list(self._held.items()):
            if key in self._held:
                problem, missing = self._check(held)
                if problem or not missing:
                    del self._held[key]
                    self._ingest_one(held, report)
                    if held in report.held:
                        report.held.remove(held)

    @staticmethod
    def _is_restatement(stored: Record, record: Record) -> bool:
        """A lot or unit sent again by another station, differing only in when it
        was first seen. The first one stored stands; the repeat is a duplicate."""
        if isinstance(stored, Lot) and isinstance(record, Lot):
            return stored.product_id == record.product_id
        if isinstance(stored, Unit) and isinstance(record, Unit):
            return (stored.product_id == record.product_id and stored.lot_id == record.lot_id
                    and record.panel_id in (None, stored.panel_id))
        return False

    @staticmethod
    def _is_defect_closure(stored: Record, record: Record) -> bool:
        if not (isinstance(stored, Defect) and isinstance(record, Defect)):
            return False
        same = all(getattr(stored, f) == getattr(record, f) for f in
                   ("unit_id", "tool_id", "code", "found_at", "location", "run_id"))
        return (same and stored.status is DefectStatus.OPEN
                and record.status is not DefectStatus.OPEN)

    def _unit(self, unit_id: str) -> Unit | None:
        return self._store.latest(Unit, unit_id=unit_id)

    def _check(self, record: Record) -> tuple[str | None, bool]:
        """Return (reason to refuse, whether something it refers to is missing)."""
        if isinstance(record, Run):
            return None, (self._lot(record.lot_id) is None
                          or any(self._unit(u) is None for u in record.unit_ids))
        if isinstance(record, Unit):
            return None, record.lot_id is not None and self._lot(record.lot_id) is None
        if isinstance(record, Assembly):
            missing = self._unit(record.parent_unit_id) is None or (
                record.child_kind is ChildKind.UNIT and self._unit(record.child_id) is None
            ) or (record.run_id is not None and self._run(record.run_id) is None)
            return None, missing
        if isinstance(record, (TestResult, Defect)):
            if self._unit(record.unit_id) is None:
                return None, True
            if record.run_id is None:
                return None, False
            run = self._run(record.run_id)
            if run is None:
                return None, True
            if run.unit_ids and record.unit_id not in run.unit_ids:
                return (f"{type(record).__name__} for unit {record.unit_id!r} names run "
                        f"{run.run_id!r}, which did not process that unit"), False
            if run.tool_id != record.tool_id:
                return (f"{type(record).__name__} names tool {record.tool_id!r} but its run "
                        f"ran on {run.tool_id!r}"), False
            return None, False
        if isinstance(record, Measurement):
            if self._lot(record.lot_id) is None:
                return None, True
            if record.run_id is None:
                return None, False
            run = self._run(record.run_id)
            if run is None:
                return None, True
            if run.lot_id != record.lot_id:
                return (f"measurement {record.measurement_id!r} names lot {record.lot_id!r} "
                        f"but its run {run.run_id!r} processed lot {run.lot_id!r}"), False
            return None, False
        if isinstance(record, TraceRef):
            run = self._run(record.run_id)
            if run is None:
                return None, True
            if run.tool_id != record.tool_id:
                return (f"trace {record.trace_id!r} names tool {record.tool_id!r} but its run "
                        f"ran on {run.tool_id!r}"), False
            return None, False
        if isinstance(record, MaterialUse):
            return None, self._run(record.run_id) is None
        return None, False

    # ----- queries -----

    def held(self) -> tuple[Record, ...]:
        """Records waiting for something they refer to."""
        return tuple(self._held.values())

    def lot(self, lot_id: str) -> Lot:
        lot = self._lot(lot_id)
        if lot is None:
            raise CollectionError(f"no lot {lot_id!r}")
        return lot

    def run(self, run_id: str) -> Run:
        run = self._run(run_id)
        if run is None:
            raise CollectionError(f"no run {run_id!r}")
        return run

    def runs(self, *, tool_id: str | None = None, recipe_id: str | None = None,
             since: datetime | None = None, limit: int | None = None) -> tuple[Run, ...]:
        """Runs in the order received, optionally filtered.

        ``limit`` keeps only the most recent ones (still returned oldest first).
        """
        keys = {k: v for k, v in (("tool_id", tool_id), ("recipe_id", recipe_id)) if v}
        if since is None:
            found = self._store.find(Run, newest_first=True, limit=limit, **keys)
        else:
            found = [r for r in self._store.find(Run, newest_first=True, **keys)
                     if r.started_at >= since][:limit]
        return tuple(reversed(found))

    def run_count(self, *, tool_id: str | None = None) -> int:
        return self._store.count(Run, **({"tool_id": tool_id} if tool_id else {}))

    def lot_history(self, lot_id: str) -> tuple[Run, ...]:
        """Every run of one lot, in processing order."""
        return tuple(sorted(self._store.find(Run, lot_id=lot_id), key=lambda r: r.started_at))

    def measurements(self, *, run_id: str | None = None, lot_id: str | None = None,
                     parameter: str | None = None, limit: int | None = None
                     ) -> tuple[Measurement, ...]:
        """Matching measurements, oldest first; ``limit`` keeps the most recent."""
        keys = {k: v for k, v in (("run_id", run_id), ("lot_id", lot_id),
                                  ("parameter", parameter)) if v is not None}
        return tuple(reversed(self._store.find(Measurement, newest_first=True, limit=limit,
                                               **keys)))

    def incoming(self, lot_id: str) -> tuple[Measurement, ...]:
        """Measurements on a lot that belong to no run (e.g. incoming inspection)."""
        return tuple(self._store.find(Measurement, lot_id=lot_id, run_id=None))

    def traces(self, run_id: str) -> tuple[TraceRef, ...]:
        return tuple(self._store.find(TraceRef, run_id=run_id))

    def trace_refs(self, *, tool_id: str | None = None, limit: int | None = None
                   ) -> tuple[TraceRef, ...]:
        """Trace references in the order received; ``limit`` keeps the oldest ones."""
        return tuple(self._store.find(TraceRef, limit=limit,
                                      **({"tool_id": tool_id} if tool_id else {})))

    def material_uses(self, run_id: str) -> tuple[MaterialUse, ...]:
        return tuple(self._store.find(MaterialUse, run_id=run_id))

    def records(self) -> Iterator[Record]:
        """Every stored record, in the order accepted, read lazily."""
        return iter(self._store)

    # ----- serialized units -----

    def unit(self, unit_id: str) -> Unit:
        unit = self._unit(unit_id)
        if unit is None:
            raise CollectionError(f"no unit {unit_id!r}")
        return unit

    def units(self, *, lot_id: str | None = None, panel_id: str | None = None,
              limit: int | None = None) -> tuple[Unit, ...]:
        keys = {k: v for k, v in (("lot_id", lot_id), ("panel_id", panel_id)) if v}
        return tuple(self._store.find(Unit, limit=limit, **keys))

    def unit_runs(self, unit_id: str) -> tuple[Run, ...]:
        """Every run that processed a unit, in processing order."""
        runs = [self._run(link.run_id) for link in self._store.find(UnitRun, unit_id=unit_id)]
        return tuple(sorted((r for r in runs if r is not None), key=lambda r: r.started_at))

    def test_results(self, *, unit_id: str | None = None, tool_id: str | None = None,
                     test_name: str | None = None, limit: int | None = None
                     ) -> tuple[TestResult, ...]:
        """Matching test results, oldest first; ``limit`` keeps the most recent."""
        keys = {k: v for k, v in (("unit_id", unit_id), ("tool_id", tool_id),
                                  ("test_name", test_name)) if v}
        return tuple(reversed(self._store.find(TestResult, newest_first=True, limit=limit,
                                               **keys)))

    def defects(self, *, unit_id: str | None = None, tool_id: str | None = None,
                code: str | None = None, open_only: bool = False) -> tuple[Defect, ...]:
        """Current state of each matching defect, in the order found."""
        keys = {k: v for k, v in (("unit_id", unit_id), ("tool_id", tool_id), ("code", code))
                if v}
        found = self._store.current(Defect, **keys)
        return tuple(d for d in found if not open_only or d.status is DefectStatus.OPEN)

    def components(self, unit_id: str) -> tuple[Assembly, ...]:
        """What went into a unit (component lots and sub-assemblies)."""
        return tuple(self._store.find(Assembly, parent_unit_id=unit_id))

    def where_used(self, child_id: str) -> tuple[str, ...]:
        """Every top-level unit that contains a component lot or sub-assembly,
        directly or through sub-assemblies: the containment list for a bad part."""
        found, frontier, seen = set(), [child_id], {child_id}
        while frontier:
            current = frontier.pop()
            parents = [a.parent_unit_id for a in self._store.find(Assembly, child_id=current)]
            for parent in parents:
                if parent in seen:
                    continue
                seen.add(parent)
                if self._store.count(Assembly, child_id=parent):
                    frontier.append(parent)       # a sub-assembly: keep going up
                else:
                    found.add(parent)
        return tuple(sorted(found))

    def unit_history(self, unit_id: str) -> dict:
        """Everything recorded about one serial: runs, tests, defects, components,
        and what it was built into."""
        return {"unit": self.unit(unit_id),
                "runs": self.unit_runs(unit_id),
                "tests": self.test_results(unit_id=unit_id),
                "defects": self.defects(unit_id=unit_id),
                "components": self.components(unit_id),
                "used_in": tuple(a.parent_unit_id
                                 for a in self._store.find(Assembly, child_id=unit_id))}
