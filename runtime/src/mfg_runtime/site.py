"""The site runtime: every module wired together around the equipment.

Modules never import each other. This is the one place that knows them all.
It does four things the modules cannot do alone:

1. **Change control is checked, not trusted.** Every action a person takes
   names the person (``actor``) and, where it changes the line, a change
   request by ID. The runtime checks the person's account and permission
   (``mfg_access``), fetches the change from the change log, hands it to the
   module that carries it out, and marks it applied. Refusals are recorded. A
   change request built by hand, or a name typed in, cannot get past this.
2. **The loop is closed.** Records from equipment go to collection; collection
   pushes them to SPC (measurements and station test results), anomaly
   detection and the controllers (which learn from measurements or from
   station test values, as each output is set up); controller
   recommendations go back through change management and recipe management
   to the equipment. A station that runs by itself gets a new adjustment
   after each run its controller has learned from.
3. **Alarms are routed.** A critical SPC or anomaly alarm puts the tool on
   hold. Anomaly and facility warnings and critical alarms open (or escalate)
   a maintenance ticket. Information alarms are only recorded.
4. **State survives a restart.** Every module keeps an append-only log, by
   default as a named log in one SQLite database (``site.db``) in the site
   folder. Modules look records up instead of loading them, so opening a site
   does not get slower as lots accumulate. On start, recent chart points,
   anomaly baselines and models are rebuilt from stored records, and attached
   controllers are re-attached with their estimates rebuilt from recent runs.
5. **One process per site folder.** The site folder is locked while a
   ``Site`` is open; call :meth:`Site.close` (or use ``with Site(...)``) to
   release it.

Recognised change requests (``target_kind`` / ``target_id``), on top of those
recipe management defines:

    control_limits   <chart_id>
    fdc_model        <tool_id>|<recipe_id>|<number of baseline runs>        first fit
    fdc_model        <tool_id>|<recipe_id>|last:<n>:<newest run id>         refit
"""

from __future__ import annotations

import dataclasses
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterable, Iterator, Mapping

from mfg_access import USER_ACCESS_KIND, AccessControl, Policy
from mfg_change import ChangeLog
from mfg_collection import Collector
from mfg_contracts import (Alarm, CertificateValue, ChangeRequest, ChangeStatus, Complaint,
                           ControllerSetting,
                           FacilityReading, JsonlLog, MaterialLot, MaterialUse, Measurement,
                           QualityDisposition, RecipeAdjustment, Record, Run, Severity,
                           SqliteStore, TestResult, ToolDef, TraceRef)
from mfg_contracts.store import index_of
from mfg_facility import FacilityMonitor
from mfg_fdc import FdcMonitor
from mfg_maintenance import TicketQueue
from mfg_quality import (ComplaintReport, Genealogy, LotTrace, MaterialSpec, ParameterSpec,
                         SupplierScore, inspect_material, investigate, release_lot,
                         supplier_scorecard)
from mfg_recipe import ADJUSTMENT_KIND, Dispatch, RecipeError, RecipeManager
from mfg_spc import SpcMonitor, window_start
from mfg_traces import TraceStore
from r2r_control.online import ControllerConfig, OnlineController

from .equipment import Equipment
from .holds import HoldBoard, ToolOnHold
from .lock import SiteLock

CONTROL_SOURCE = "control"
FDC_MODEL_KIND = "fdc_model"

#: The named logs of a site.
LOG_NAMES = ("access", "changes", "recipes", "collection", "spc", "alarms", "holds",
             "tickets", "controllers", "quality")
#: Runs replayed into a controller when it is attached or re-attached.
CONTROLLER_REPLAY_RUNS = 500
_WAITING = object()          # a run's test results have not all arrived yet
_RETEST = object()           # a retest run: its results are later attempts
#: Warn when this share of recent anomaly-scored runs could not be judged.
FDC_UNJUDGED_WARN = 0.25


