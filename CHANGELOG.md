# Changelog

## Unreleased — Simulated assembly line (2026-12-05)

### Added
- `mfg_sim.assembly`: a simulated phone line with four stations
  (`ASSY-01` assembly, `SCR-01` screws, `FCT-01` functional test, `RWK-01`
  rework), serialized supplier boards with component lots, work orders,
  defects with rework and retest, and faults (`TorqueShift`,
  `BadComponentLot`, `FixtureWear`, `FirmwareShift`, `CoaBias`) in the
  scenarios `quiet` and `demo`. `build_assembly_line`, `SupplierFeed`,
  `LineTruth`.
- Runtime: `resume_assembly_line(site, line)` carries the line on after a
  restart from the stored counts.
- Service: `equipment.kind = "assembly"` with `scenario`, the line's
  options and `feed_account`; the loop sends the supplier's data through the
  line feed before each tick, skips collection in a step where that fails,
  and logs each shipment's certificate and incoming sample.

### Changed
- Runtime: a hold is passed to equipment that has `set_hold` when it is
  placed, and the release once no hold remains on the tool.
- Runtime: the controller skips retest runs, once each.

## Unreleased — Control from station test values (2026-12-04)

### Added
- `r2r_control` 0.4.0: `ControllerConfig.output_sources` (`OUTPUT_SOURCES`)
  lets an output be a station test value instead of a measurement;
  `OnlineController.observe_values`, `source` and `outputs_from`;
  `event_table_from_records(..., test_results=...)`.
- Runtime: test results feed controllers; a run's value is the mean
  first-attempt value over its units, learned from once every unit has one.
  A station that runs by itself gets a new adjustment once per run learned
  from.
- Service: `POST /api/v1/controllers` takes `output_sources`; the tool page
  and `GET /api/v1/tools/{id}` say what each controller learns from.

### Changed
- The controller skips a run that does not report a setpoint it moves,
  instead of failing.

## Unreleased — Charts on station results (2026-12-04)

### Added
- `mfg_spc` 0.2.0: charts on station `TestResult`s. `test_value` charts one
  point per unit; `test_fail_share` is a p-chart of the share failing per
  time window, judged by the exact binomial chance and upward only.
  `observe_test`, `flush`, `chart_points`, `late_results`,
  `estimate_fail_share`, `fail_share_limit`, `window_start`.
- `mfg_contracts` 0.7.0: `ControlLimits.source` and `window_minutes`
  (`CHART_SOURCES`). Limits stored before this version load as measurement
  charts.
- Runtime: test results go to SPC; `tick` charts ended windows; charts on
  test results are rebuilt on start.
- Service: `POST /api/v1/control-limits` takes `source` and `window_minutes`
  (`sigma` optional for fail-share charts); `GET /api/v1/charts/{id}` gives
  each point's size and limits; the tool page draws per-point limits.

### Changed
- Lot release only takes specification limits from measurement charts.

## Unreleased — Documentation refresh (2026-12-04)

### Added
- `docs/learn/how-production-system-works.md` (and its illustrated HTML
  page): the parts, technologies, one station cycle end to end, where data
  lives, contributor rules, where to start reading, acronyms.
- `docs/knowledge/`: traceability and yield, statistical process control,
  run-to-run control, fault detection, equipment interfaces, and a glossary.
- `docs/manuals/operator-guide.md`: the site service's screens.
- `docs/design/plans/2026-12-02-users-and-roles.md`; PR references in
  `DECISIONS.md`.

### Changed
- `README.md` rewritten around the consumer-device target, with setup across
  devices, assumptions, known issues and design decisions.
- Known issue recorded: station test results are not yet charted by SPC.

## Unreleased — OPC UA station adapter (2026-12-04)

### Added
- `adapters/opcua/` (`mfg_opcua` 0.1.0): station mapping files, the adapter
  (recipe push, cycle reading into units, runs, test results and defects,
  hold), and a simulated screwdriving station served over OPC UA.
- Runtime: autonomous equipment (recipe pushed, no lots), holds written to
  equipment, per-station outage handling (`equipment_down`).
- Service: `equipment.kind = "opcua"` with `stations = [...]`; `opcua` extra;
  the Docker image includes the adapter.
- Collection: a lot or unit sent again by another station is a duplicate.

## Unreleased — Serialized units for consumer-device lines (2026-12-03)

314 tests pass (302 before).

