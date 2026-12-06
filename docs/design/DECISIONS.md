# Design decisions

A running log, newest first. Each entry gives the date, the decision, why, any
rejected alternative, and where it is recorded. Entries are never deleted; a
reversed one is marked "Superseded". Dates are commit or PR-merge dates.

Sources: the spec (`design-requirements-specification.md` §13), `CHANGELOG.md`,
[`docs/architecture.md`](../architecture.md),
[`docs/project-closure.md`](../project-closure.md), PR #1, PR #2 and commit
messages.

## 2026-12-05: simulated assembly line (PR #15)

Plan: [simulated assembly line](plans/2026-12-05-simulated-assembly-line.md).

- **Four stations** (assembly, screws, functional test, rework) in a
  subpackage of `mfg_sim`. The work order's measurement for lot release comes
  from functional test, so no audit station. Rejected: a rework bench that is
  not a tool (its repairs would leave no runs), and a fifth audit station.
- **Supplier board data arrives through the line feed,** sent by a
  `line_feed` account, as decided on 2026-12-04, not through a station
  adapter: on a real line it comes from the supplier, not from a machine.
- **After a restart the line resumes from stored counts** (runs per station,
  shipments received), so serials, IDs and tool wear carry on. Rejected:
  tagging IDs with the start time, which would restart wear and break serial
  order. Units in progress at the stop are not resumed.
- **A defect's closure is released by the station that found it,** after
  the open defect, so the collection never sees a closure first. Rejected:
  one release order across all stations, which couples them.
- **A hold reaches equipment as soon as it is placed,** and the release once
  no hold remains on the tool. Before, a self-running station learned of a
  hold only at its next dispatch and kept cycling meanwhile.
- **The controller skips retest runs** (all their results are later
  attempts) instead of waiting for a first attempt that never comes.
- **The screwdriver bit is changed every 1,000 cycles by default.** Wear
  without end would put torque out of any setpoint's reach after about
  2,200 cycles and stop the line for good.
- **A work order's release measurement waits for all its devices** (first
  test, or scrapped before it), not for its last serial, which can arrive
  early or never.
- **Rework backs up into assembly** at `rework_buffer` units (50), large
  enough that one bad work order does not stop the line for hours.
- **A failed supplier feed stops collection for that step,** so no station
  record refers to a board the site lacks; a restart sends missing
  shipments again instead of refusing to start.
- **Faults come as named scenarios** ("quiet", "demo") in configuration; each
  fault's real cause is kept in `LineTruth` so tests can check what the site
  found.

## 2026-12-04: control from station test values (PR #14)

- **Each output says where it comes from** (`output_sources`: measurement or
  station test value), rather than the runtime guessing from whichever record
  arrives, so a name used by both a measurement and a test is never mixed up.
- **A run's value is the mean first-attempt test value over its units,**
  learned from once every unit the run names has a first attempt. Retests
  show the repair, not the process, as on the charts.
- **A self-running station is adjusted once per run learned from,** at the
  next dispatch, not at every dispatch: it is dispatched on a timer, and an
  adjustment per dispatch would file a change with nothing new learned.
  Until the first run is learned from, the recipe runs as released.
- **No feedforward on self-running stations:** they have no incoming lot.
- Rejected: copying test values into `Measurement` records, for the same
  reason as on the charts (every value stored twice).

## 2026-12-04: charts on station results (PR #13)

- **Station test results feed SPC directly,** instead of being copied into
  `Measurement` records: a chart's `source` says what it follows. Copying
  would have stored every value twice.
- **Only first attempts are charted.** A retest after rework shows the repair,
  not the station.
- **Pass/fail is charted as a fail share per fixed time window,** aligned to
  midnight UTC, rather than per fixed count of units. A window's boundaries
  do not depend on where reading starts, so a restart rebuilds the same
  points and raises no duplicate alarms.
- **A window is judged by the exact binomial chance** at the approved share
  (0.135 %, one side of 3σ), not by ±3σ. At low shares and small windows the
  approximation alarms on a single failing unit. Only more failures alarm;
  fewer is good news and must not hold a station.
- **Lot release ignores charts on station results;** it checks measurements
  against specification limits, which station charts are not.
