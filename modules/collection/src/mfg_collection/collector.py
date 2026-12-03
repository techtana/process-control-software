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
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Callable, Iterable

from mfg_contracts import Lot, MaterialUse, Measurement, Record, Run, TraceRef

ACCEPTED_TYPES = (Lot, Run, Measurement, TraceRef, MaterialUse)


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
        self._by_key: dict[tuple[str, str], Record] = {}
        self._lots: dict[str, Lot] = {}
        self._runs: dict[str, Run] = {}
        self._runs_in_order: list[Run] = []
        self._runs_by_lot: dict[str, list[Run]] = {}
        self._meas_by_run: dict[str, list[Measurement]] = {}
        self._meas_by_lot: dict[str, list[Measurement]] = {}
        self._traces: dict[str, list[TraceRef]] = {}
        self._uses: dict[str, list[MaterialUse]] = {}
        self._held: dict[tuple[str, str], Record] = {}
        self._subscribers: list[Callable[[Record], None]] = []
        self.subscriber_errors: list[tuple[Record, Exception]] = []
        for record in store:
            if isinstance(record, ACCEPTED_TYPES):
                self._index(record)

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
        if key in self._by_key:
            if self._by_key[key] == record:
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
        self._store.append(record)
        self._index(record)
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

    def _check(self, record: Record) -> tuple[str | None, bool]:
        """Return (reason to refuse, whether something it refers to is missing)."""
        if isinstance(record, Run):
            return None, record.lot_id not in self._lots
        if isinstance(record, Measurement):
            if record.lot_id not in self._lots:
                return None, True
            if record.run_id is None:
                return None, False
            run = self._runs.get(record.run_id)
            if run is None:
                return None, True
            if run.lot_id != record.lot_id:
                return (f"measurement {record.measurement_id!r} names lot {record.lot_id!r} "
                        f"but its run {run.run_id!r} processed lot {run.lot_id!r}"), False
            return None, False
        if isinstance(record, TraceRef):
            run = self._runs.get(record.run_id)
            if run is None:
                return None, True
            if run.tool_id != record.tool_id:
                return (f"trace {record.trace_id!r} names tool {record.tool_id!r} but its run "
                        f"ran on {run.tool_id!r}"), False
            return None, False
        if isinstance(record, MaterialUse):
            return None, record.run_id not in self._runs
        return None, False

    def _index(self, record: Record) -> None:
        self._by_key[record_key(record)] = record
        if isinstance(record, Lot):
            self._lots[record.lot_id] = record
        elif isinstance(record, Run):
            self._runs[record.run_id] = record
            self._runs_in_order.append(record)
            self._runs_by_lot.setdefault(record.lot_id, []).append(record)
        elif isinstance(record, Measurement):
            self._meas_by_lot.setdefault(record.lot_id, []).append(record)
            if record.run_id is not None:
                self._meas_by_run.setdefault(record.run_id, []).append(record)
        elif isinstance(record, TraceRef):
            self._traces.setdefault(record.run_id, []).append(record)
        elif isinstance(record, MaterialUse):
            self._uses.setdefault(record.run_id, []).append(record)

    # ----- queries -----

    def held(self) -> tuple[Record, ...]:
        """Records waiting for something they refer to."""
        return tuple(self._held.values())

    def lot(self, lot_id: str) -> Lot:
        try:
            return self._lots[lot_id]
        except KeyError:
            raise CollectionError(f"no lot {lot_id!r}") from None

    def run(self, run_id: str) -> Run:
        try:
            return self._runs[run_id]
        except KeyError:
            raise CollectionError(f"no run {run_id!r}") from None

    def runs(self, *, tool_id: str | None = None, recipe_id: str | None = None,
             since: datetime | None = None) -> tuple[Run, ...]:
        """Runs in the order received, optionally filtered."""
        return tuple(r for r in self._runs_in_order
                     if (tool_id is None or r.tool_id == tool_id)
                     and (recipe_id is None or r.recipe_id == recipe_id)
                     and (since is None or r.started_at >= since))

    def lot_history(self, lot_id: str) -> tuple[Run, ...]:
        """Every run of one lot, in processing order."""
        return tuple(sorted(self._runs_by_lot.get(lot_id, ()), key=lambda r: r.started_at))

    def measurements(self, *, run_id: str | None = None, lot_id: str | None = None,
                     parameter: str | None = None) -> tuple[Measurement, ...]:
        if run_id is not None:
            found = self._meas_by_run.get(run_id, [])
        elif lot_id is not None:
            found = self._meas_by_lot.get(lot_id, [])
        else:
            found = [m for ms in self._meas_by_lot.values() for m in ms]
        return tuple(m for m in found
                     if (lot_id is None or m.lot_id == lot_id)
                     and (parameter is None or m.parameter == parameter))

    def incoming(self, lot_id: str) -> tuple[Measurement, ...]:
        """Measurements on a lot that belong to no run (e.g. incoming inspection)."""
        return tuple(m for m in self._meas_by_lot.get(lot_id, ()) if m.run_id is None)

    def traces(self, run_id: str) -> tuple[TraceRef, ...]:
        return tuple(self._traces.get(run_id, ()))

    def material_uses(self, run_id: str) -> tuple[MaterialUse, ...]:
        return tuple(self._uses.get(run_id, ()))

    def records(self) -> tuple[Record, ...]:
        """Every stored record, in the order accepted."""
        return tuple(self._by_key.values())