### Added
- `mfg_contracts` 0.6.0: `Unit`, `Assembly`, `TestResult`, `Defect`,
  `UnitRun`; `Run.unit_ids`.
- Collection: serialized units, component links, test results and defects,
  with `unit_history`, `where_used`, `test_results`, `defects`.
- Quality: `station_yields`, `rolled_throughput_yield`, `defects_per_unit`,
  `defect_pareto`. SPC: `p_chart`, `u_chart`.
- Runtime: `ingest_line`, `close_defect`, `line_yield`. Permissions
  `feed_line`, `repair_units`; role `line_feed`.
- Service: `POST /api/v1/line/records`, `GET /api/v1/units/{serial}`,
  `GET /api/v1/where-used/{part}`, `POST /api/v1/defects/{id}/close`,
  `GET /api/v1/yield`.
- Plan: `docs/design/plans/2026-12-03-consumer-device-assembly.md`.

## Unreleased — Anomaly baseline refresh (2026-12-03)

302 tests pass (300 before).

### Added
- `FdcMonitor.unjudged_share` and `FdcMonitor.refit`.
- Runtime: a warning (and ticket) when 25 % of the last 50 scored runs were
  not judged; `Site.refit_target` and `Site.refit_fdc` to refit from the most
  recent runs under an `fdc_model` change targeting
  `<tool>|<recipe>|last:<n>:<newest run>`; refits are rebuilt on restart.
- Service: `GET /api/v1/fdc/{tool}/{recipe}/refit-target`,
  `POST /api/v1/fdc/{tool}/{recipe}/refit`; the tool page shows the share of
  recent runs not judged.

## Unreleased — Control toolkit known issues (2026-12-03)

300 tests pass (296 before).

### Fixed
- `FBIdentifier.identify` leaves out rows with missing knob or feedforward
  values (noted in the provenance log) instead of failing with `LinAlgError`.
  New `EventTable.complete_inputs_mask()`.
- The DOE alias check computes the resolution from the orders of aliased
  terms, so resolution IV is reported; its message no longer claims full
  resolution.
- `reconstruct_with_bands` works with a time-varying baseline.
- The walkthrough replaces unprintable characters on non-UTF-8 output.

## Unreleased — Operations workflows (2026-12-03)

296 tests pass (290 before).

### Added
- Runtime: `open_ticket`, `start_ticket`, `close_ticket`; `receive_material`,
  `inspect_material`, `release_lot`, `dispositions`, `material_lot`,
  `lot_trace`, `record_complaint`, `complaints`, `investigate_complaint`,
  `supplier_scores`; a `quality` log.
- Service API: `/api/v1/tickets`, `/api/v1/facility/readings`,
  `/api/v1/quality/...`; **Tickets** and **Quality** screens.
- Permissions: `open_ticket`, `work_tickets`, `feed_facility`,
  `receive_material`, `inspect_material`, `release_lot`, `record_complaint`;
  role `facility_feed`.

### Changed (breaking for runtime callers)
- `Site.ingest_facility(actor, readings)` now needs an account with
  `feed_facility`.

## Unreleased — SQLite storage (2026-12-03)

290 tests pass (270 before).

### Added
- `mfg_contracts` 0.5.0: `SqliteStore` / `SqliteLog` (one database, many
  named logs, indexed lookups, online backup), the shared lookup interface
  (`find`, `latest`, `count`, `current`, `distinct`) on every store, `INDEX`,
  `read_jsonl`.
- Runtime: `storage="sqlite"` (default) or `"jsonl"`; `Site.backup`,
  `Site.recent_alarms`; `migrate_to_sqlite`.
- Service: `mfg-service backup` and `mfg-service migrate-storage`.
- `Collector.run_count`, `trace_refs`; `limit` on `runs` and `measurements`;
  `ChangeLog.count`; `all(newest_first=, limit=, automatic=, target_kind=)`;
  `SpcMonitor.recent_alarms`; `AccessControl.recent_denials`.

### Changed
- Collection, change log, recipe adjustments, SPC alarms, accounts, holds and
  tickets look records up in the store instead of holding them in memory.
  `Collector.records()` and `Site.records()` now return iterators;
  `SpcMonitor.alarms` and `AccessControl.denials` are read from the store.
- A site with JSON-lines logs must be migrated before it opens with the
  default storage.

## Unreleased — Site service (2026-12-02)

270 tests pass (247 before).

