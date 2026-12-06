# Production system suite

Modular software for running a consumer-device assembly line: recipes, data
from stations, process control, detection, quality, maintenance and
resources, behind one signed-in service, with playbooks for the people who
run it.

**Status** as of 2026-12-05: every part has a first version and runs end to
end on simulated equipment: one simulated assembly station over real OPC UA,
and a simulated four-station phone line with boards from a supplier. Nothing has run on a real line yet. **License** proprietary.

## Summary

A line needs more than machines. It needs one place that holds every recipe,
a record of every unit and what went into it, control and alarms on the
results, quality decisions on what ships, a queue for repairs, and a record
of who changed what. This repository builds those parts as separate modules
that exchange a small set of shared records, so a site can use, replace or
adjust each one on its own.

## When to use it

For a manufacturer of consumer devices that assembles and tests in-house
(robot cells, screwdriving, dispensing, press-fit, functional test) and buys
circuit boards from a contract manufacturer. It is for the people who
engineer and run the line: process, equipment and quality engineers,
technicians, the operations lead, and the developer who connects the
stations.

It started as an offline toolkit for run-to-run control in semiconductor
processing; that toolkit is still here, in `modules/control/`.

## How it works

Stations report each finished cycle (serial number, result, measurements) to
the site service. The service files them by serial, checks them against
control charts and anomaly models, raises alarms, holds stations, opens
tickets, and pushes approved recipes back to the stations. Every change to
the line is an approved change request, and every person acts within their
role. Built in Python on FastAPI, SQLite and OPC UA.

The parts, how they talk, and where to start reading:
[how the production system works](docs/learn/how-production-system-works.md)
(reads on GitHub), or
[the illustrated version](docs/learn/how-production-system-works.html) (open it
in a browser from a clone; GitHub shows HTML as source).

## Setup across devices

| Device | Role | Set up |
|---|---|---|
| Plant server (Docker) | Runs the site service and holds the site database | First |
| Your identity provider | Signs people in (OpenID Connect) | Register the service before first start |
| Assembly and robot stations (OPC UA server on the PLC) | Run cycles, report results, receive recipes and holds | One mapping file per station |
| Test stations and line systems | Send units, tests and defects through the line feed | A system account each |
| Browsers | Operator screens | Nothing to install |

Steps: [operations manual](docs/manuals/operations.md). Developer install:
[installation manual](docs/manuals/installation.md).

## Quick start

You need Python 3.11 or newer and Git.

1. Clone the repository and create a virtual environment (see the
   [installation manual](docs/manuals/installation.md)).
2. Install everything from the repository root:

   ```bash
   pip install -r requirements-dev.txt
   ```

3. Run every test. All 368 should pass, in about a minute and a half:

   ```bash
   pytest
   ```

4. Read [`runtime/tests/test_site.py`](runtime/tests/test_site.py) and
   [`service/tests/test_service_opcua.py`](service/tests/test_service_opcua.py):
   a whole site, and a station over OPC UA, from commissioning to a fault, a
   hold and a restart.
5. To run the service with its screens, see the
   [operations manual](docs/manuals/operations.md) and the
   [operator guide](docs/manuals/operator-guide.md).

## Repository layout

| Path | Package | What it does |
|---|---|---|
| [`contracts/`](contracts/README.md) | `mfg_contracts` 0.7.0 | The shared records and stores (SQLite, JSON lines, memory) |
| [`modules/access/`](modules/access/README.md) | `mfg_access` | Accounts, roles, permission checks |
| [`modules/change/`](modules/change/README.md) | `mfg_change` | Change requests and standing approvals |
| [`modules/recipe/`](modules/recipe/README.md) | `mfg_recipe` | Recipe versions, release, rollback, adjustments |
| [`modules/collection/`](modules/collection/README.md) | `mfg_collection` | Runs, units, tests, defects, genealogy |
| [`modules/traces/`](modules/traces/README.md) | `mfg_traces` | Storage for sensor traces |
| [`modules/control/`](modules/control/README.md) | `r2r_control` 0.4.0 | Run-to-run control: offline toolkit and online controller |
| [`modules/spc/`](modules/spc/README.md) | `mfg_spc` | Control charts, run rules, p- and u-charts |
| [`modules/fdc/`](modules/fdc/README.md) | `mfg_fdc` | Anomaly detection on sensor traces |
| [`modules/facility/`](modules/facility/README.md) | `mfg_facility` | Facility monitoring (not a safety system) |
| [`modules/maintenance/`](modules/maintenance/README.md) | `mfg_maintenance` | Repair tickets |
| [`modules/quality/`](modules/quality/README.md) | `mfg_quality` | Incoming material, lot release, genealogy, complaints, yield |
| [`modules/resources/`](modules/resources/README.md) | `mfg_resources` | Budget and tool-time allocation |
| [`modules/workbench/`](modules/workbench/README.md) | `mfg_workbench` | Engineers' analysis and experiments, with an AI skill |
| [`adapters/opcua/`](adapters/opcua/README.md) | `mfg_opcua` | OPC UA station adapter and a simulated station |
| [`runtime/`](runtime/README.md) | `mfg_runtime` | The site: equipment and every module wired together |
| [`service/`](service/README.md) | `mfg_service` | Sign-in, API, screens, the loop; Docker files |
| [`sim/`](sim/README.md) | `mfg_sim` | A simulated tool and line (continuous process), and a simulated phone assembly line |
| [`playbooks/`](playbooks/README.md) | — | Roles and procedures for the people |
| `tests/` | — | Rules across the repository |
| `docs/` | — | Learning page, knowledge base, manuals, design record |

