# How the production system works

Checked against the code on 2026-12-04 (commit 15cbd5e).

This page teaches a developer or product owner new to the repository how the
whole suite fits together: its parts, what it is built on, how one station
cycle travels through it, where data lives, and where to start reading.

## What the production system does

A consumer-device line has stations that screw, dispense, press and test,
and people who set the stations up, watch the results, fix what breaks and
decide what ships. The suite sits between them. It keeps every approved
recipe and pushes it to the stations; it records every unit by serial
number with its tests, defects and parts; it watches results with control
charts and anomaly models and stops a station when something is wrong; and
it gives each person screens and actions that match their role. Every change
to the line, whether made by a person or by the automatic controller, is an
approved change request on record.

## The big picture

The suite has seven main parts. The **site service** is the only thing
people and other systems talk to. Inside it, the **runtime** holds the site
together: it is the only code that knows every module. The **modules** each
do one job (recipes, changes, collection, SPC, anomaly detection, quality and
more) and know nothing about each other. **Equipment adapters** talk to
stations. The **shared records** are the common language, and the **store**
keeps them.

```mermaid
flowchart LR
  People[People in browsers] -- HTTPS, HTML forms --> Service[Site service]
  Feeds[Test stations, line feed] -- HTTPS, JSON records --> Service
  Service -- calls, under one lock --> Runtime
  Runtime -- calls --> Modules[Modules: recipe, change, collection, SPC, FDC, quality...]
  Runtime -- poll, push recipe and hold --> Adapter[OPC UA adapter]
  Adapter -- OPC UA --> Station[Assembly station PLC]
  Modules -- shared records --> Store[(Site database)]
```
*Only the runtime knows every module; modules exchange shared records and never call each other.*

Developer detail:

- Site service: `service/src/mfg_service/` (`app.py` sign-in and sessions,
  `api.py` and `api_ops.py` the JSON API, `web.py` the screens, `runner.py`
  the loop).
- Runtime: `runtime/src/mfg_runtime/site.py` (class `Site`).
- Modules: one project each under `modules/`.
- Adapter: `adapters/opcua/src/mfg_opcua/station.py` (class `OpcUaStation`).
- Shared records and stores: `contracts/src/mfg_contracts/`.

## Key technologies and how they connect

Everything is Python 3.11 or newer. The service is a FastAPI web
application; data is kept in one SQLite database per site; stations are
reached over OPC UA. The numerical modules use NumPy and SciPy.

### Python dataclasses (the shared records)

Every record (`Run`, `Unit`, `TestResult`, `ChangeRequest` and so on) is a
frozen dataclass that checks itself when created and converts to and from
JSON. Defined in `contracts/src/mfg_contracts/`. The idea to hold on to: a
record never changes; a new state is a new copy appended to a log.

### SQLite