### Added
- `service/` (`mfg_service` 0.1.0): OpenID Connect sign-in with PKCE, bearer
  tokens for API clients, signed sessions with CSRF protection, the JSON API
  at `/api/v1`, the operator screen, `/healthz`, the automatic loop, the
  `mfg-service` command (run, check-config, bootstrap), Dockerfile, compose
  file and example configuration.
- `mfg_contracts` 0.4.0: `ControllerSetting`.
- Runtime: controllers are stored and re-attached on start
  (`Site.detach_controller` added); the site folder is locked
  (`SiteLock`, `SiteLocked`, `Site.close`); `SimEquipment.fast_forward`.
- `RecipeManager.recipe_ids()`; `OnlineController.last`.
- `docs/manuals/operations.md`.

### Fixed
- The online controller no longer moves before its first measured run.
- Unfitted anomaly baselines survive a restart.

## Unreleased — Users and roles (2026-12-02)

247 tests pass (236 before).

### Added
- `modules/access/` (`mfg_access`): accounts, roles, the default policy,
  permission checks with recorded refusals, account changes under
  `user_access` change requests, bootstrap of the first administrators.
- `mfg_contracts` 0.3.0: `UserAccount`, `AccessDenied`.
- Runtime: `propose_change`, `approve_change`, `reject_change`,
  `apply_change`, `roll_back_change`, `change_account`, `draft_recipe`.
- Playbooks: default permissions and the account-change procedure.

### Changed (breaking for runtime callers)

- Every people-facing runtime method takes the acting user's ID first:
  `release_recipe`, `rollback_recipe`, `retire_recipe`,
  `set_adjustment_limits`, `set_control_limits`, `fit_fdc`,
  `attach_controller`, and `release_hold(actor, hold_id, note=...)`.
- `runtime/pyproject.toml` can run its tests from its own folder without an
  install.

## Unreleased — Steps 2 to 7: the rest of the suite (2026-12-02)

236 tests pass (169 before).

### Added
- `modules/collection/` (`mfg_collection`): fast-path collector with join
  checks, duplicate handling, holding of out-of-order records, subscribers.
- `modules/traces/` (`mfg_traces`): trace storage, one `.npy` file per run.
- `r2r_control.online`: `OnlineController` (estimator + constrained MPC,
  feedforward, rebase on a new recipe version) and
  `event_table_from_records`. New `online` extra.
- `modules/spc/` (`mfg_spc`): control charts, run rules, specification
  alarms, limits under change control, capability.
- `modules/fdc/` (`mfg_fdc`): trace features, setpoint-adjusted PCA model,
  T² and SPE, unjudged-run detection, persistent-fault escalation.
- `modules/facility/` (`mfg_facility`): limits with deadband, rate and silence
  alarms. Not a safety system.
- `modules/maintenance/` (`mfg_maintenance`): ticket queue with one ticket per
  problem, escalation, backlog ageing and sinks.
- `modules/quality/` (`mfg_quality`): incoming inspection, supplier
  scorecards, sample size, lot release, genealogy, complaint investigation.
- `modules/resources/` (`mfg_resources`): allocation with mandatory work,
  team floor and value per cost; order dates.
- `modules/workbench/` (`mfg_workbench`): run tables, factorial designs,
  effect fitting, gain and setpoint proposals, sample size, and the
  `process-experiment` AI skill.
- `runtime/` (`mfg_runtime`): `Site`, `SimEquipment`, holds.
- `mfg_contracts` 0.2.0: `ControlLimits`, `Hold`, `Ticket`, `FacilityReading`,
  `MaterialLot`, `CertificateValue`, `MaterialUse`, `QualityDisposition`,
  `Complaint`.
- `playbooks/`: roles and ten procedures.
- `requirements-dev.txt` and a root `conftest.py`.

### Changed
- `mfg_sim`: `SimulatedLine.arrive()` announces the next lot and its incoming
  measurements before it runs; a lot refused by the tool now waits for the
  next call instead of being skipped.
- `tests/test_module_boundaries.py` covers the runtime and every new module.
- Install with `pip install -r requirements-dev.txt`.

## Unreleased — Scope expands to the production system (2026-12-01)

The repository now holds a modular suite, not one package. `r2r_control`
itself is unchanged and stays at 0.3.0. 169 tests pass (92 before).

### Added
- `contracts/`: `mfg_contracts` 0.1.0, the shared records that modules
  exchange (tools and parameters, lots, recipes, adjustments, runs,
  measurements, trace references, alarms, change requests). Standard library
  only. Records are immutable, validate themselves and round-trip through JSON
  with a `schema_version`.