class SiteError(ValueError):
    pass


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class Site:
    def __init__(self, folder, tools: Iterable[ToolDef], *,
                 equipment: Iterable[Equipment] = (), facility_assets: Iterable[ToolDef] = (),
                 clock: Callable[[], datetime] = _utc_now,
                 hold_sources: Iterable[str] = ("spc", "fdc"),
                 ticket_sources: Iterable[str] = ("fdc", "facility"),
                 fdc_persist: int = 2, facility_silent_after_s: float = 60.0,
                 policy: Policy | None = None, storage: str = "sqlite") -> None:
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)
        self._lock = SiteLock(self.folder)
        self._lock.acquire()
        try:
            self._open(tools, equipment, facility_assets, clock, hold_sources, ticket_sources,
                       fdc_persist, facility_silent_after_s, policy, storage)
        except BaseException:
            self._lock.release()
            raise

    def _open(self, tools, equipment, facility_assets, clock, hold_sources, ticket_sources,
              fdc_persist, facility_silent_after_s, policy, storage) -> None:
        self.clock = clock
        self.tools = {t.tool_id: t for t in tools}
        self.hold_sources = frozenset(hold_sources)
        self.ticket_sources = frozenset(ticket_sources)

        self.store = None
        if storage == "sqlite":
            old = [n for n in LOG_NAMES if (self.folder / f"{n}.jsonl").exists()]
            if old and not (self.folder / "site.db").exists():
                raise SiteError(f"{self.folder} holds JSON-lines logs ({', '.join(old)}); "
                                "migrate them first with mfg_runtime.migrate_to_sqlite "
                                "(or `mfg-service migrate-storage`)")
            self.store = SqliteStore(self.folder / "site.db")

            def log(name):
                return self.store.log(name)
        elif storage == "jsonl":
            def log(name):
                return JsonlLog(self.folder / f"{name}.jsonl")
        else:
            raise SiteError(f"storage must be 'sqlite' or 'jsonl', not {storage!r}")
        self._logs = {name: log(name) for name in LOG_NAMES}

        self.access = AccessControl(self._logs["access"], policy, clock=clock)
        self.changes = ChangeLog(self._logs["changes"], clock=clock)
        self.recipes = RecipeManager(self._logs["recipes"], self.tools.values(), clock=clock)
        self.collection = Collector(self._logs["collection"])
        self.traces = TraceStore(self.folder / "traces")
        self.spc = SpcMonitor(self._logs["spc"], clock=clock)
        self._alarm_log = self._logs["alarms"]
        self.fdc = FdcMonitor(self._alarm_log, persist=fdc_persist)
        self.facility = FacilityMonitor(facility_assets, self._alarm_log,
                                        silent_after_s=facility_silent_after_s)
        self.tickets = TicketQueue(self._logs["tickets"], clock=clock)
        self.holds = HoldBoard(self._logs["holds"], clock=clock)
        self._controller_log = self._logs["controllers"]
        self.equipment: dict[str, Equipment] = {e.tool_id: e for e in equipment}
        unknown = sorted(set(self.equipment) - set(self.tools))
        if unknown:
            raise SiteError(f"equipment for tools not in the master data: {unknown}")
        self.controllers: dict[tuple[str, str], OnlineController] = {}
        self._observed: set[str] = set()
        self._adjusted_after: dict[tuple[str, str], tuple[int, int]] = {}
        self._baseline_warned: set[tuple[str, str]] = set()
        self.equipment_down: dict[str, str] = {}       # tool -> last connection error
        self.events: list[str] = []                 # plain-language log of automatic actions
        self._replay()
        self._reattach_controllers()
        self.collection.subscribe(self._on_record)

    def close(self) -> None:
        """Release the site folder so another process may open it."""
        if self.store is not None:
            self.store.close()
        self._lock.release()

    def backup(self, dest) -> None:
        """A consistent copy of the site database, taken while the site runs.

        Trace files are not included; copy the ``traces`` folder separately.
        """
        if self.store is None:
            raise SiteError("online backup needs SQLite storage")
        self.store.backup(dest)

    def __enter__(self) -> "Site":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    # =================================================================
    # Actions people take. Each names the person (actor); each change to
    # the line also names an approved change request by ID.
    # =================================================================

    #: Change kinds with no module action of their own: applying one only
    #: records that it is in force.
    RECORD_ONLY_KINDS = ("standing_approval", "procedure")

    def _change(self, change_id: str):
        change = self.changes.get(change_id)
        if change.status is not ChangeStatus.APPROVED:
            raise SiteError(f"change {change_id!r} is {change.status.value}; it must be approved")
        return change

    def _applying(self, actor: str, change_id: str):
        """The approved change, after checking ``actor`` may carry out its kind."""
        change = self.changes.get(change_id)
        self.access.check(actor, f"apply:{change.target_kind}", change_id)
        return self._change(change_id)

    # ----- change requests -----

    def propose_change(self, actor: str, *, target_kind: str, target_id: str, summary: str):
        self.access.check(actor, f"propose:{target_kind}", target_id)
        return self.changes.propose(target_kind=target_kind, target_id=target_id,
                                    summary=summary, proposed_by=actor)

    def approve_change(self, actor: str, change_id: str, note: str = ""):
        change = self.changes.get(change_id)
        self._check_decider(actor, change)
        return self.changes.approve(change_id, by=actor, note=note)

    def reject_change(self, actor: str, change_id: str, note: str):
        change = self.changes.get(change_id)
        self._check_decider(actor, change)
        return self.changes.reject(change_id, by=actor, note=note)

    def _check_decider(self, actor: str, change) -> None:
        self.access.check(actor, f"approve:{change.target_kind}", change.change_id)
        if change.target_kind == USER_ACCESS_KIND and change.target_id == actor:
            reason = "a change to an account cannot be decided by its own user"
            self.access.deny(actor, f"approve:{USER_ACCESS_KIND}", change.change_id, reason)
            raise SiteError(reason)

    def apply_change(self, actor: str, change_id: str):
        """Mark a standing approval or procedure change as in force."""
        change = self.changes.get(change_id)
        if change.target_kind not in self.RECORD_ONLY_KINDS:
            raise SiteError(f"{change.target_kind} changes are applied by their own action, "
                            "e.g. release_recipe or set_control_limits")
        self._applying(actor, change_id)
        return self.changes.mark_applied(change_id)

    def roll_back_change(self, actor: str, change_id: str, note: str):
        """Record that an applied change is no longer in force (e.g. withdraw a
        standing approval). Undoing a recipe is ``rollback_recipe``."""
        change = self.changes.get(change_id)
        self.access.check(actor, f"apply:{change.target_kind}", change_id)
        return self.changes.mark_rolled_back(change_id, note=note)

    def change_account(self, actor: str, change_id: str, *, display_name: str | None = None,
                       roles: Iterable[str] | None = None, active: bool | None = None):
        """Create or update the account a ``user_access`` change targets."""
        change = self._applying(actor, change_id)
        out = self.access.apply_account_change(user_id=change.target_id, change=change,
                                               display_name=display_name, roles=roles,
                                               active=active)
        self.changes.mark_applied(change_id)
        return out

    # ----- recipes, limits, models, controllers, holds -----

    def draft_recipe(self, actor: str, **draft):
        """Create the next draft version of a recipe. A draft cannot run."""
        self.access.check(actor, "draft_recipe", draft.get("recipe_id", ""))
        return self.recipes.create_draft(created_by=actor, **draft)

    def release_recipe(self, actor: str, recipe_id: str, version: int, change_id: str):
        out = self.recipes.release(recipe_id, version, self._applying(actor, change_id))
        self.changes.mark_applied(change_id)
        self._rebase(recipe_id)
        return out

    def rollback_recipe(self, actor: str, recipe_id: str, change_id: str):
        out = self.recipes.rollback(recipe_id, self._applying(actor, change_id))
        self.changes.mark_applied(change_id)
        self._rebase(recipe_id)
        return out

    def retire_recipe(self, actor: str, recipe_id: str, change_id: str):
        out = self.recipes.retire(recipe_id, self._applying(actor, change_id))
        self.changes.mark_applied(change_id)
        return out

    def set_adjustment_limits(self, actor: str, recipe_id: str,
                              max_offset: Mapping[str, float], change_id: str):
        out = self.recipes.set_limits(recipe_id, max_offset, self._applying(actor, change_id))
        self.changes.mark_applied(change_id)
        self._rebase(recipe_id)
        return out

    def set_control_limits(self, actor: str, change_id: str, **limits):
        """Approve SPC limits. The chart ID is the change request's target."""
        change = self._applying(actor, change_id)
        out = self.spc.set_limits(chart_id=change.target_id, change=change, **limits)
        self.changes.mark_applied(change_id)
        self._replay_chart()
        return out

    def fit_fdc(self, actor: str, tool_id: str, recipe_id: str, change_id: str):
        """Fit the anomaly model from the baseline collected so far.

        The change request's target must be ``<tool>|<recipe>|<n>`` where n is
        the number of baseline runs now collected, so the approver states which
        runs the model was built from.
        """
        n = self.fdc.baseline_size(tool_id, recipe_id)
        change = self._applying(actor, change_id)
        expected = f"{tool_id}|{recipe_id}|{n}"
        if (change.target_kind, change.target_id) != (FDC_MODEL_KIND, expected):
            raise SiteError(f"change {change_id!r} must be {FDC_MODEL_KIND} {expected!r}")
        model = self.fdc.fit(tool_id, recipe_id)
        self.changes.mark_applied(change_id)
        self._baseline_warned.discard((tool_id, recipe_id))
        return model

    def refit_target(self, tool_id: str, recipe_id: str, runs: int) -> str:
        """The ``fdc_model`` target that would refit from the ``runs`` most recent runs.

        Propose and approve a change with this target, then call
        :meth:`refit_fdc`. The target names the newest run, so the approver
        states exactly which runs the model is built from.
        """
        items = self._recent_trace_runs(tool_id, recipe_id, runs)
        if len(items) < runs:
            raise SiteError(f"only {len(items)} runs of {tool_id!r} / {recipe_id!r} have "
                            f"stored traces; {runs} needed")
        return f"{tool_id}|{recipe_id}|last:{runs}:{items[-1][0].run_id}"

    def refit_fdc(self, actor: str, tool_id: str, recipe_id: str, runs: int, change_id: str):
        """Refit the anomaly model from the most recent runs, under an approved change.

        Use it when many runs go unjudged because setpoints moved past the old
        baseline. The runs must be healthy: check them before approving.
        """
        change = self._applying(actor, change_id)
        expected = self.refit_target(tool_id, recipe_id, runs)
        if (change.target_kind, change.target_id) != (FDC_MODEL_KIND, expected):
            raise SiteError(f"change {change_id!r} must be {FDC_MODEL_KIND} {expected!r}")
        model = self.fdc.refit(tool_id, recipe_id,
                               self._recent_trace_runs(tool_id, recipe_id, runs))
        self.changes.mark_applied(change_id)
        self._baseline_warned.discard((tool_id, recipe_id))
        return model

    def _recent_trace_runs(self, tool_id: str, recipe_id: str, n: int,
                           ending_at: str | None = None) -> list:
        """Up to ``n`` most recent runs with stored traces, oldest first, as
        (run, trace reference, samples); optionally ending at a given run."""
        out = []
        started = ending_at is None
        for run in reversed(self.collection.runs(tool_id=tool_id, recipe_id=recipe_id)):
            if not started:
                started = run.run_id == ending_at
                if not started:
                    continue
            for ref in self.collection.traces(run.run_id):
                if self.traces.has(ref):
                    out.append((run, ref, self.traces.get(ref)))
                    break
            if len(out) >= n:
                break
        return list(reversed(out))

    def attach_controller(self, actor: str, tool_id: str, recipe_id: str,
                          config: ControllerConfig) -> OnlineController:
        """Put a controller on one tool and recipe, and keep it across restarts.

        It only acts while a standing approval for automatic adjustments by
        ``control`` is in force. Its estimate is rebuilt from the runs already
        collected.
        """
        self.access.check(actor, "attach_controller", f"{tool_id}|{recipe_id}")
        ctrl = self._attach(tool_id, recipe_id, config)
        self._controller_log.append(ControllerSetting(
            tool_id=tool_id, recipe_id=recipe_id, settings=controller_settings_json(config),
            attached_by=actor, attached_at=self.clock()))
        return ctrl

    def detach_controller(self, actor: str, tool_id: str, recipe_id: str) -> None:
        """Take a controller off. The tool keeps its last accepted adjustment."""
        self.access.check(actor, "attach_controller", f"{tool_id}|{recipe_id}")
        if (tool_id, recipe_id) not in self.controllers:
            raise SiteError(f"no controller on {tool_id!r} / {recipe_id!r}")
        del self.controllers[(tool_id, recipe_id)]
        self._controller_log.append(ControllerSetting(
            tool_id=tool_id, recipe_id=recipe_id, settings="{}", attached_by=actor,
            attached_at=self.clock(), active=False))

    def _attach(self, tool_id: str, recipe_id: str, config: ControllerConfig) -> OnlineController:
        if tool_id not in self.tools:
            raise SiteError(f"unknown tool {tool_id!r}")
        recipe = self.recipes.released(recipe_id)
        limits = self.recipes.limits(recipe_id)
        if recipe is None or limits is None:
            raise SiteError(f"recipe {recipe_id!r} needs a released version and adjustment "
                            "limits before a controller can be attached")
        ctrl = OnlineController(recipe, self.tools[tool_id], limits, config)
        self.controllers[(tool_id, recipe_id)] = ctrl
        for run in self.collection.runs(tool_id=tool_id, recipe_id=recipe_id,
                                        limit=CONTROLLER_REPLAY_RUNS):
            self._feed_controller(ctrl, run.run_id)
        return ctrl

    def _reattach_controllers(self) -> None:
        latest: dict[tuple[str, str], ControllerSetting] = {}
        for record in self._controller_log.find(ControllerSetting):
            latest[(record.tool_id, record.recipe_id)] = record
        for (tool_id, recipe_id), setting in latest.items():
            if not setting.active:
                continue
            try:
                self._attach(tool_id, recipe_id, controller_config_from_json(setting.settings))
            except (SiteError, ValueError) as exc:
                self._alarm(Alarm(
                    alarm_id=f"RT-REATTACH-{tool_id}-{recipe_id}-{len(self.events):06d}",
                    source="runtime", severity=Severity.CRITICAL, raised_at=self.clock(),
                    message=f"controller for {tool_id}/{recipe_id} could not be re-attached: "
                            f"{exc}", tool_id=tool_id))

    def release_hold(self, actor: str, hold_id: str, *, note: str):
        self.access.check(actor, "release_hold", hold_id)
        hold = self.holds.release(hold_id, by=actor, note=note)
        if not self.holds.active(hold.tool_id):
            self._tell_hold(hold.tool_id, False)
        return hold

    def _tell_hold(self, tool_id: str, held: bool) -> None:
        """Pass a hold (or its release) to equipment that can take one, at once.

        ``process_next`` passes it again before each dispatch, so if the
        station cannot be reached now it gets the hold then.
        """
        eq = self.equipment.get(tool_id)
        if eq is None or not hasattr(eq, "set_hold"):
            return
        try:
            eq.set_hold(held)
        except Exception as exc:              # noqa: BLE001 - retried at the next dispatch
            self.events.append(f"could not pass the {'hold' if held else 'release'} "
                               f"to {tool_id}: {exc}")

    # ----- serialized units -----

    def ingest_line(self, actor: str, records):
        """Records sent by a line system or test station (an account with
        ``feed_line``): units, runs, component links, test results, defects,
        lots, measurements. Returns the collection report."""
        from mfg_collection import ACCEPTED_TYPES
        self.access.check(actor, "feed_line", "line")
        records = list(records)
        wrong = sorted({type(r).__name__ for r in records if not isinstance(r, ACCEPTED_TYPES)})
        if wrong:
            raise SiteError(f"the line feed does not take {wrong} records")
        return self.collection.ingest(records)

    def close_defect(self, actor: str, defect_id: str, *, status: str, note: str = ""):
        """Record that a defect was repaired, scrapped or was a false call."""
        from mfg_contracts import Defect, DefectStatus
        self.access.check(actor, "repair_units", defect_id)
        current = self._logs["collection"].latest(Defect, defect_id=defect_id)
        if current is None:
            raise SiteError(f"no defect {defect_id!r}")
        if current.status is not DefectStatus.OPEN:
            raise SiteError(f"defect {defect_id!r} is already {current.status.value}")
        closed = dataclasses.replace(current, status=DefectStatus(status), closed_by=actor,
                                     closed_at=max(self.clock(), current.found_at), note=note)
        report = self.collection.ingest([closed])
        if report.refused:
            raise SiteError(report.refused[0][1])
        return closed

    def line_yield(self, *, limit: int = 5000, by: str = "tool_id") -> dict:
        """Yield from the most recent test results: per station, rolled
        throughput, and the defect Pareto."""
        from mfg_quality import defect_pareto, rolled_throughput_yield, station_yields
        from mfg_contracts import Defect
        results = self.collection.test_results(limit=limit)
        yields = station_yields(results, by=by)
        defects = self._logs["collection"].current(Defect, newest_first=True, limit=limit)
        return {"stations": yields, "rolled_throughput_yield":
                rolled_throughput_yield(yields.values()) if yields else None,
                "pareto": defect_pareto(defects), "results_used": len(results)}

    # ----- maintenance tickets -----

    def open_ticket(self, actor: str, *, title: str, asset_id: str, priority: int):
        self.access.check(actor, "open_ticket", asset_id)
        return self.tickets.open(title=title, asset_id=asset_id, priority=priority,
                                 opened_by=actor)

    def start_ticket(self, actor: str, ticket_id: str):
        self.access.check(actor, "work_tickets", ticket_id)
        return self.tickets.start(ticket_id, assignee=actor)

    def close_ticket(self, actor: str, ticket_id: str, *, resolution: str,
                     cancelled: bool = False):
        self.access.check(actor, "work_tickets", ticket_id)
        return self.tickets.close(ticket_id, resolution=resolution, cancelled=cancelled)

    # ----- quality -----

    def receive_material(self, actor: str, lot: MaterialLot,
                         certificate: Iterable[CertificateValue] = ()) -> MaterialLot:
        """Record a received material lot and its supplier certificate values."""
        self.access.check(actor, "receive_material", lot.material_lot_id)
        q = self._logs["quality"]
        if q.latest(MaterialLot, material_lot_id=lot.material_lot_id) is not None:
            raise SiteError(f"material lot {lot.material_lot_id!r} is already recorded")
        certificate = list(certificate)
        wrong = [c.parameter for c in certificate if c.material_lot_id != lot.material_lot_id]
        if wrong:
            raise SiteError(f"certificate values {wrong} are for another material lot")
        q.append(lot, *certificate)
        return lot

    def inspect_material(self, actor: str, material_lot_id: str, spec: MaterialSpec,
                         measurements: Iterable[Measurement]) -> QualityDisposition:
        """Record our measurements of a material lot and decide accept, hold or reject."""
        self.access.check(actor, "inspect_material", material_lot_id)
        q = self._logs["quality"]
        lot = q.latest(MaterialLot, material_lot_id=material_lot_id)
        if lot is None:
            raise SiteError(f"no material lot {material_lot_id!r}; receive it first")
        measurements = list(measurements)
        wrong = [m.measurement_id for m in measurements if m.lot_id != material_lot_id]
        if wrong:
            raise SiteError(f"measurements {wrong} are for another lot")
        if measurements:
            q.append(*measurements)
        decision = inspect_material(
            lot, spec, q.find(CertificateValue, material_lot_id=material_lot_id),
            q.find(Measurement, lot_id=material_lot_id), decided_by=actor,
            decided_at=self.clock())
        q.append(decision)
        return decision

    def release_lot(self, actor: str, lot_id: str,
                    final_specs: dict[str, ParameterSpec] | None = None) -> QualityDisposition:
        """Decide whether a finished product lot may ship, and record the decision.

        Without ``final_specs`` the specification limits of the approved SPC
        charts that apply to the lot's runs are used.
        """
        self.access.check(actor, "release_lot", lot_id)
        self.collection.lot(lot_id)
        runs = self.collection.lot_history(lot_id)
        if final_specs is None:
            final_specs = {}
            for lim in self.spc.charts():
                if lim.source != "measurement" or (lim.lsl is None and lim.usl is None):
                    continue
                if any(lim.matches(lim.parameter, r.tool_id, r.recipe_id) for r in runs):
                    final_specs[lim.parameter] = ParameterSpec(lsl=lim.lsl, usl=lim.usl)
            if not final_specs:
                raise SiteError(f"lot {lot_id!r} has no final specifications: give them, "
                                "or approve SPC charts with specification limits")
        alarms = [a for r in runs for log in (self._logs["spc"], self._alarm_log)
                  for a in log.find(Alarm, run_id=r.run_id)]
        decision = release_lot(lot_id, runs, self.collection.measurements(lot_id=lot_id),
                               alarms, self.holds.all(), final_specs, decided_by=actor,
                               decided_at=self.clock())
        self._logs["quality"].append(decision)
        return decision

    def material_lot(self, material_lot_id: str) -> MaterialLot:
        lot = self._logs["quality"].latest(MaterialLot, material_lot_id=material_lot_id)
        if lot is None:
            raise SiteError(f"no material lot {material_lot_id!r}")
        return lot

    def dispositions(self, subject_id: str) -> list[QualityDisposition]:
        """Every quality decision on a material or product lot, oldest first."""
        return self._logs["quality"].find(QualityDisposition, subject_id=subject_id)

    def record_complaint(self, actor: str, complaint: Complaint) -> Complaint:
        self.access.check(actor, "record_complaint", complaint.complaint_id)
        q = self._logs["quality"]
        if q.latest(Complaint, complaint_id=complaint.complaint_id) is not None:
            raise SiteError(f"complaint {complaint.complaint_id!r} is already recorded")
        q.append(complaint)
        return complaint

    def complaints(self, limit: int = 50) -> list[Complaint]:
        return self._logs["quality"].find(Complaint, newest_first=True, limit=limit)

    def investigate_complaint(self, complaint_id: str) -> ComplaintReport:
        complaint = self._logs["quality"].latest(Complaint, complaint_id=complaint_id)
        if complaint is None:
            raise SiteError(f"no complaint {complaint_id!r}")
        return investigate(complaint, Genealogy(self._genealogy_records(complaint.lot_ids)))

    def lot_trace(self, lot_id: str) -> LotTrace:
        """What touched a product lot: runs, recipes, adjustments, changes, alarms, materials."""
        self.collection.lot(lot_id)
        return Genealogy(self._genealogy_records([lot_id])).trace(lot_id)

    def supplier_scores(self) -> dict[str, SupplierScore]:
        q = self._logs["quality"]
        return supplier_scorecard(q.find(MaterialLot), q.find(QualityDisposition),
                                  q.find(CertificateValue), q.find(Measurement))

    def _genealogy_records(self, lot_ids) -> list[Record]:
        """Only the records a genealogy of these lots needs, looked up, not scanned."""
        found: dict[tuple, Record] = {}

        def add(r):
            if r is not None:                      # one copy per record identity
                found.setdefault((type(r).__name__, *index_of(r)), r)

        materials = set()
        for lot_id in lot_ids:
            for run in self.collection.lot_history(lot_id):
                add(run)
                if run.adjustment_id:
                    adj = self._logs["recipes"].latest(RecipeAdjustment,
                                                       adjustment_id=run.adjustment_id)
                    add(adj)
                    if adj is not None:
                        add(self._logs["changes"].latest(ChangeRequest, change_id=adj.change_id))
                for log in (self._logs["spc"], self._alarm_log):
                    for a in log.find(Alarm, run_id=run.run_id):
                        add(a)
                for use in self.collection.material_uses(run.run_id):
                    add(use)
                    materials.add(use.material_lot_id)
        for ml in materials:
            add(self._logs["quality"].latest(MaterialLot, material_lot_id=ml))
            for use in self._logs["collection"].find(MaterialUse, material_lot_id=ml):
                add(use)
                add(self._logs["collection"].latest(Run, run_id=use.run_id))
        return list(found.values())

    # =================================================================
    # The automatic loop
    # =================================================================

    def tick(self, now: datetime | None = None) -> int:
        """Collect what equipment has reported by ``now``. Returns records accepted."""
        now = now or self.clock()
        accepted = 0
        for eq in self.equipment.values():
            try:
                polled = eq.poll(now)
            except Exception as exc:          # noqa: BLE001 - one station must not stop the rest
                if eq.tool_id not in self.equipment_down:
                    self.equipment_down[eq.tool_id] = str(exc)
                    self._alarm(Alarm(
                        alarm_id=f"RT-EQUIP-{eq.tool_id}-{now:%Y%m%dT%H%M%S%f}",
                        source="runtime", severity=Severity.WARNING, raised_at=now,
                        tool_id=eq.tool_id, message=f"equipment unreachable: {exc}"))
                continue
            if self.equipment_down.pop(eq.tool_id, None) is not None:
                self.events.append(f"{eq.tool_id} reachable again")
            report = self.collection.ingest(polled)
            accepted += len(report.accepted)
            for record, reason in report.refused:
                self._alarm(Alarm(
                    alarm_id=f"RT-REFUSED-{len(self.events):06d}", source="runtime",
                    severity=Severity.WARNING, message=f"collection refused a record: {reason}",
                    raised_at=now, tool_id=eq.tool_id))
        for alarm in self.spc.flush(now):              # fail-share windows that have ended
            self._react(alarm)
        return accepted

    def process_next(self, tool_id: str, recipe_id: str) -> Dispatch | None:
        """Run the next waiting lot on a tool. Returns what was dispatched.

        For a station that runs by itself (``eq.autonomous``, such as an
        assembly cell), there is no lot to hand over: the released recipe and
        any adjustment are pushed to it instead, and it reports its cycles.
        A hold is passed to equipment that can take one (``eq.set_hold``), so
        the station itself stops.
        """
        eq = self.equipment.get(tool_id)
        if eq is None:
            raise SiteError(f"no equipment adapter for tool {tool_id!r}")
        held = bool(self.holds.active(tool_id))
        if hasattr(eq, "set_hold"):
            eq.set_hold(held)
        if held:
            raise ToolOnHold(f"tool {tool_id!r} is on hold: "
                             + "; ".join(h.reason for h in self.holds.active(tool_id)))
        if getattr(eq, "autonomous", False):
            self._adjust_station(tool_id, recipe_id)
            dispatch = self.recipes.dispatch(tool_id, recipe_id)
            eq.process(dispatch)
            return dispatch
        nxt = eq.next_lot()
        if nxt is None:
            return None
        lot, incoming = nxt
        self.collection.ingest([lot, *incoming])
        ctrl = self.controllers.get((tool_id, recipe_id))
        if ctrl is not None and self.changes.standing_approval(ADJUSTMENT_KIND, CONTROL_SOURCE):
            rec = ctrl.recommend({m.parameter: m.mean for m in incoming})
            self._adjust(tool_id, ctrl, rec.offsets)
        dispatch = self.recipes.dispatch(tool_id, recipe_id)
        eq.process(dispatch)
        return dispatch

    def ingest_facility(self, actor: str, readings: Iterable[FacilityReading]) -> list[Alarm]:
        """Judge facility sensor readings sent by a feed account (``feed_facility``).

        Readings are not stored; the alarms they raise are.
        """
        self.access.check(actor, "feed_facility", "facility")
        out = []
        for r in readings:
            for alarm in self.facility.observe(r):
                out.append(alarm)
                if alarm.active:
                    self._react(alarm)
        return out

    def check_facility(self, now: datetime | None = None) -> list[Alarm]:
        alarms = self.facility.check_silent(now or self.clock())
        for a in alarms:
            self._react(a)
        return alarms

    # =================================================================
    # Reading
    # =================================================================

    def alarms(self) -> tuple[Alarm, ...]:
        """Every alarm raised at this site (reads them all; prefer ``recent_alarms``)."""
        return tuple(self.spc.alarms) + tuple(self._alarm_log.find(Alarm))

    def recent_alarms(self, limit: int = 100, severity: Severity | None = None) -> list[Alarm]:
        """The most recent alarms, newest first, from SPC and every other source."""
        pool = self.spc.recent_alarms(limit) + list(self._alarm_log.find(
            Alarm, newest_first=True, limit=limit))
        if severity is not None:
            pool = [a for a in pool if a.severity is severity]
        pool.sort(key=lambda a: a.raised_at, reverse=True)
        return pool[:limit]

    def status(self) -> dict:
        return {
            "holds": [h.hold_id + ": " + h.tool_id + " - " + h.reason for h in self.holds.active()],
            "open_tickets": len(self.tickets.open_tickets()),
            "pending_changes": len(self.changes.pending()),
            "alarms": self._logs["spc"].count(Alarm) + self._alarm_log.count(Alarm),
            "held_records": len(self.collection.held()),
            "subscriber_errors": len(self.collection.subscriber_errors),
            "equipment_down": dict(self.equipment_down),
        }

    def records(self) -> Iterator[Record]:
        """Every stored record at the site, log by log, read lazily."""
        for name in LOG_NAMES:
            yield from self._logs[name]

    # =================================================================
    # Internals
    # =================================================================

    def _adjust(self, tool_id: str, ctrl: OnlineController, offsets: Mapping[str, float]) -> None:
        recipe = ctrl.recipe
        change = self.changes.propose_automatic(
            target_kind=ADJUSTMENT_KIND, target_id=f"ADJ-{self.changes.count() + 1:06d}",
            summary=f"Feedback adjustment for {tool_id} on {recipe.ref}", source=CONTROL_SOURCE)
        adj = RecipeAdjustment(adjustment_id=change.target_id, recipe_id=recipe.recipe_id,
                               recipe_version=recipe.version, tool_id=tool_id, offsets=offsets,
                               source=CONTROL_SOURCE, created_at=self.clock(),
                               change_id=change.change_id)
        try:
            self.recipes.adjust(adj, change)
        except RecipeError as exc:
            # The tool keeps its last accepted adjustment. The change stays
            # approved but unapplied, which shows in the change log.
            self._alarm(Alarm(alarm_id=f"CTRL-{change.change_id}", source=CONTROL_SOURCE,
                              severity=Severity.WARNING, raised_at=self.clock(),
                              message=f"adjustment refused: {exc}", tool_id=tool_id))
            return
        self.changes.mark_applied(change.change_id)

    def _adjust_station(self, tool_id: str, recipe_id: str) -> None:
        """Adjust a station that runs by itself, once per new run learned from.

        Such a station is dispatched on a timer, not per lot, so adjusting on
        every dispatch would file a change each time with nothing new learned.
        Until its controller has learned from a run, the recipe runs as
        released. A station has no incoming lot, so there is no feedforward.
        """
        ctrl = self.controllers.get((tool_id, recipe_id))
        if ctrl is None or ctrl.observed == 0:
            return
        mark = (id(ctrl), ctrl.observed)
        if self._adjusted_after.get((tool_id, recipe_id)) == mark:
            return
        if not self.changes.standing_approval(ADJUSTMENT_KIND, CONTROL_SOURCE):
            return
        self._adjust(tool_id, ctrl, ctrl.recommend().offsets)
        self._adjusted_after[(tool_id, recipe_id)] = mark

    def _rebase(self, recipe_id: str) -> None:
        recipe, limits = self.recipes.released(recipe_id), self.recipes.limits(recipe_id)
        if recipe is None or limits is None:
            return
        for (tool_id, rid), ctrl in self.controllers.items():
            if rid == recipe_id:
                ctrl.rebase(recipe, limits)

    def _alarm(self, alarm: Alarm) -> None:
        self._alarm_log.append(alarm)
        self.events.append(f"alarm {alarm.alarm_id}: {alarm.message}")

    def _react(self, alarm: Alarm) -> None:
        tool = alarm.tool_id
        if (alarm.severity is Severity.CRITICAL and alarm.source in self.hold_sources
                and tool in self.tools and not self.holds.active(tool)):
            hold = self.holds.place(tool, reason=alarm.message, placed_by=alarm.source,
                                    alarm_id=alarm.alarm_id)
            self.events.append(f"{hold.hold_id} placed on {tool} by {alarm.source}")
            self._tell_hold(tool, True)
        if (alarm.source in self.ticket_sources and tool is not None
                and alarm.severity is not Severity.INFO):
            ticket = self.tickets.from_alarm(alarm)
            self.events.append(f"{ticket.ticket_id} for {tool} (priority {ticket.priority})")

    def _feed_controller(self, ctrl: OnlineController, run_id: str) -> None:
        """Give a controller one run's outputs, once all of them have arrived."""
        if run_id in self._observed:
            return
        run = self.collection.run(run_id)
        values: dict[str, float | None] = {}
        wanted = ctrl.outputs_from("measurement")
        if wanted:
            meas = {m.parameter: m.mean for m in self.collection.measurements(run_id=run_id)}
            if not set(wanted) <= set(meas):
                return                               # wait for the rest of the results
            values.update((o, meas[o]) for o in wanted)
        for o in ctrl.outputs_from("test_value"):
            found = self._run_test_value(run, o)
            if found is _WAITING:
                return
            if found is _RETEST:
                # Shows the repair, not the process: skipped once, not at
                # every result of the run.
                self._observed.add(run_id)
                ctrl.skipped.append((run_id, "retest run"))
                return
            values[o] = found
        incoming = {m.parameter: m.mean for m in self.collection.incoming(run.lot_id)}
        if ctrl.observe_values(run, values, incoming):
            self._observed.add(run_id)

    def _run_test_value(self, run: Run, test_name: str):
        """Mean first-attempt value of one test over a run's units.

        ``_WAITING`` until every unit the run names has a first-attempt
        result for the test; ``_RETEST`` if it is a retest run (its results
        are later attempts); None if none of them has a value or the run
        names no units, so the controller skips the run.
        """
        if not run.unit_ids:
            return None
        values = []
        for unit_id in run.unit_ids:
            of_run = [r for r in self.collection.test_results(unit_id=unit_id,
                                                              test_name=test_name)
                      if r.run_id == run.run_id]
            firsts = [r for r in of_run if r.attempt == 1]
            if of_run and not firsts:
                return _RETEST
            if not firsts:
                return _WAITING
            if firsts[-1].value is not None:
                values.append(firsts[-1].value)
        return sum(values) / len(values) if values else None

    def _on_record(self, record: Record) -> None:
        if isinstance(record, Measurement):
            run = self.collection.run(record.run_id) if record.run_id else None
            for alarm in self.spc.observe(record, run):
                self._react(alarm)
            if run is not None:
                ctrl = self.controllers.get((run.tool_id, run.recipe_id))
                if ctrl is not None:
                    self._feed_controller(ctrl, run.run_id)
        elif isinstance(record, TestResult):
            run = self.collection.run(record.run_id) if record.run_id else None
            for alarm in self.spc.observe_test(record, run):
                self._react(alarm)
            if run is not None:
                ctrl = self.controllers.get((run.tool_id, run.recipe_id))
                if ctrl is not None and record.test_name in ctrl.outputs_from("test_value"):
                    self._feed_controller(ctrl, run.run_id)
        elif isinstance(record, TraceRef):
            eq = self.equipment.get(record.tool_id)
            if eq is None:
                return
            samples = eq.samples(record)
            self.traces.put(record, samples)
            run = self.collection.run(record.run_id)
            alarm = self.fdc.observe(run, record, samples)
            if alarm is not None:
                self._react(alarm)
            self._check_fdc_baseline(run)

    def _check_fdc_baseline(self, run) -> None:
        """Warn once when too many recent runs could not be judged."""
        key = (run.tool_id, run.recipe_id)
        share = self.fdc.unjudged_share(*key)
        if share is None or share < FDC_UNJUDGED_WARN or key in self._baseline_warned:
            return
        self._baseline_warned.add(key)
        alarm = Alarm(
            alarm_id=f"FDC-BASELINE-{run.run_id}", source="fdc", severity=Severity.WARNING,
            raised_at=run.ended_at, tool_id=run.tool_id, run_id=run.run_id,
            parameter="baseline",
            message=(f"{run.tool_id} / {run.recipe_id}: {share:.0%} of the last "
                     f"{self.fdc.window} runs used setpoints outside the anomaly model's "
                     "baseline and were not judged; refit it from recent healthy runs"))
        self._alarm(alarm)
        self._react(alarm)

    def _replay_test_chart(self, limits) -> None:
        """Feed one test-result chart its recent results again, in arrival order.

        A fail-share chart gets its most recent ``max_points`` windows and
        the open one; the oldest window read is left out unless every result
        was read, because it may be only partly read.
        """
        fail_share = limits.source == "test_fail_share"
        n = self.spc.max_points * (20 if fail_share else 1)
        runs: dict[str, Run] = {}

        def run_of(r):
            if not r.run_id:
                return None
            if r.run_id not in runs:
                runs[r.run_id] = self.collection.run(r.run_id)
            return runs[r.run_id]

        while True:
            recent = self.collection.test_results(test_name=limits.parameter,
                                                  tool_id=limits.tool_id, limit=n)
            matching = [r for r in recent if r.attempt == 1 and (
                limits.recipe_id is None or getattr(run_of(r), "recipe_id", None)
                == limits.recipe_id)]
            read_all = len(recent) < n
            if fail_share:
                starts = {window_start(r.tested_at, limits.window_minutes) for r in matching}
                if read_all or len(starts) > self.spc.max_points + 1:
                    break
            elif read_all or sum(r.value is not None for r in matching) >= self.spc.max_points:
                break
            n *= 4
        if fail_share and not read_all and matching:
            oldest = min(window_start(r.tested_at, limits.window_minutes) for r in matching)
            matching = [r for r in matching
                        if window_start(r.tested_at, limits.window_minutes) > oldest]
        for r in matching:
            self.spc.observe_test(r, run_of(r), only=(limits.chart_id,))

    def _replay_chart(self) -> None:
        """Feed each chart its most recent points again (at most ``max_points``)."""
        wanted: dict[str, Measurement] = {}
        for limits in self.spc.charts():
            if limits.source != "measurement":
                self._replay_test_chart(limits)
                continue
            n = self.spc.max_points
            while True:
                recent = self.collection.measurements(parameter=limits.parameter, limit=n)
                matching = []
                for m in reversed(recent):                     # newest first
                    run = self.collection.run(m.run_id) if m.run_id else None
                    if run is None and (limits.tool_id or limits.recipe_id):
                        continue
                    if run is not None and not limits.matches(m.parameter, run.tool_id,
                                                              run.recipe_id):
                        continue
                    matching.append(m)
                    if len(matching) >= self.spc.max_points:
                        break
                if len(matching) >= self.spc.max_points or len(recent) < n:
                    break
                n *= 4
            for m in matching:
                wanted[m.measurement_id] = m
        for m in sorted(wanted.values(), key=lambda m: (m.measured_at, m.measurement_id)):
            run = self.collection.run(m.run_id) if m.run_id else None
            self.spc.observe(m, run)

    def _replay(self) -> None:
        """Rebuild chart points and anomaly models from stored records.

        Only what is needed is read: the recent points of each chart, and the
        baseline runs of each anomaly model. Alarm IDs are deterministic, so
        replaying raises nothing new, and no holds or tickets are created.
        """
        self._replay_chart()
        fits, refits = {}, {}
        for c in self.changes.all(ChangeStatus.APPLIED, target_kind=FDC_MODEL_KIND):
            tool_id, recipe_id, spec = c.target_id.rsplit("|", 2)
            key = (tool_id, recipe_id)
            if spec.startswith("last:"):
                _, n, last = spec.split(":", 2)
                refits[key] = (int(n), last)
            else:
                fits[key] = int(spec)
                refits.pop(key, None)              # a later first fit replaces a refit
        for tool_id in self.tools:
            # Baselines are the first runs of each recipe on the tool, so the
            # oldest traces are the ones to read.
            limit = self.fdc.max_baseline * max(1, len(self.recipes.recipe_ids()))
            for record in self.collection.trace_refs(tool_id=tool_id, limit=limit):
                run = self.collection.run(record.run_id)
                key = (run.tool_id, run.recipe_id)
                if self.fdc.is_fitted(*key) or not self.traces.has(record):
                    continue
                # A baseline not yet fitted is rebuilt too, so collection carries
                # on across restarts instead of starting again.
                self.fdc.observe(run, record, self.traces.get(record))
                if key in fits and self.fdc.baseline_size(*key) == fits[key]:
                    self.fdc.fit(*key)
        for (tool_id, recipe_id), (n, last) in refits.items():
            items = self._recent_trace_runs(tool_id, recipe_id, n, ending_at=last)
            if len(items) == n:
                self.fdc.refit(tool_id, recipe_id, items)