A database in one file, built into Python (`sqlite3`). The suite keeps every
module's log in one table in `site.db`, with indexed lookups
(`SqliteStore` in `contracts/src/mfg_contracts/store.py`). Writes use
write-ahead logging with full sync, so a returned write survives a crash.
The trap: it assumes one writing process, which is why the site folder is
locked. [Docs](https://www.sqlite.org/docs.html).

### FastAPI, Starlette and Uvicorn

FastAPI builds the web application and the JSON API on Starlette; Uvicorn
serves it. Wired in `service/src/mfg_service/app.py`. Request handlers that
use the runtime are plain functions that take the runtime's lock first.
[FastAPI docs](https://fastapi.tiangolo.com/).

### Jinja2

Renders the operator screens from templates in
`service/src/mfg_service/templates/`. Output is escaped by default, so a
record's text cannot inject markup.

### httpx2 and joserfc (sign-in)

The service signs people in with OpenID Connect, written directly on httpx2
(HTTP client) and joserfc (checks the signed tokens), in
`service/src/mfg_service/oidc.py`. The identity provider proves who someone
is; what they may do comes from their suite account.

### asyncua (OPC UA)

An open-source OPC UA library. The adapter uses its synchronous client; the
simulated station uses its server. The trap: each client runs its own
background thread, which must be stopped when the client is done.

### NumPy, SciPy and pandas

Used by the control toolkit, anomaly detection and the workbench for
linear algebra, statistics and tables.

### The technology map

```mermaid
flowchart LR
  Browser[Browser] -- HTTPS, HTML and signed cookie --> Uvicorn[Uvicorn and FastAPI]
  Client[API client or feed] -- HTTPS, JSON and bearer token --> Uvicorn
  Uvicorn -- HTTPS, JSON and JWT --> IdP[Identity provider]
  Uvicorn -- Python calls --> Runtime[Runtime and modules]
  Runtime -- SQL via sqlite3 --> DB[(site.db)]
  Runtime -- NumPy files --> Traces[(traces folder)]
  Runtime -- OPC UA binary over TCP --> PLC[Station PLC]
```
*One process serves the web, runs the loop and is the only writer of the site's files.*

| Data system | What it holds | Read and written by |
|---|---|---|
| `site.db` (SQLite) | Every module's records: accounts, changes, recipes, runs, units, tests, defects, alarms, holds, tickets, controllers, quality | The runtime and modules, through `SqliteStore` |
| `traces/` folder | Sensor traces, one `.npy` file per run | `modules/traces` |
| `site.lock` | Marks the folder as open by one process | `runtime/src/mfg_runtime/lock.py` |
| Session cookie (browser) | Signed user ID, CSRF token, sign-in time | `app.py` |
| Identity provider | Who people are | Read at sign-in |
| Station PLC (OPC UA server) | Setpoints, cycle counter, serial, result, measured values, hold flag | The OPC UA adapter |

## Follow one everyday action

A screwdriving station finishes screwing a phone. Here is what happens,
from the station to the operator's screen.

1. The station's PLC writes the serial number, result and torque, and adds
   one to its cycle counter.
2. Every `loop.tick_seconds` the service's loop runs `Runner.step`
   (`service/src/mfg_service/runner.py`), which takes the lock and calls
   `Site.tick` (`runtime/src/mfg_runtime/site.py`).
3. `Site.tick` calls the adapter's `OpcUaStation.poll`
   (`adapters/opcua/src/mfg_opcua/station.py`). The counter moved, so it
   reads the cycle's nodes and returns records: the work order, the unit, a
   run naming the unit, one test result per measured value plus one for the
   cycle result, and a defect if the cycle was not OK.
4. The collector checks each record against what it refers to and stores it
   in `site.db` (`Collector.ingest`,
   `modules/collection/src/mfg_collection/collector.py`).
5. The runtime's `Site._on_record` hears every stored record. Measurements go
   to SPC (`SpcMonitor.observe`) and to any controller; station test
   results go to SPC (`SpcMonitor.observe_test`) and to any controller that
   learns from them (`Site._feed_controller`); traces go to anomaly
   detection. An alarm goes to `Site._react`, which holds the station
   (`HoldBoard.place`) and opens or escalates a ticket
   (`TicketQueue.from_alarm`).
6. The same step calls `Site.process_next` for each station listed in
   `loop.dispatch`: it writes the hold flag (`OpcUaStation.set_hold`) and
   pushes the released recipe if it changed (`OpcUaStation.process`).
7. A person opens the overview (`overview` in
   `service/src/mfg_service/web.py`), or looks the serial up through
   `GET /api/v1/units/{serial}`.

```mermaid
sequenceDiagram
  participant PLC as Station PLC
  participant Loop as Runner.step
  participant Site as Site (runtime)
  participant Coll as Collector
  participant Mods as SPC, FDC, holds, tickets
  PLC->>PLC: 1. cycle done, counter + 1
  Loop->>Site: 2. tick
  Site->>PLC: 3. poll: read counter and cycle nodes
  Site->>Coll: 4. ingest records
  Coll->>Site: 5. each stored record
  Site->>Mods: 5. check, alarm, hold, ticket
  Loop->>Site: 6. process_next
  Site->>PLC: 6. hold flag, recipe if changed
```
*The loop both collects and pushes; a hold reaches the station on the next step.*

## Where data lives

All of a site's state is in its folder: `site.db` and `traces/`. Nothing is
edited or deleted: a change is a new record appended to a log, and the
current state is the latest copy. There is one copy, written by one process,
so there is no question of which copy wins. Station PLCs hold only their
current cycle; the service copies it on each poll.

| Store | Holds | Where | Backed up by |
|---|---|---|---|
| `site.db` | All records | The site folder (a Docker volume in production) | `mfg-service backup`, safe while running |
| `traces/` | Trace samples | The site folder | Any file copy; files never change |
| Browser cookie | Session only | The browser | Not needed |
| Station PLC | The latest cycle | The station | Not needed: copied on each poll |

Opening a site reads only what it needs (recent chart points, anomaly
baselines, the last 500 runs per controller), so start-up does not slow
down as lots accumulate.

## Repository map

The folders form layers. Shared records are at the bottom; modules and
adapters use only them; the runtime uses everything below it; the service
uses the runtime. `tests/test_module_boundaries.py` enforces this.

```mermaid
flowchart BT
  Contracts[contracts: shared records and stores]
  Modules[modules: one job each]
  Adapters[adapters: equipment]
  Runtime[runtime: the site]
  Service[service: sign-in, API, screens, loop]
  Modules --> Contracts
  Adapters --> Contracts
  Runtime --> Modules
  Runtime --> Adapters
  Service --> Runtime
```
*Arrows point to what a layer may import; nothing imports upwards.*

| Folder | What it holds |
|---|---|
| `contracts/` | Shared records, the lookup interface, SQLite and file stores |
| `modules/` | access, change, recipe, collection, traces, control, spc, fdc, facility, maintenance, quality, resources, workbench |
| `adapters/` | `opcua`: the station adapter and a simulated station |
| `runtime/` | `Site`, holds, the site lock, the simulated-line adapter |
| `service/` | The web application, the loop, the `mfg-service` command, Docker files |
| `sim/` | A simulated continuous-process line used by many tests, and a simulated phone assembly line (`mfg_sim.assembly`) |
| `playbooks/` | Procedures for people |
| `tests/` | Rules across the repository |
| `docs/` | This page, the knowledge base, manuals, design record |

## Build and run

Install everything and run the tests:

```bash
pip install -r requirements-dev.txt
```

```bash
pytest
```

Run the service locally in developer mode (sign in by picking an account;
only allowed on 127.0.0.1): write a `site.toml` with `auth.mode = "dev"`,
set `MFG_SESSION_SECRET`, create two administrators with
`mfg-service bootstrap`, then:

```bash
mfg-service run --config site.toml
```

The [installation](../manuals/installation.md) and
[operations](../manuals/operations.md) manuals have the details.

## Ground rules for contributors

- **Modules import only `mfg_contracts`.** Otherwise a site cannot replace
  one module without touching others. Enforced by
  `tests/test_module_boundaries.py`.
- **Every change to the line is an approved change request, used once.**
  The runtime looks the request up in the change log; it never trusts one
  handed to it.
- **People act through the runtime with their user ID first.** The runtime
  checks the account and role, and records refusals.
- **Never edit or delete stored records.** Append a new copy; the logs are
  the audit trail.
- **Lookups use index fields only** (`INDEX` in
  `contracts/src/mfg_contracts/store.py`), so every lookup is indexed.
- **One process per site folder.** Close a `Site` (or use `with Site(...)`).
- **Stop every OPC UA client you start**, or its thread keeps the process
  alive.
- **Seed every random step; give every timestamp a timezone.**
- **Test file names are unique across the repository.**

## Where to start reading

| To change… | Start in | Then read |
|---|---|---|
| What a station reports | `adapters/opcua/src/mfg_opcua/station.py` | `mapping.py`, `adapters/opcua/README.md` |
| What happens to a stored record | `runtime/src/mfg_runtime/site.py` (`_on_record`, `_react`) | `modules/spc/src/mfg_spc/monitor.py` |
| A record's fields | `contracts/src/mfg_contracts/` | `store.py` (`INDEX`) |
| A screen | `service/src/mfg_service/web.py` | `templates/` |
| The API | `service/src/mfg_service/api.py`, `api_ops.py` | `views.py` |
| Who may do what | `modules/access/src/mfg_access/control.py` | `playbooks/README.md` |
| Yield and genealogy | `modules/quality/src/mfg_quality/yields.py` | `modules/collection/src/mfg_collection/collector.py` |
| The controller | `modules/control/src/r2r_control/online/controller.py` | `docs/knowledge/run-to-run-control.md` |

## Glossary and acronyms

Domain terms (yield, genealogy, control limits and so on) are in the
[knowledge base glossary](../knowledge/README.md#glossary). The project's
own names:

- **Site**: one plant's instance of the suite; one folder, one service.
- **Runtime**: the `Site` class that wires modules and equipment together.
- **Module**: a project under `modules/` that does one job.
- **Shared record**: a dataclass in `mfg_contracts`; the only thing modules
  exchange.
- **Store / log**: where records are appended; `SqliteLog` in production.
- **Adapter**: code that connects one kind of equipment.
- **Station**: one assembly or test machine.
- **Dispatch**: what a tool should run now: a recipe version plus any
  adjustment.
- **Standing approval**: an approved change that lets the controller make
  automatic adjustments inside limits.
- **Line feed**: the endpoint where test stations send records.

### Acronyms

| Acronym | Stands for | In this project |
|---|---|---|
| API | Application Programming Interface | The JSON interface at `/api/v1` |
| AMQP | Advanced Message Queuing Protocol | IPC-CFX's transport; not used here |
| CFX | Connected Factory Exchange (IPC-2591) | Electronics-line standard; dropped |
| CSRF | Cross-Site Request Forgery | Attack the session token on every form prevents |
| DOE | Design of Experiments | Planned experiments to measure gains (`workbench`) |
| DPU | Defects Per Unit | Yield measure in `quality` |
| EMS | Electronics Manufacturing Service | The supplier of the boards |
| EWMA | Exponentially Weighted Moving Average | A simple run-to-run estimator |
| FDC | Fault Detection and Classification | Anomaly detection on traces (`modules/fdc`) |
| FPY | First-Pass Yield | Share passing a station first time |
| HTML | HyperText Markup Language | The operator screens' page format |
| HTTP, HTTPS | Hypertext Transfer Protocol (Secure) | How browsers and API clients reach the service; HTTPS is the encrypted form |
| ID | Identifier | A unique name such as a serial number or user ID |
| JSON | JavaScript Object Notation | Text format of records on the wire |
| JWT | JSON Web Token | Signed sign-in tokens |
| LSL, USL | Lower, Upper Specification Limit | What a result must meet |
| MES | Manufacturing Execution System | Plant software that may send work orders |
| MHE | Moving Horizon Estimation | The control toolkit's estimator (`controller/mhe`) |
| MPC | Model Predictive Control | The controller's move calculation (`controller/mpc`) |
| OIDC | OpenID Connect | How people sign in (`oidc.py`) |
| OPC UA | Open Platform Communications Unified Architecture | Station interface (`adapters/opcua`) |
| PCA | Principal Component Analysis | Basis of the anomaly model |
| PKCE | Proof Key for Code Exchange | Protects the sign-in code exchange |
| PLC | Programmable Logic Controller | The computer running a station |
| R2R | Run-to-Run (control) | Adjusting between runs (`r2r_control`) |
| RTY | Rolled Throughput Yield | Chance of passing every station first time |
| SECS/GEM | SEMI Equipment Communications Standard / Generic Equipment Model | Wafer-fab interface; not used |
| SMT | Surface-Mount Technology | Board assembly; done by the supplier |
| SPC | Statistical Process Control | Control charts (`modules/spc`) |
| SPE | Squared Prediction Error | An anomaly score |
| SQL | Structured Query Language | How the store reads `site.db` |
| TCP | Transmission Control Protocol | The network transport OPC UA runs on |
| TOML | Tom's Obvious Minimal Language | Format of `site.toml` and station mappings |
| WAL | Write-Ahead Logging | SQLite's crash-safe write mode |

## Further reading

- [Knowledge base](../knowledge/README.md): the domain, from zero.
- [Design decisions](../design/DECISIONS.md) and
  [plans](../design/README.md).
- [Operator guide](../manuals/operator-guide.md),
  [operations manual](../manuals/operations.md),
  [installation](../manuals/installation.md),
  [troubleshooting](../manuals/troubleshooting.md).
- [Reference design](../reference-design.md): the full map of modules.
