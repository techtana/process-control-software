# Expanding the scope: from R2R control to the production system

**Status:** direction accepted by the owner on 2026-12-01. Steps 0 and 1 were
built on 2026-12-01 and steps 2 to 7 on 2026-12-02, all tested on the
simulated line only. What a real line still needs is listed under "Before a
real line". Three decisions at the end are still open.

## Why

Today the repository holds one thing: `r2r_control`, an offline toolkit for
run-to-run controllers. A controller is one part of a factory. It needs
measurements from somewhere, it needs somewhere to send its adjustments, and
people need a way to approve, watch and fix it. This plan maps the whole
production system so that each part has a place and a defined connection to
the others.

## The map

The modules, data flows and system-wide rules are in the standing
[reference design](../../reference-design.md): thirteen modules in four
layers, plus three shared foundations (lot and run tracking, master data,
users and roles). Module numbers below refer to it.

## What exists today

`r2r_control` is the offline, engineering half of module 3, and it already
holds pieces of others:

| Existing code | Belongs to |
|---|---|
| Gain identification, simulator, optimizer, diagnostics, regression | 3 (offline design) |
| Experiment planner, approval records | 7 |
| Capability metrics (Cpk, %OOS) | 4 (the statistics, not the monitoring) |
| `EventTable`, provenance log | Starting point for the shared contracts |
| Synthetic plant generator | Starting point for a simulated tool |

Missing from module 3 itself: an online controller that runs between real
runs and talks to modules 1 and 2a.

## Proposed approach

1. **Do not build all thirteen as software.** Modules 9, 12 and parts of 8
   and 10 are well served by existing ticketing, purchasing and quality
   systems. For these the repository should hold the playbook, the data
   contract and at most a thin adapter.
2. **Build deep where this project is already strong:** 3, 4, 5 and 7, plus a
   small version of 1, 2a and 11, because the loop cannot close without them.
3. **Contracts first.** Define the shared records (recipe version, run,
   measurement, trace reference, alarm, change request) before any module.
   Modules talk only through these records, never by importing each other.
   This extends the rule `tests/test_architecture.py` already enforces.
4. **A simulated tool** built from `synthetic.py`, so every module can be
   tested end to end with no real equipment.
5. **Facility safety is monitoring only.** Leak and gas alarms that protect
   people must stay on dedicated, certified safety systems. Module 6 records,
   trends and routes their signals; it never replaces them.

### Repository layout

Each project has its own `pyproject.toml`, `src/` and `tests/` and installs on
its own. All of these exist.

```
contracts/        shared records and master data       mfg_contracts
modules/
  recipe/         1                                    mfg_recipe
  collection/     2a fast path                         mfg_collection
  traces/         2b bulk path                         mfg_traces
  control/        3   offline toolkit + online loop    r2r_control
  spc/            4                                    mfg_spc
  fdc/            5                                    mfg_fdc
  facility/       6                                    mfg_facility
  workbench/      7   analysis, DOE, AI skill          mfg_workbench
  quality/        8, 10                                mfg_quality
  maintenance/    9   thin, feeds the site's system    mfg_maintenance
  change/         11                                   mfg_change
  resources/      12  allocation and order timing      mfg_resources
runtime/          composition: equipment + modules     mfg_runtime
sim/              simulated tool and line              mfg_sim
tests/            rules across projects, end-to-end tests
playbooks/        13, plus the procedures for 8, 9, 10, 12
docs/
```

The runtime was not in the first layout. It was added because modules may
not import each other, yet something has to carry a controller's
recommendation through change and recipe management to the tool, and has to
look up change requests rather than trust them.

### Order of work

| Step | Deliverable | Proves |
|---|---|---|
| 0 | This map, the shared contracts, the simulated tool. **Done 2026-12-01** | Modules can be built independently |
| 1 | Recipe management with versions and a change log (1, 11 minimal). **Done 2026-12-01** | A recipe can be released, sent and rolled back |
| 2 | Fast-path collection and run tracking (2a). **Done 2026-12-02** | A measurement is tied to its run and recipe version |
| 3 | Online R2R loop on the simulated tool (3). **Done 2026-12-02** | The loop closes: measure, adjust, send |
| 4 | SPC (4). **Done 2026-12-02** | Measurement problems are caught |
| 5 | Bulk path and anomaly detection (2b, 5). **Done 2026-12-02** | Tool problems are caught |
| 6 | Workbench (7) and playbooks (13). **Done 2026-12-02** | Engineers can produce the changes the system applies |
| 7 | Facility, quality, materials (6, 8, 9, 10, 12). **Done 2026-12-02** | Playbooks first; software only where a gap remains |

The 0.3.0 future-work list (back-testing on real data, the gain-mismatch bias)
still stands and is not replaced by this plan.

## What step 0 delivered

- `mfg_contracts`: ten record types, immutable and self-checking, with a JSON
  form and a layout version.
- `mfg_sim`: a seeded one-tool line. A test closes a feedback loop through
  records alone (measurements in, adjustments out, each with an automatic
  change request) and cuts the mean squared error from 1.81 to 0.15 against
  the same line with no control.
- `r2r_control` moved to `modules/control/` with no code change; its 92 tests
  pass there.
- A test that fails if any project imports another project other than the
  contracts.