Unversioned packages are at 0.1.0.

## Assumptions and where it applies

- Serialized, discrete assembly and test, with boards bought in; one site per
  service.
- Stations either speak OPC UA (with a counter, serial and result node) or can
  send their results to the line feed.
- People sign in through an OpenID Connect provider; roles are kept in the
  suite.
- One process writes a site's data; volumes fit one SQLite database per site.

## Limitations and where it doesn't apply

- **Not yet run on real equipment.** The OPC UA adapter is tested against a
  simulated station, not a real PLC.
- **One service process per site**, no high availability. If it stops,
  stations keep their last recipe and nothing new is pushed until it is back.
- **The Docker image has not been built yet** (no Docker on the development
  machine); the service itself is tested and was run locally.
- **Simulation only.** All thresholds and results come from simulated data.
  On a drifting, controlled tool the anomaly model needs regular refits.
- **No safety function.** Facility alarms inform and route work; protection
  of people stays on certified safety systems.
- **Thin where buying is better:** tickets, procurement and inventory are
  meant to feed the site's existing systems.
- Not for chemical, pharmaceutical or wafer processing lines as set up today.
- The offline control toolkit's own limits are in
  [its README](modules/control/README.md#limitations-and-where-it-doesnt-apply).

## Known issues

There are no open issues in this repository's GitHub issues. Known open
problems are recorded in the docs:

- A station controller only learns from cycles the adapter read: cycles
  missed between polls (next item) are not learned from.
- Only the latest station cycle can be read; cycles finished between polls
  are counted as missed, not recovered
  ([adapter README](adapters/opcua/README.md#limits)).
- After an anomaly-model refit, 2 of 37 judged runs were flagged in
  simulation, above the design rate
  ([knowledge: fault detection](docs/knowledge/fault-detection.md)).
- Rework that replaces a part does not unlink the old part, so genealogy
  over-includes; units in progress when the service stops are not resumed
  ([plan](docs/design/plans/2026-12-05-simulated-assembly-line.md#left-out)).
- Control toolkit: the gain-mismatch check reads high under feedback; the
  planner barely uses the data's gap when called directly; the tuning
  verdict depends on units
  ([control README](modules/control/README.md#known-issues)).

## Path forward

1. Connect the first real station: get its OPC UA node list and write its
   mapping (2026-12-04).
2. Agree with the board supplier which data comes with each board, and load
   it through the line feed (2026-12-04).
3. Build and run the Docker image on a plant server with the real identity
   provider.
4. ~~Chart station results~~: done 2026-12-04 (PR #13). Test values and
   fail shares per window are charted; a fail-share spike holds the station.
   ~~Control a station from its test values~~: done 2026-12-04 (PR #14).
5. ~~A simulated assembly line~~: done 2026-12-05 (PR #15). Closed-loop
   paste printing if relevant, and screens for serial lookup and yield
   (steps 5 and 6 of the
   [consumer-device plan](docs/design/plans/2026-12-03-consumer-device-assembly.md)).
6. Run a pilot on one station with the playbooks.
7. Several writing servers (PostgreSQL) only if the pilot needs it.

## Design decisions

The most important ones, newest first. The full log is
[DECISIONS.md](docs/design/DECISIONS.md).

- 2026-12-05: a simulated phone line (assembly, screws, functional test,
  rework) with supplier boards sent through the line feed; it resumes from
  stored counts after a restart, and a hold reaches equipment when placed.
- 2026-12-04: a controller may learn from station test values (mean first
  attempt per run); a self-running station is adjusted once per run learned
  from.
- 2026-12-04: station test results are charted (values, and fail share per
  time window judged by the exact binomial chance), first attempts only.
- 2026-12-04: OPC UA first and IPC-CFX dropped, because boards are bought
  from a contract manufacturer.
- 2026-12-04: a hold placed at the site is written to the station, so it
  stops the machine, not only the software.
- 2026-12-03: target industry is consumer devices; serials, not lots, are
  the unit of tracking.
- 2026-12-03: one SQLite database per site; modules look records up instead
  of loading logs.
- 2026-12-03: anomaly models warn when stale but are refitted only under an
  approved change, so a slow fault is never learned as normal.
- 2026-12-02: the service looks up change requests and accounts; it never
  trusts a record or a name handed to it.
- 2026-12-02: roles come only from suite accounts, not from the identity
  provider's groups; administrators hold no process rights.
- 2026-12-01: modules talk only through shared records, so each can be
  replaced on its own.

## Background knowledge

A newcomer needs traceability and yield, control charts, run-to-run control,
fault detection and equipment interfaces explained once; start with the
[knowledge base](docs/knowledge/README.md).

## Conventions, tests, contributing

- Modules import only `mfg_contracts`; the runtime and service may import
  everything; `tests/test_module_boundaries.py` enforces it.
- Each project has its own `pyproject.toml`, `src/` and `tests/`. Test file
  names are unique across the repository.
- Every change to the line is a change request; nothing stored is edited or
  deleted.
- Every random step is seeded. Timestamps carry a timezone and are stored in
  UTC.
- Run `pytest` before every commit. Record decisions in
  `docs/design/DECISIONS.md` and releases in `CHANGELOG.md`.
