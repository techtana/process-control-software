# Production system suite

Modular software for running a manufacturing line: recipes, data collection,
process control, detection, engineering tools and the procedures around them.

**Status** early build (as of 2026-12-01). Three modules, the shared records
and a simulated line exist; everything else is planned.
Nothing here has run on real equipment yet. **License** proprietary.

## Summary

A production line needs more than a controller. It needs one place that holds
every recipe, a way to collect what the tools report, control and detection on
top of that data, and a record of every change. This repository builds those
parts as separate modules that exchange a small set of shared records, so a
site can use, replace or adjust each one on its own.

The full map of modules, data flows and system-wide rules is the
[reference design](docs/reference-design.md).

## What is here today

| Path | What it is | State |
|---|---|---|
| [`contracts/`](contracts/README.md) | `mfg_contracts`: the shared records (tools and parameters, lots, recipes, adjustments and their limits, runs, measurements, trace references, alarms, change requests) and the append-only record log | Built, version 0.1.0 |
| [`sim/`](sim/README.md) | `mfg_sim`: a simulated tool, measurement station and line that emit those records | Built, version 0.1.0 |
| [`modules/change/`](modules/change/README.md) | `mfg_change`: change management. Propose, decide, apply and record every change, including automatic ones under a standing approval | Built, version 0.1.0, library only |
| [`modules/recipe/`](modules/recipe/README.md) | `mfg_recipe`: recipe management. Versions, release, rollback, and adjustments inside approved limits | Built, version 0.1.0, library only |
| [`modules/control/`](modules/control/README.md) | `r2r_control`: offline toolkit for building, tuning and diagnosing run-to-run controllers | Built, version 0.3.0, synthetic data only |
| `tests/` | Rules that hold across the repository, and end-to-end tests that run several modules against the simulated line | Built |
| `docs/` | Reference design, design record, and the manuals for `r2r_control` | See below |

Not built yet: a tool adapter, data collection, the online control loop, SPC,
tool anomaly detection, facility monitoring, the engineering workbench, and
the playbooks. The order of work is in the
[scope plan](docs/design/plans/2026-12-01-production-system-scope.md).

## Quick start

You need Python 3.10 or newer and Git.

1. Clone the repository and create a virtual environment (the
   [installation manual](docs/manuals/installation.md) has the details).
2. Install the packages from the repository root:

   ```bash
   pip install -e contracts -e sim -e modules/change -e modules/recipe -e "modules/control[test]"
   ```

3. Run every test. All 169 should pass, in about 40 s:

   ```bash
   pytest
   ```

4. See the simulated line emit records:

   ```bash
   python -c "from mfg_sim import build_line; s = build_line(seed=0); [print(r) for r in s.line.run_lot(s.recipe).records]"
   ```

## Rules that hold everywhere

- **Modules talk through shared records, never by importing each other.**
  A module may import `mfg_contracts` and nothing else from this repository.
  `tests/test_module_boundaries.py` enforces it.
- **Only recipe management writes to a tool,** and every write needs an
  approved change request that names exactly that write and is used once.
  Automatic adjustments need a standing approval and stay inside limits a
  person approved.
- **Safety systems stay independent.** Alarms from this software inform and
  route work. Protection of people stays on dedicated, certified safety
  systems.

## Limitations

- The suite cannot run a line yet. There is no tool adapter, no service and
  no user interface. Storage is one JSON-lines file per module with one
  writing process; it is durable but not built for many writers or large
  volumes.
- There is no sign-in. Names of proposers and approvers are taken as given.
- The shared records are version 1 and will change as modules are built.
  They carry a `schema_version` so that stored records can be migrated.
- The `mfg_` package names are working names until the suite is named.
- The simulated plant is linear with a drifting disturbance. It is good for
  testing how modules fit together, not for judging how well a controller
  would do on a real process.
- The limitations of `r2r_control` are listed in
  [its README](modules/control/README.md#limitations-and-where-it-doesnt-apply).

## Path forward

Next, in order: fast-path data collection with run tracking; the online
control loop on the simulated line; then SPC. Three decisions are still open (first tool interface, the
suite's name, and buy-or-build for ticketing and procurement); see the
[scope plan](docs/design/plans/2026-12-01-production-system-scope.md).

## Conventions

- Each project (`contracts/`, `sim/`, each folder under `modules/`) has its
  own `pyproject.toml`, `src/` and `tests/`, and installs on its own.
- Every random step is seeded; the same seed gives the same records.
- Timestamps in records always carry a timezone and are stored in UTC.
- Record design decisions in `docs/design/DECISIONS.md` and releases in
  `CHANGELOG.md`.