Not done in step 0: `r2r_control` does not use the shared records yet (it
still reads its own `EventTable`), and its docs still sit in the top-level
`docs/` folder. The first is part of step 3; the second can move when a
second module brings its own manuals.

## What step 1 delivered

- `mfg_change`: the change log, with fixed steps, a rule that the proposer
  cannot decide their own change, required reasons for rejection and
  rollback, and automatic changes under a standing approval.
- `mfg_recipe`: versioned recipes checked against the tool master data;
  release, retire and rollback; per-tool adjustments refused beyond approved
  limits or outside the tool's range; and `dispatch`.
- Both keep their state as append-only JSON-lines logs and rebuild it on
  start.
- An end-to-end test on the simulated line: release, run, release a second
  version, roll back; then 200 runs of feedback control through both modules
  with a restart in the middle, where every run traces to an applied change.

Not done in step 1, and needed before a real line:

- A tool adapter. `dispatch` says what a tool should run, but nothing carries
  it to real equipment.
- A service between the modules. Today the caller passes the approved change
  request to recipe management, which trusts it.
- Users and roles. Names of proposers and approvers are taken as given.
- Storage for more than one writing process.

## What steps 2 to 7 delivered

- **Collection (2a, 2b):** the collector accepts at-least-once, out-of-order
  delivery, checks joins, holds records until what they refer to arrives,
  and pushes accepted records to subscribers. Traces are stored as files,
  outside the records.
- **Online control (3):** `r2r_control.online` reuses the toolkit's estimator
  and MPC, stays inside approved limits, supports feedforward from incoming
  measurements, and moves its estimate when a new recipe version is
  released. On the simulated line it removed about two thirds of the
  open-loop error (the rest is disturbance a run-ahead controller cannot
  predict), still worked with the gain off by 50 %, and feedforward cut the
  error to under a third of feedback alone when incoming material mattered.
- **SPC (4):** charts with Western Electric rules and specification limits,
  limits under change control, deterministic alarm IDs for replay.
- **Anomaly detection (5):** per-run trace features, setpoint-adjusted PCA
  model with T² and SPE, persistence before a critical alarm. Building it
  found two real problems, both fixed: SPE resting on one or two left-over
  directions gave 4–12 % false alarms, and runs whose setpoints moved outside
  the baseline gave readings up to 1,000 times the limit. Such runs are now
  reported as not judged. On a drifting controlled tool that is 30–40 % of
  later runs, so baselines must be refreshed.
- **Runtime:** looks up change requests by ID, holds tools on critical SPC and
  anomaly alarms, opens tickets from anomaly and facility alarms, and rebuilds
  state on restart.
- **Workbench (7):** run tables from records, factorial and fractional
  designs, effect fitting with covariates, gain for the controller, setpoint
  proposals, sample sizes, and an AI skill for experiments. On the simulated
  line a 19-run experiment recovered the gain to within 0.1.
- **Facility (6), maintenance (9), quality (8, 10), resources (12):**
  facility limits, rate and silence alarms (not a safety system); one ticket
  per problem with escalation and a sink to the site's system; incoming
  inspection, supplier scorecards, lot release, genealogy and complaint
  containment; budget and tool-time allocation with a team floor, and order
  timing.
- **Playbooks (13):** roles, change management, recipe release, controller
  commissioning, alarm response, maintenance, facility safety boundary,
  incoming material, outgoing quality and complaints, resources and
  procurement.

## Before a real line

In order of need:

1. A real equipment adapter (needs open decision 1).
2. Users and roles, so approvals and hold releases are tied to people
   with the right to make them. **Done 2026-12-02** (`mfg_access` and runtime
   checks); signing people in is part of item 3.
3. A service around the runtime: sign-in through the site's single sign-on,
   a scheduler for `tick`, an API, and a simple screen for holds, alarms,
   tickets and pending changes. **Done 2026-12-02**
   ([plan](2026-12-02-site-service.md)); Docker image still to be built on a
   machine with Docker.
4. Storage for several writers and larger volumes (a database for records,
   object storage for traces), with backups. **Larger volumes and backups done
   2026-12-03** with SQLite (owner's choice): one database per site, indexed
   lookups, bounded replay on start, online backup and migration. Several
   writers (PostgreSQL) and object storage for traces are not built.
5. A pilot on one tool: control off, then on, following the playbooks; then
   recalibrate thresholds on real data.

## Decided on 2026-12-01

- **The goal is software that runs a real line.** The reference design is
  kept as documentation in [`docs/reference-design.md`](../../reference-design.md),
  not as the end product.
- **The suite is modular.** Business needs differ and a site may need its own
  adjustments, so each module must be usable and replaceable on its own. One
  repository for now.

## Open decisions for the owner

1. **Which industry and scale first?** Decided 2026-12-03: consumer-device
   manufacturing (electronics and mechanical assembly, test). See the
   [consumer-device plan](2026-12-03-consumer-device-assembly.md); the first
   adapter is OPC UA or IPC-CFX depending on whether SMT is in-house. Semiconductor tools speak SECS/GEM;
   other industries use OPC UA or vendor interfaces. The contracts stay
   neutral, but the first real tool adapter cannot.
2. **Name.** `process-control-software` and `r2r_control` no longer describe
   the whole. Renaming the repository is optional; the package can keep its
   name as the control module.
3. **Buy or build for 9 and 12.** Confirm that ticketing and procurement are
   integrated, not rebuilt.