- `sim/`: `mfg_sim` 0.1.0, a simulated tool, measurement station and line
  that emit those records, with injectable faults.
- `modules/change/`: `mfg_change` 0.1.0, change management. Changes move
  through proposed, approved or rejected, applied and rolled back; every
  state is kept. The proposer cannot decide their own change. Automatic
  changes need a standing approval in force.
- `modules/recipe/`: `mfg_recipe` 0.1.0, recipe management. Versioned
  recipes checked against the tool master data, release, retire, rollback,
  per-tool adjustments inside approved limits, and `dispatch` to say what a
  tool should run. Every write needs an approved change request for exactly
  that target, usable once.
- `mfg_contracts`: `AdjustmentLimits` record, `RecipeVersion.ref`,
  `ChangeRequest.decision_note`, and the append-only record logs `MemoryLog`
  and `JsonlLog`.
- `tests/test_recipe_flow.py`: change management, recipe management and the
  simulated line together, including a restart from the log files.
- `tests/test_module_boundaries.py`: projects may import the contracts and
  themselves, nothing else.
- `docs/reference-design.md` and the
  [scope plan](docs/design/plans/2026-12-01-production-system-scope.md).

### Changed
- **`r2r_control` moved to `modules/control/`** with its tests, example and
  `pyproject.toml`. No code changed. An existing editable install must be
  redone: `pip install -e contracts -e sim -e modules/change -e modules/recipe -e "modules/control[test]"`.
- The root `pyproject.toml` now only configures pytest for the whole
  repository. The root `README.md` describes the suite; the previous README is
  `modules/control/README.md`.
- New packages need Python 3.10 or newer.

## 0.3.0 — Fixes for the closure known issues (2026-10-24)

Resolves KI-1 to KI-8 and part of KI-9 from the 0.2.0 closure review.
`docs/project-closure.md` §8 gives the evidence before and after each fix.
90 tests pass (64 in 0.2.0).

### Behavior changes
- **Gain identification excludes closed-loop inline rows (KI-1, DQ-06).**
  - A new feedback test (`core/excitation/feedback.py`) asks whether the history
    of measured outputs predicts the knob settings. If it does, the inline
    report sets `gain_usable = False`.
  - `FBIdentifier` builds the gain from the DOE plus open-loop inline rows only.
  - Without a DOE, the closed-loop fit is flagged with a 100% bias floor and
    every knob is low-confidence.
  - `down_weight` verdicts now carry weight 0.5.
  - FB test tolerances were tightened from 30–35% to 10%.
- **Gain uncertainty includes bias and is propagated (KI-2).**
  - `relative_uncertainty = hypot(variance, bias)`. The variance term is now
    summed over outputs.
  - `RunConfig.rel_uncertainty_M` defaults to `None`, meaning "use the
    identified value". An override below it logs a warning.
- **Simulator (KI-3, KI-4).**
  - Measurements are released `metrology_delay` steps late. Late measurements
    within `mhe_horizon` are folded in by replaying the Kalman time updates.
  - `MPCController` is a receding-horizon MPC over the predicted disturbance
    trajectory. Move limits are enforced exactly (bounded least squares) and
    optional `u_lower`/`u_upper` bounds by SLSQP.
  - `y_pred` is recorded.
  - Harris delay = metrology delay + 1.
  - `_run_once` now returns 7 values.
- **Pipeline (KI-5).**
  - The simulator uses C1's `A`, FF gains (new: ridge on the counterfactual)
    and identified uncertainty.
  - The disturbance stability clip triggers at |λ| ≥ 1 (was 1.5).
  - Low-confidence knobs are passed to the planner.
- **Planner (KI-6, E11, A6).**
  - Signed gap directions, plus `target_features`; the acquisition is boosted
    toward the gap (`gap_weight`).
  - GP hyperparameters are fitted by marginal likelihood when responses exist.
  - `CodedSpace` handles engineering units (`knob_bounds`), integer and
    categorical levels (`mixed_kernel`), and `px_weighting`.
  - New cost model; proposals record their purpose.
  - `calibrate_rejection` sets the closed-loop rejection fraction from measured
    residual excitation.
  - `plan()` accepts existing experiments and responses.
- **Regression machine (KI-7).**
  - Control-off episodes are held out as gold by default (VAL-04).
  - `embargo` is configurable (VAL-03).
  - Trace columns are aggregated, with a held-out raw-retention check (REG-09).
  - **Note:** the gold holdout can lower FF-selection frequency where
    control-off episodes are the main FF-independent excitation (closure report
    R-1).