- Left for later: the online controller learning from station test values
  (done the same day, PR #14).

## 2026-12-04: OPC UA station adapter (PR #11)

- **Boards come from an electronics manufacturing service** (owner's
  answer), so the OPC UA adapter comes first and IPC-CFX is dropped. Supplier
  board data arrives through the line feed.
- **Stations run by themselves** (`autonomous`): the runtime pushes the
  released recipe and holds to them instead of handing over lots, and
  collects their cycles.
- **A site hold is written to the station** (a mapped hold node), so a hold
  stops the machine, not just the software.
- **Cycles are detected by a counter, not subscriptions,** so a missed poll
  is counted rather than silently lost. Only the latest cycle's values can be
  read; poll faster than the cycle time.
- **A lot or unit restated by another station is a duplicate,** not a
  conflict: the first one stored stands.
- **One unreachable station does not stop the others;** it raises one alarm
  and reconnects on its own.
- **Every OPC UA client is disconnected and its thread stopped,** including
  after a failed connection; a leftover client thread kept the test process
  from exiting.

## 2026-12-03: consumer-device direction and serialized units (PR #10)

- **Target industry: consumer devices** (owner's decision): electronics
  assembly, robotic and mechanical assembly, test. SECS/GEM is out; the
  interfaces are IPC-CFX for SMT lines and OPC UA for assembly and robot
  stations. Plan: [consumer-device assembly](plans/2026-12-03-consumer-device-assembly.md).
- **Serials, not lots, are the unit of tracking.** New records `Unit`,
  `Assembly`, `TestResult`, `Defect`, `UnitRun`; `Run.unit_ids` names the
  units a run processed. Lots stay, as work orders.
- **A test result must agree with its own limits**, and a test or defect
  naming a run must be for a unit that run processed on the same tool.
- **Yield and attribute charts** (first-pass, rolled throughput, p- and
  u-charts) join the existing continuous SPC rather than replace it.
- **A line feed endpoint** accepts shared records from test stations, so a
  line can be connected before an equipment adapter exists.

## 2026-12-03: anomaly baseline refresh (PR #9)

- **Warn, then refit under change control.** When a quarter of recent runs go
  unjudged the site raises a warning that opens a ticket; it does not refit
  by itself, because a refit on runs that hide a slow fault would teach the
  model the fault. A person approves the exact runs (the change target names
  the newest run).
- **Refits use the most recent runs that have stored traces.** On restart
  the same runs are found again from the change target.

## 2026-12-03: control toolkit known issues (PR #8)

- **Identification leaves out rows with missing inputs** and records how
  many, rather than imputing values. Rejected: imputation, which would invent
  knob settings the process never saw.
- **A baseline uncertainty is one systematic draw per sample** for a
  time-varying `u0`, the same as for a fixed one.
- **Still open:** the gain-mismatch bias under feedback, the planner's weak
  use of the gap when called directly, and the unit-dependent tuning verdict.
  Each needs its own investigation.

## 2026-12-03: operations workflows in the service (PR #7)

- **Tickets, the facility feed and quality are reachable from the service**,
  each behind its own permission (`open_ticket`, `work_tickets`,
  `feed_facility`, `receive_material`, `inspect_material`, `release_lot`,
  `record_complaint`). Before this the modules existed but nobody could use
  them through the service.
- **A sensor feed is a system account** with the `facility_feed` role, not an
  unauthenticated endpoint. (This replaces the 2026-12-02 decision that
  readings need no account.)
- **Lot release defaults to the specification limits of approved SPC
  charts,** so the specs that decide a release are themselves under change
  control. Without such charts the release is refused unless specs are given.
- **Quality records live in a new `quality` log** (material lots,
  certificates, our measurements of material, dispositions, complaints).
- **Genealogy reads only the records it needs** (by lookups), not the whole
  site.

## 2026-12-03: SQLite storage (PR #6)

- **One SQLite database per site** (owner's choice), holding every module's
  named log. Rejected for now: PostgreSQL, which adds a server to run and is
  only needed for several writing servers.
- **Modules look records up instead of loading logs.** Every store (memory,
  JSON lines, SQLite) answers the same `find` / `latest` / `count` /
  `current` / `distinct` lookups on declared index fields, so modules have one
  code path and tests still run on memory stores. Opening a site reads only
  what it needs: recent chart points, anomaly baselines, the last 500 runs per
  controller.
- **Old file-based sites must be migrated** (`migrate-storage`) before the
  service opens them, rather than silently starting an empty database beside
  them.
- **Backups use SQLite's online backup** from a separate read-only
  connection, so they are consistent and need no downtime.

## 2026-12-02: site service (PR #5)

- **One service process owns a site folder,** with one lock around the
  runtime and an operating-system lock on the folder. Rejected: several
  workers, which the single-writer logs cannot support.
- **Generic OpenID Connect, written on httpx2 and joserfc.** Owner's choice of
  OIDC; Authlib dropped because its HTTP integration is deprecated in the
  installed version. Roles come only from suite accounts, never from the
  provider's groups.
- **Server-rendered pages without a JavaScript framework** (owner's choice);
  engineering set-up stays in the API.
- **Controllers are stored and re-attached on start** (`ControllerSetting`
  record), so a restart never silently stops control.
- **The online controller does not move before its first measurement.** It
  previously drove setpoints to their limits on the first lot.
- **Shutdown collects what equipment already reported** before releasing the
  site folder.

## 2026-12-02: users and roles (PR #4; [plan](plans/2026-12-02-users-and-roles.md))

- **Permissions are checked in the runtime, not in the modules.** Modules
  stay role-agnostic and replaceable; the runtime checks every person's
  action against `mfg_access` and records refusals as `AccessDenied`.
  Recorded in the scope plan, "Before a real line", item 2.
- **The library does not authenticate.** The caller (the future service,
  behind single sign-on) passes an already-authenticated user ID. Rejected:
  storing passwords, which the suite should never hold.
- **Account changes are `user_access` change requests;** nobody decides or
  applies a change to their own account, and administrators hold no process
  rights.
- **Bootstrap needs at least two administrators,** found while writing the
  tests: with one, no account could ever be added, because nobody approves
  their own proposal.
- **Facility readings need no account.** They are a data feed, not a
  person's action. (The plan had an `ingest_facility` permission; dropped.)
  *Superseded by 2026-12-03 (PR #7): a feed uses a `facility_feed` account.*
- **System names cannot be accounts,** so a system can never release a hold
  or approve a change under its own name.
- **The runtime's people-facing methods take `actor` first.** This breaks
  the 0.1.0 runtime call signatures (`release_hold(by=...)` is now
  `release_hold(actor, ...)`).
- **Interface for the first real tool: not decided** (asked 2026-12-02).

## 2026-12-02: steps 2 to 7 of the scope plan (PR #4)

- **A runtime project is the only code that imports modules.** It looks up
  change requests by ID in the change log instead of accepting records, so a
  change cannot be faked by building one. Rejected: letting modules call each
  other, which would break replaceability.
- **Systems may hold a tool; only people may release it,** with a note. SPC
  and anomaly critical alarms hold; facility alarms never do, because this
  software is not a safety system.
- **Anomaly models judge only runs like their baseline.** Runs with setpoints
  outside it are reported as not judged. Rejected: extrapolating the setpoint
  correction, which gave readings up to 1,000 times the limit on healthy runs.
- **T² alone when fewer than three directions are left for SPE,** which
  otherwise gave 4–12 % false alarms. "max" features are off by default for
  the same reason.
- **Anomaly model fits and SPC limits are change requests,** so the baseline
  behind every alarm is approved and traceable. The fit's `target_id` names
  the number of baseline runs, so it can be rebuilt on restart.
- **Information alarms do not open tickets.** Only warnings and critical
  alarms do.
- **The online controller lives in `r2r_control.online`,** behind an optional
  extra, so the offline toolkit still installs on Python 3.9 without the
  shared records.
- **The simulated line announces a lot before processing it** (`arrive`), so
  feedforward can use the lot's incoming measurements before the run.
- **Tickets, procurement and inventory stay thin.** The ticket queue forwards
  to the site's system; resources decides allocation and order dates only.
  This answers open decision 3 provisionally; the owner should confirm.
- **One root `requirements-dev.txt` and a root `conftest.py`** let the whole
  repository install and test in one step while each project still installs
  on its own.

## 2026-12-01: scope expansion to the production system (PR #4)

- **Expand the repository from R2R control to a modular production-system
  suite intended to run a real line.** Owner's decision on 2026-12-01. The
  system map is kept as a standing document,
  [`docs/reference-design.md`](../reference-design.md). Rejected: a
  reference design only.
- **Modules communicate through shared records and can be replaced one at a
  time,** because business needs differ between sites. Plan:
  [2026-12-01 scope](plans/2026-12-01-production-system-scope.md).
- **One installable project per module, in one repository.** `contracts/`,
  `sim/` and each folder under `modules/` has its own `pyproject.toml`, so a
  site can install only what it uses. Rejected: one package holding
  everything, because modules could then import each other unnoticed.
- **Shared records are frozen dataclasses on the standard library only.**
  Every module depends on them, so they must not pull in other packages.
  Rejected: pydantic, for the added dependency.
- **A measurement that was not taken is not recorded,** and a measurement
  before any run has no `run_id`; measurements on one lot join on `lot_id`.
  Rejected: a "pre/post" stage flag, because one step's result is the next
  step's feedforward input.
- **The simulated tool refuses unreleased recipes,** and every adjustment
  needs a change request, so the change-management rule is enforced from the
  first test rather than added later.
- **Package names `mfg_contracts` and `mfg_sim` are working names** until the
  owner names the suite.
- **Module state is an append-only log of records.** A change of state is a
  new record, so the log is the audit trail and state is rebuilt by reading
  it. Stored as one JSON-lines file per module for now. Rejected for now: a
  database, until there is more than one writing process.
- **Recipe management takes the approved change request as an argument** and
  checks its status, its exact target and that it is unused. It does not call
  change management, because modules may not import each other.
- **Automatic changes need a standing approval, itself a change request,** in
  force only while applied. Rejected: a flag on the controller, which would
  leave no record of who allowed it.
- **Adjustments are refused, not trimmed, when beyond limits or range,** and
  the tool keeps its last accepted adjustment. Trimming would hide a
  controller that is asking for more than it was approved for.
- **An adjustment holds offsets from the recipe, not from the previous
  adjustment,** so a lost or repeated message cannot make offsets add up.

## 2026-10-26: review follow-up (branch `review-fixes-and-readme`)

- **Rebuild the review fixes on top of 0.3.0, and keep only what 0.3.0 does not
  already fix.** This was the owner's decision on 2026-10-26, after PR #2 was
  found to overlap. 0.3.0 already covered the review's gain-bias and
  inline-confidence findings, so those versions were dropped.
  Plan: [2026-10-25 code review](plans/2026-10-25-code-review-and-fixes.md).
- **Choose feedforward candidates from the FF sensors alone, and require a
  Bonferroni-corrected correlation test.** With the knob columns as
  co-predictors, unrelated sensors were selected purely to cancel the FF part of
  the controller's knob moves. Rejected: knobs as co-predictors. Commit
  `9a2a055`.
- **Drop the ARX realized-gain fix.** On 0.3.0's receding-horizon MPC, a
  one-lag ARX regression gave meaningless ratios (15.9 on a healthy loop) and
  broke three tests. The feedback bias in the gain-mismatch check is still open.
- **Read source files as UTF-8 in the tests.** The default Windows code page
  could not decode the 0.3.0 sources. Commit `9a2a055`.

## 2026-10-24: 0.3.0 closure fixes (PR #2)

Full evidence for each entry is in [project-closure.md §8](../project-closure.md).

- Exclude closed-loop inline rows from gain identification, using a feedback
  test (alpha 0.01, Bonferroni over the knobs). Fused gain error was 10–31%,
  against 2–5% for the DOE alone. Rejected: fusing closed-loop rows (the 0.2.0
  behaviour).
- Without a DOE, keep the closed-loop fit but flag it with a 100% bias floor and
  mark every knob low-confidence. No clean gain source exists in that case.
- `down_weight` verdicts carry a weight of 0.5. Before this, the verdict had no
  effect.
- Gain uncertainty is `hypot(variance, DOE-vs-inline bias)`.
  `rel_uncertainty_M` defaults to the identified value. The fixed 0.1 was 2.4–4.8
  times too small.
- Propagate the identified uncertainty to the simulator, the Monte Carlo bands
  and the phantom-FF envelope. Overriding it with a lower value logs a warning.
- Release measurements `metrology_delay` steps late. Late measurements that
  still fall within the MHE horizon are replayed through the Kalman time
  updates. Before this, the delay had no effect.
- Use a receding-horizon MPC with exact move limits (bounded least squares) and
  optional absolute bounds (SLSQP). Rejected: clipping the unconstrained move,
  which could cost more than not moving at all.
- The simulator uses component 1's `A`, FF gains and uncertainty. The stability
  clip now triggers at |λ| ≥ 1 (it was 1.5).
- The planner targets the gap directions and component 1's low-confidence knobs
  (`gap_weight`). It fits GP hyperparameters by marginal likelihood, works in
  engineering units, snaps integer and categorical inputs, has a cost model, and
  can calibrate the rejection fraction from measurements.
- Hold out control-off episodes as gold by default (VAL-04), and make the
  embargo configurable (VAL-03). The cost is lower FF-selection power, recorded
  as residual issue R-1.
- Cpk interval uses an autocorrelation-discounted `n_eff`. ADF uses
  finite-sample critical values. FF leakage applies Šidák across outputs and
  Holm across inputs.
- Covariance cleaning (NF-05) is opt-in, and `"cv"` is recommended over analytic
  Ledoit–Péché. The analytic forms assume a balanced panel.
- Add a model-consistency check based on `y_pred` (spec §13.5) that separates an
  inaccurate M from FB tracking lag.
- Harris delay = metrology delay + 1.
- Scope: an offline decision-support tool on synthetic data only, not for
  real-time or safety-critical use (closure §1, §6).

## 2026-09-23: 0.2.0 re-architecture (PR #1, merged 2026-10-12)

- **Split the estimator.** Component 1 gets a dynamics layer and component 6 a
  regularized-selection layer, both on a shared `SensitivityCore`. They solve
  different problems. Rejected: one engine with a mode flag. *Supersedes
  2026-06-27 "one estimation engine"*. Spec §13.1 still states the old
  decision.
- Build the empirical noise floor from block-permutation (default) or
  phase-randomization surrogates. The API rejects a plain shuffle, because it
  destroys autocorrelation and so understates the floor.
- Set model order by numerical rank (the singular-value gap), not by MP signal
  rank. An orthogonal DOE has full rank but no MP spikes.
- Give Cpk and Harris finite-sample intervals, with a minimum-sample gate of 8.
  The closure report advises 30 or more.
- Run the diagnostics as a precedence tree behind an excitation gate (floor
  0.75). QR attribution is deferred while a gain mismatch is present.
- Make the assumptions explicit and guard each one: A1 drift monitor, A2 u0
  validity horizon, A3 phantom-FF quarantine (2σ envelope, |t| > 2), A4
  slow-bias routing, A5 control-off anomaly exclusion (> 3σ), A6 closed-loop
  excitation discount.
- Rename the package to `r2r_control`, move it under `src/`, and enforce a
  strict layer order with `tests/test_architecture.py`.
- The optimizer takes a simulator factory, and only `pipeline/` wires the
  components together, so no component imports another.

## 2026-06-27: first implementation

- One shared core for all six components: variance accounting against a noise
  floor.
- ~~Components 1 and 6 are one estimation engine (spec §13.1).~~
  **Superseded by 2026-09-23.**
- Refuse the analytic Marchenko–Pastur floor on unbalanced panels, and use an
  empirical null instead.
- Every stochastic step is seedable, and every artifact carries a provenance
  log.
- Refuse attributions the data cannot support, such as separating gain error
  from estimator tuning (FB-08).
- The planner proposes experiments on adjustable inputs only, and a person must
  approve them. Nothing actuates a tool.
- Validate with forward chaining plus purge/embargo, and refuse naive k-fold.
- Counterfactual: `y_nocontrol = y − M(u_used − u0)`.
- Every spec-level choice is an explicit setting (`RunConfig`, `PlannerConfig`),
  never a hidden default.

## Open decisions for the owner (spec §13)

| # | Decision | Status in code |
|---|---|---|
| 13.1 | Estimator unification | Split in code; the spec text still says unified |
| 13.2 | Open-loop baseline `u0` | Configurable (`u0=`, `allow_time_varying_u0`); not confirmed |
| 13.3 | Targets and spec limits | Required in `RunConfig`; real values not supplied |
| 13.4 | Uncertainty of M | Defaults to the identified value; no owner estimate |
| 13.5 | Model-consistency check | Implemented on `y_pred`; calibrated on synthetic data only |
| 13.6 | Planner choices (D vs I, loop status, budget) | Config, default D-optimal / open / 8 runs; not confirmed |
| 13.7 | Regression target (raw vs innovation) | Config, default raw; not confirmed |
| 13.8 | Noise-floor choice per dataset | Automatic, with the reason recorded; not confirmed |
