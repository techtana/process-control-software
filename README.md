# Production system suite

Modular software for running a manufacturing line: recipes, data collection,
process control, detection, quality, maintenance and resources, plus the
playbooks for the people who run it.

**Status** first complete build, as of 2026-12-02. Every module in the
[reference design](docs/reference-design.md) has a first version and runs end
to end on a simulated line, behind a site service with single sign-on, an API
and an operator screen. Nothing has run on real equipment yet.
**License** proprietary.

## Summary

**Target industry (2026-12-03):** consumer-device manufacturing: electronics
(SMT) assembly, robotic and mechanical assembly, and test. The suite started
from a semiconductor run-to-run toolkit and is being extended for serialized,
discrete production; see the
[consumer-device plan](docs/design/plans/2026-12-03-consumer-device-assembly.md).

A production line needs more than a controller. It needs one place that holds
every recipe, a way to collect what the tools report, control and detection on
top of that data, quality checks on what comes in and goes out, a queue for
repairs, a fair way to share resources, and a record of every change. This
repository builds those parts as separate modules that exchange a small set
of shared records, so a site can use, replace or adjust each one on its own.

## What is here

| Path | Package | What it does |
|---|---|---|
| [`contracts/`](contracts/README.md) | `mfg_contracts` 0.3.0 | The shared records and the append-only record logs |
| [`modules/recipe/`](modules/recipe/README.md) | `mfg_recipe` | Recipe versions, release, rollback, adjustments inside approved limits |
| [`modules/access/`](modules/access/README.md) | `mfg_access` | Accounts, roles and permission checks; refusals recorded |
| [`modules/change/`](modules/change/README.md) | `mfg_change` | Change requests: proposed, decided, applied, rolled back; standing approvals for automatic changes |
| [`modules/collection/`](modules/collection/README.md) | `mfg_collection` | Fast path: runs, lots and measurements, joined, de-duplicated and pushed to subscribers |
| [`modules/traces/`](modules/traces/README.md) | `mfg_traces` | Bulk path: storage for sensor traces |
| [`modules/control/`](modules/control/README.md) | `r2r_control` 0.3.0 | Run-to-run control: the offline toolkit plus the online controller |
| [`modules/spc/`](modules/spc/README.md) | `mfg_spc` | Control charts and run rules on measurements |
| [`modules/fdc/`](modules/fdc/README.md) | `mfg_fdc` | Tool anomaly detection on sensor traces |
| [`modules/facility/`](modules/facility/README.md) | `mfg_facility` | Facility monitoring (not a safety system) |
| [`modules/maintenance/`](modules/maintenance/README.md) | `mfg_maintenance` | One ticket queue for tool and facility repairs |
| [`modules/quality/`](modules/quality/README.md) | `mfg_quality` | Incoming material checks, supplier scorecards, lot release, genealogy, complaints |
| [`modules/resources/`](modules/resources/README.md) | `mfg_resources` | Budget, tool-time and material allocation; order timing |
| [`modules/workbench/`](modules/workbench/README.md) | `mfg_workbench` | Engineers' analysis: run tables, experiment design and analysis, an AI skill |
| [`adapters/opcua/`](adapters/opcua/README.md) | `mfg_opcua` | Equipment adapter for OPC UA assembly and robot stations, with a simulated station |
| [`runtime/`](runtime/README.md) | `mfg_runtime` | The site: equipment and every module wired together |
| [`service/`](service/README.md) | `mfg_service` | Single sign-on, JSON API, operator screen and the automatic loop; Docker files |
| [`sim/`](sim/README.md) | `mfg_sim` | A simulated tool, measurement station and line |
| [`playbooks/`](playbooks/README.md) | — | Roles and procedures: changes, releases, alarms, maintenance, quality, resources |
| `tests/` | — | Rules across the repository, and end-to-end tests |
| `docs/` | — | Reference design, design record, manuals |

Unversioned packages above are at 0.1.0.

## How it fits together

