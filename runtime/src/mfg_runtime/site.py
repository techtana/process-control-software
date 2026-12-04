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
   pushes them to SPC, anomaly detection and the controllers; controller
   recommendations go back through change management and recipe management
   to the equipment.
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
    fdc_model        <tool_id>|<recipe_id>|<number of baseline runs>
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
from mfg_contracts import (Alarm, ChangeStatus, ControllerSetting, FacilityReading, JsonlLog,
                           Measurement, RecipeAdjustment, Record, Severity, SqliteStore,
                           ToolDef, TraceRef)
from mfg_facility import FacilityMonitor
from mfg_fdc import FdcMonitor
from mfg_maintenance import TicketQueue
from mfg_recipe import ADJUSTMENT_KIND, Dispatch, RecipeError, RecipeManager
from mfg_spc import SpcMonitor
from mfg_traces import TraceStore
from r2r_control.online import ControllerConfig, OnlineController

from .equipment import Equipment
from .holds import HoldBoard, ToolOnHold
from .lock import SiteLock

CONTROL_SOURCE = "control"
FDC_MODEL_KIND = "fdc_model"

#: The named logs of a site.
LOG_NAMES = ("access", "changes", "recipes", "collection", "spc", "alarms", "holds",
             "tickets", "controllers")
#: Runs replayed into a controller when it is attached or re-attached.
CONTROLLER_REPLAY_RUNS = 500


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
        return model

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
        return self.holds.release(hold_id, by=actor, note=note)

    # =================================================================
    # The automatic loop
    # =================================================================

    def tick(self, now: datetime | None = None) -> int:
        """Collect what equipment has reported by ``now``. Returns records accepted."""
        now = now or self.clock()
        accepted = 0
        for eq in self.equipment.values():
            report = self.collection.ingest(eq.poll(now))
            accepted += len(report.accepted)
            for record, reason in report.refused:
                self._alarm(Alarm(
                    alarm_id=f"RT-REFUSED-{len(self.events):06d}", source="runtime",
                    severity=Severity.WARNING, message=f"collection refused a record: {reason}",
                    raised_at=now, tool_id=eq.tool_id))
        return accepted

    def process_next(self, tool_id: str, recipe_id: str) -> Dispatch | None:
        """Run the next waiting lot on a tool. Returns what was dispatched."""
        if self.holds.active(tool_id):
            raise ToolOnHold(f"tool {tool_id!r} is on hold: "
                             + "; ".join(h.reason for h in self.holds.active(tool_id)))
        eq = self.equipment.get(tool_id)
        if eq is None:
            raise SiteError(f"no equipment adapter for tool {tool_id!r}")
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

    def ingest_facility(self, readings: Iterable[FacilityReading]) -> list[Alarm]:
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
        if (alarm.source in self.ticket_sources and tool is not None
                and alarm.severity is not Severity.INFO):
            ticket = self.tickets.from_alarm(alarm)
            self.events.append(f"{ticket.ticket_id} for {tool} (priority {ticket.priority})")

    def _feed_controller(self, ctrl: OnlineController, run_id: str) -> None:
        if run_id in self._observed:
            return
        run = self.collection.run(run_id)
        meas = self.collection.measurements(run_id=run_id)
        if not set(ctrl.outputs) <= {m.parameter for m in meas}:
            return                                   # wait for the rest of the results
        incoming = {m.parameter: m.mean for m in self.collection.incoming(run.lot_id)}
        if ctrl.observe(run, meas, incoming):
            self._observed.add(run_id)

    def _on_record(self, record: Record) -> None:
        if isinstance(record, Measurement):
            run = self.collection.run(record.run_id) if record.run_id else None
            for alarm in self.spc.observe(record, run):
                self._react(alarm)
            if run is not None:
                ctrl = self.controllers.get((run.tool_id, run.recipe_id))
                if ctrl is not None:
                    self._feed_controller(ctrl, run.run_id)
        elif isinstance(record, TraceRef):
            eq = self.equipment.get(record.tool_id)
            if eq is None:
                return
            samples = eq.samples(record)
            self.traces.put(record, samples)
            alarm = self.fdc.observe(self.collection.run(record.run_id), record, samples)
            if alarm is not None:
                self._react(alarm)

    def _replay_chart(self) -> None:
        """Feed each chart its most recent points again (at most ``max_points``)."""
        wanted: dict[str, Measurement] = {}
        for limits in self.spc.charts():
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
        fits = {}
        for c in self.changes.all(ChangeStatus.APPLIED, target_kind=FDC_MODEL_KIND):
            tool_id, recipe_id, n = c.target_id.rsplit("|", 2)
            fits[(tool_id, recipe_id)] = int(n)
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
