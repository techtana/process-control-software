# Expanding the scope: from R2R control to the production system

**Status:** direction accepted by the owner on 2026-12-01. Steps 0 and 1 were
built the same day; steps 2 to 7 are not started. Three decisions at the end are
still open.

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
its own. Folders marked "built" exist; the rest are planned.

```
contracts/        shared records and master data (built: mfg_contracts)
modules/
  recipe/         1   (built: mfg_recipe)
  collection/     2a, 2b
  control/        3   (built: r2r_control, moved here unchanged; online loop to come)
  spc/            4
  fdc/            5
  facility/       6
  workbench/      7   (analysis tools, calculators, AI skills)
  change/         11  (built: mfg_change)
sim/              simulated tool and line (built: mfg_sim)
tests/            rules that hold across projects (built)
playbooks/        13, plus the procedures for 8, 9, 10, 12
docs/
```

### Order of work

| Step | Deliverable | Proves |
|---|---|---|
| 0 | This map, the shared contracts, the simulated tool. **Done 2026-12-01** | Modules can be built independently |
| 1 | Recipe management with versions and a change log (1, 11 minimal). **Done 2026-12-01** | A recipe can be released, sent and rolled back |
| 2 | Fast-path collection and run tracking (2a) | A measurement is tied to its run and recipe version |
| 3 | Online R2R loop on the simulated tool (3) | The loop closes: measure, adjust, send |
| 4 | SPC (4) | Measurement problems are caught |
| 5 | Bulk path and anomaly detection (2b, 5) | Tool problems are caught |
| 6 | Workbench (7) and playbooks (13) | Engineers can produce the changes the system applies |
| 7 | Facility, quality, materials (6, 8, 9, 10, 12) | Playbooks first; software only where a gap remains |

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

## Decided on 2026-12-01

- **The goal is software that runs a real line.** The reference design is
  kept as documentation in [`docs/reference-design.md`](../../reference-design.md),
  not as the end product.
- **The suite is modular.** Business needs differ and a site may need its own
  adjustments, so each module must be usable and replaceable on its own. One
  repository for now.

## Open decisions for the owner

1. **Which industry and scale first?** Semiconductor tools speak SECS/GEM;
   other industries use OPC UA or vendor interfaces. The contracts stay
   neutral, but the first real tool adapter cannot.
2. **Name.** `process-control-software` and `r2r_control` no longer describe
   the whole. Renaming the repository is optional; the package can keep its
   name as the control module.
3. **Buy or build for 9 and 12.** Confirm that ticketing and procurement are
   integrated, not rebuilt.