```
 engineers ──► workbench ──► change management ◄── every write is a change
                                    │
                                    ▼
             recipe management ──dispatch──► equipment (adapter) ──► tool
                    ▲                                 │
          adjustments                      runs, measurements, traces
                    │                                 ▼
             online controller ◄── fast path ◄── collection ──► bulk path (traces)
                                       │                              │
                                       ▼                              ▼
                                      SPC                     anomaly detection
                                       └──────► alarms ◄──────────────┘
                                                  │
                                      holds (tool stops), tickets (repairs)
 facility sensors ──► facility monitoring ──► tickets
 quality: incoming material, lot release, genealogy, complaints — from the stored records
```

The runtime is the only code that knows every module. It checks that the
person acting has an active account with the right role, and looks up each
change request in the change log before acting, so neither a change nor a
name can be faked by handing a module a record.

## Quick start

You need Python 3.10 or newer and Git.

1. Clone the repository and create a virtual environment (see the
   [installation manual](docs/manuals/installation.md)).
2. Install everything from the repository root:

   ```bash
   pip install -r requirements-dev.txt
   ```

3. Run every test. All 322 should pass, in about a minute:

   ```bash
   pytest
   ```

4. Read [`runtime/tests/test_site.py`](runtime/tests/test_site.py): a whole
   site on the simulated line, from commissioning to a fault, a hold, a
   ticket and a restart.
5. To run the service with its screen, see the
   [operations manual](docs/manuals/operations.md).

## Rules that hold everywhere

- **Modules talk through shared records, never by importing each other.**
  Only the runtime imports modules. `tests/test_module_boundaries.py`
  enforces it.
- **People act only within their roles.** Accounts and roles are themselves
  approved changes; nobody decides a change to their own account, and
  administrators hold no process rights.
- **Every change to the line is an approved change request,** used once.
  Automatic adjustments need a standing approval and stay inside limits a
  person approved.
- **Systems may stop a tool; only people may restart it.** A hold is released
  by a person, with a note.
- **Safety systems stay independent.** Facility alarms inform and route work;
  protection of people stays on certified safety systems.
- **Nothing is edited or deleted.** Every module keeps an append-only log,
  which is also the audit trail.

## Limitations

- **Not yet run on real equipment.** The OPC UA station adapter is tested
  against a simulated station served over real OPC UA, not yet a real PLC.
- **One service process per site,** no high availability. If it stops, tools
  keep their last adjustment and nothing is dispatched until it is back.
- **The Docker image has not been built yet** (no Docker on the development
  machine); the service itself is tested and was run locally.
- **One SQLite database per site, one writing process.** Modules look
  records up instead of loading them, so opening a site does not slow down as
  lots accumulate. Several servers writing one site (high availability) would
  need a database server such as PostgreSQL; not built. Traces are `.npy`
  files beside the database.
- **Simulation only.** All thresholds and results come from the simulated
  line. In particular, on a drifting, controlled tool the anomaly model
  leaves many runs unjudged until it is refitted from recent runs; the site
  now warns and supports the refit, but someone has to approve it.
- **Thin where buying is better:** tickets, procurement and inventory are
  meant to feed the site's existing systems, not replace them.
- The limits of the offline control toolkit are in
  [its README](modules/control/README.md#limitations-and-where-it-doesnt-apply).

## Path forward

1. Pick the first real tool interface and write its adapter (open decision).
2. Run a pilot on one tool with control off, then on, using the playbooks.
3. Build and run the Docker image on a plant server with the real identity
   provider (the service is done).
4. Storage for several writers (a database) once the pilot proves the records.
5. The control toolkit's own list: back-test on real data, fix the
   gain-mismatch bias.

Details and the open decisions are in the
[scope plan](docs/design/plans/2026-12-01-production-system-scope.md).

## Conventions

- Each project has its own `pyproject.toml`, `src/` and `tests/`, and installs
  on its own. Test file names are unique across the repository.
- Every random step is seeded; the same seed gives the same records.
- Timestamps in records carry a timezone and are stored in UTC.
- Record design decisions in `docs/design/DECISIONS.md` and releases in
  `CHANGELOG.md`.