- **Covariance cleaning (NF-05).** `covariance_cleaning = "clip" |
  "ledoit_peche" | "cv"` on the ridge path. It is opt-in.
- **Statistics (KI-8).**
  - The Cpk interval uses an autocorrelation-discounted `n_eff`
    (`Metrics.n_effective`).
  - ADF uses finite-sample critical values and a p-value.
  - FF leakage applies Šidák across outputs and Holm across inputs.
- **§13.5 model consistency (KI-9).**
  - `EventTable.y_pred_cols` stores the controller's prediction.
  - `model_consistency` (diagnostics node 2b) returns `M_inaccurate`,
    `M_or_FF_model_error`, `FF_model_error`, `fb_tracking_lag` or `consistent`.
  - The synthetic generator emits `<y>_pred` columns and takes an
    `estimator_gain` parameter.

### Not fixed
- The revised specification is still not in the repository (KI-9).
- `subspace_order` is still used only in tests.

### Other
- The test suite takes about 19 s, up from 8 s, mainly the constrained MPC.
- Docs: closure report, README, architecture and traceability updated for
  0.3.0.

## Project closure review — 2026-10-24 (documentation, on 0.2.0)

No algorithm or behavior changes in this entry; the fixes followed in 0.3.0.

- Added `docs/project-closure.md`. It covers the assumptions (guarded and
  unguarded), applicability, methodology, limitations, nine known issues with
  evidence and suggested fixes, the heuristic thresholds, and prioritized
  future work.
- Re-verified on Python 3.11 with numpy 2.4, pandas 3.1 and scipy 1.17:
  64 tests pass with no warnings, and the walkthrough runs end to end.
- README: corrected the test count (63 → 64), added a project-status section
  and a documentation index, and corrected the layer order (`config` was
  missing).
- `docs/requirements-traceability.md`: added the requirements found to be only
  partially met, mapped to the known issues.
- `docs/architecture.md`: added a pointer to the known issues.
- `.gitignore`: ignore generated files under `artifacts/` (the placeholder
  `.gitkeep` stays).

## 0.2.0 — Re-architecture to revised specification

Aligns the codebase with the revised design requirements specification
(spec §14 corrections, §1.4 load-bearing assumptions A1–A6, §15 edge cases
E1–E14, and the §16 repository layout).

### Architectural corrections
- **De-unified the estimator (§1.3, REG-01).** Components 1 and 6 are no longer
  one class. They share a `SensitivityCore` (cross-sectional gain estimation)
  and the cross-cutting services, but Component 1 wraps it with a dynamics layer
  and Component 6 with a regularized-selection layer.
- **Structure-preserving empirical noise floor (NF-03, E6).** Replaced the plain
  per-column shuffle (which destroys autocorrelation and understates the floor)
  with block-permutation / phase-randomization surrogates that preserve marginal
  distribution, autocorrelation, and missingness — sharing the block logic with
  the block bootstrap (VAL-05).
- **Finite-sample metric uncertainty (SIM-06, E10).** Cpk/Harris on real sparse
  data carry confidence intervals, and a minimum-sample gate suppresses
  under-powered metrics ("insufficient samples").
- **Diagnostic precedence (DIAG-07, E4, E5).** Diagnostics run as an explicit
  decision tree behind an excitation-sufficiency gate; nodes can emit
  "unidentifiable from available data — excitation required".
- **Load-bearing assumptions made explicit (§1.4, A1–A6)** with named guards:
  gain-drift monitor (A1/E1), u0 validity horizon (A2/E3), phantom-FF quarantine
  (A3/E2), out-of-sequence measurement routing (A4/E7), control-off
  representativeness check (A5/E8), closed-loop excitation discount (A6/E9).
- Group-aware stability selection (E12) and integer/categorical-aware GP
  helpers (E11).

### Repository structure (§16)
- Package renamed `process_control` → `r2r_control`, moved under `src/`.
- Strict layers `contracts → core → estimation → {controller, metrics} →
  components → pipeline`, enforced by `tests/test_architecture.py`.
- Components no longer import one another; the optimizer takes a simulator
  factory, and the pipeline wires components together.

## 0.1.0 — Initial implementation

First implementation against the original specification: six components on one
shared core, 39 tests including deliberate identifiability-limit faults.
