# Production system reference design

The standing map of the production system this repository is growing into:
the modules, how data moves between them, and the rules that hold everywhere.
As of 2026-12-02 every module has a first version, tested on a simulated
line; none has run on real equipment. For what is built and what is not, see
the
[scope plan](design/plans/2026-12-01-production-system-scope.md).

The suite is meant to run a real line. It is modular: each module can be
used, replaced or adjusted on its own, because business needs differ from
site to site.

## The modules

Thirteen modules in four layers. The equipment itself (the tool and the
computer attached to it) sits below layer 1 and is not ours to build.

### Layer 1: next to the equipment

| # | Module | What it does |
|---|---|---|
| 1 | Recipe and configuration management | The single source of truth for everything sent to a tool: process parameters, material load and unload settings, and which data the tool should report. Versioned. Sends the recipe to the tool computer and accepts adjustments from process control. |
| 2a | Data collection, fast path | Small, already-summarized data (measurement results, run summaries). High availability, low latency. Feeds control and SPC. |
| 2b | Data collection, bulk path | Raw sensor traces (time series from hundreds or thousands of sensors). Large, slower, kept long term. Feeds anomaly detection and engineering analysis. |

2a and 2b are separate because their requirements conflict: one must never be
late, the other must never lose volume.

### Layer 2: control and detection

| # | Module | Reads from | Acts on |
|---|---|---|---|
| 3 | Process control (R2R feedback and feedforward) | 2a | Sends adjustments to 1 |
| 4 | Statistical process control (SPC) on measurements | 2a | Alarms, holds |
| 5 | Tool anomaly detection (fault detection on sensor traces) | 2b | Alarms, tool holds, maintenance tickets (9) |
| 6 | Facility monitoring (gas, exhaust, chemical leaks, utilities) | Facility sensors | Alarms, tickets (9) |

### Layer 3: engineering and quality

| # | Module | What it does |
|---|---|---|
| 7 | Process engineering workbench | Fast, general analysis for process and equipment owners: experiment design, calculators, reusable analysis recipes, AI skills and instructions. Its output is a proposed recipe or controller change. |
| 8 | Incoming materials quality | Checks what suppliers send: vendor data, certificates, incoming inspection, supplier scorecards. |
| 9 | Maintenance and work management | Tickets and backlog for tool and facility repairs. |
| 10 | Product quality | Outgoing inspection before shipment; after shipment, complaints and returns, failure analysis, and corrective actions that go back to design, process or software. |

### Layer 4: running the operation

| # | Module | What it does |
|---|---|---|
| 11 | Change management | Every change to a recipe, controller, detection limit or procedure is proposed, reviewed, approved, applied and recorded. Cuts across all modules. |
| 12 | Materials, resources and procurement | Buying tools and chemicals, inventory, delivery timing, and sharing limited material, tool time and budget across teams that all want to run experiments. |
| 13 | Playbooks and standard operating procedures | How people and the systems work together: who responds to which alarm, how a recipe is released, how a vendor is qualified. |

## How data flows

```
                 ┌──────────── 11 change management (gates every write) ───────────┐
                 ▼                                                                 │
 7 workbench ─► 1 recipe mgmt ─► TOOL ─► 2a fast path ─► 3 process control ────────┘
                 ▲                │            │
                 │                │            └────────► 4 SPC ─────► alarms, holds
                 └── adjustments ─┘
                                  └────► 2b bulk path ──► 5 anomaly detection ─► 9 tickets
 facility sensors ─────────────────────────────────────► 6 facility monitoring ─► 9 tickets
 suppliers ─► 12 procurement ─► 8 incoming quality ─► line ─► 10 product quality ─► customer
                                                                    ▲                  │
                                                                    └── returns ───────┘
```

Automatic feedback adjustments are pre-approved within limits and logged
every time.

## Shared foundations

Three things every module depends on:

1. **Lot and run tracking.** Something must record which lot ran on which
   tool, with which recipe version, and when. Without it, a measurement cannot
   be tied to the run that produced it, and a customer return cannot be traced
   back to a process. In industry this is the manufacturing execution system.
   It is the spine that modules 2 to 5 and 10 all join on.
2. **Master data.** One shared list of tools, chambers, sensors, parameters,
   products and materials, with stable names. Every module refers to it.
3. **Users and roles.** Change management and approvals need to know who may
   do what.

## Rules that hold everywhere

- **Only recipe management writes to a tool.** Control, the workbench and
  people all go through module 1.
- **Every write is a recorded change.** Writes to module 1 pass through
  module 11, including automatic feedback adjustments.
- **Modules talk through shared records, never by importing each other.**
  This is what lets a site swap or adjust one module without touching the
  rest.
- **Safety systems stay independent.** Leak and gas alarms that protect
  people remain on dedicated, certified safety systems. Module 6 records,
  trends and routes their signals; it never replaces them.