def controller_settings_json(config: ControllerConfig) -> str:
    """A controller configuration as a JSON object string."""
    data = {f.name: getattr(config, f.name) for f in dataclasses.fields(config)}
    return json.dumps(data, sort_keys=True, default=dict)    # mappings of any type


def controller_config_from_json(text: str) -> ControllerConfig:
    data = json.loads(text)
    known = {f.name for f in dataclasses.fields(ControllerConfig)}
    unknown = sorted(set(data) - known)
    if unknown:
        raise ValueError(f"unknown controller settings {unknown}")
    return ControllerConfig(**data)


def migrate_to_sqlite(folder) -> dict[str, int]:
    """Copy a site's JSON-lines logs into ``site.db``; return records per log.

    The site must not be open. Each ``<log>.jsonl`` is renamed to
    ``<log>.jsonl.migrated`` once copied, so it is kept but no longer used.
    Refuses if ``site.db`` already holds records.
    """
    from mfg_contracts import read_jsonl
    from .lock import SiteLock
    folder = Path(folder)
    lock = SiteLock(folder)
    lock.acquire()
    try:
        store = SqliteStore(folder / "site.db")
        try:
            if any(len(store.log(n)) for n in LOG_NAMES):
                raise SiteError(f"{folder / 'site.db'} already holds records; not migrating")
            counts = {}
            for name in LOG_NAMES:
                path = folder / f"{name}.jsonl"
                if not path.exists():
                    continue
                batch, total = [], 0
                for record in read_jsonl(path):
                    batch.append(record)
                    if len(batch) >= 1000:
                        store.log(name).append(*batch)
                        total += len(batch)
                        batch = []
                store.log(name).append(*batch)
                counts[name] = total + len(batch)
            for name in counts:
                path = folder / f"{name}.jsonl"
                path.rename(path.with_name(path.name + ".migrated"))
            return counts
        finally:
            store.close()
    finally:
        lock.release()
