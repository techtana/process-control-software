# Simulated consumer-device assembly line

**Status:** done 2026-12-05 (PR #15). This is step 4 of the
[consumer-device assembly plan](2026-12-03-consumer-device-assembly.md).

## Goal

The suite needs a line to run against before a real one is connected. The
simulator in `sim/` models a semiconductor-style process tool, so it can't
exercise serials, component genealogy, pass/fail tests, rework or supplier
data. The new line should let every module be tried end to end through the
real site runtime, the way the old simulator does for run-to-run control:

- serialized boards from the supplier;
- an assembly step that consumes components;
- a functional test with failures and rework.

## How the design was chosen

Four readers mapped the records, quality, runtime and service code. Three
designers then each drafted the line from a different angle:

- the smallest design that meets the plan;
- one that exercises every module;
- one that runs safely for long periods.

They agreed on most of the shape. The table lists the points where they
differed and what was taken.

| Question | Options | Taken |
|---|---|---|
| Where the code lives | One file / a subpackage of `mfg_sim` | A subpackage, `mfg_sim.assembly`: `faults.py`, `line.py` (engine and station adapters), `__init__.py` |
| Stations | 2 plus a rework bench that is not a tool / 4 / 5 with an audit station | 4: `ASSY-01`, `SCR-01`, `FCT-01`, `RWK-01`. Each work order's final measurement comes from functional test, so no audit station is needed. |
| How supplier board data arrives | As a station adapter / through the line feed | Through the line feed (`Site.ingest_line` as a `line_feed` account), as decided on 2026-12-04 |
| Restart | IDs tagged with the start time / resume from stored counts | Resume from stored counts (`resume_assembly_line`), so serials and wear carry on |
| Defect closure order | One global release order across stations / closure released by the finding station | The finding station releases the closure, after the open defect, from its own queue |
| Holds | Reach the station at the next dispatch / at once | At once: the runtime now passes a hold to equipment when it is placed (and the release when the last hold goes) |

## The line

```
supplier boards ─► ASSY-01 ─► SCR-01 ─► FCT-01 ─► shipped
                   assembly   screws    functional test
                                ▲          │ fail
                                └─ RWK-01 ◄┘ (repair and retest, or scrap)
```

- **Supplier.** The supplier is the electronics manufacturing service, `EMS-1`.
  When the line needs boards, a shipment of `shipment_size` arrives. Its data
  is held in the feed until a line-feed account sends it:
  - the shipment lot;
  - each board (`Unit`, with a panel);
  - the board's component lots at positions U1, U2 and U7 (`Assembly`);
  - the supplier's own test results (`EMS-1-ICT`: `ict`, with a retest now
    and then, and `board_current_ma`).

  Incoming inspection gets the material lot, the certificate and a ten-board
  sample (`Shipment`).
- **ASSY-01** makes a device serial (`DVnnnnnnn`) in work order
  `WO-nnnnn`. It links the board and a battery lot to the serial, and records
  the material it used (`MaterialUse`), so lot genealogy reaches the
  supplier.
- **SCR-01** drives the screws. It reports `torque` with limits 1.8 to 2.2 N m.
  The bit wears by `wear_per_cycle`, so without control the torque falls out
  of its limits after a few hundred cycles. The controller from PR #14,
  learning from `torque`, raises the setpoint to make up for it. The bit is
  changed every `bit_life` cycles (1,000 by default); torque then jumps back
  up and the controller follows within a few runs. Without bit changes no
  setpoint could keep torque in its limits after about 2,200 cycles.
- **FCT-01** tests `boot`, `idle_current_ma` and `rf_power_dbm`. A failure
  is reported as a `Defect` with a code and a location. Once every device
  of a work order has had its first test (or was scrapped before it), the
  order's first-attempt idle currents go out as a `Measurement`, for lot
  release.
- **RWK-01** runs once per repair. It closes the defect in one of three ways:
  - repaired: screws driven again, the device reflashed, or a part replaced;
  - no fault found;
  - scrapped: when repair fails, or after `max_attempts` at a station.

  Unless the device is scrapped, it goes back to the station it failed, as
  the next attempt.
- **Flow.** Units move one at a time. A buffer of `buffer` units sits between
  the stations. A held or slow station blocks the one before it. Assembly
  stops while `rework_buffer` units (50 by default) wait for rework.
- **Recipe.** A station runs nothing until it has a dispatched recipe.
- **Time.** The line's time is the caller's. Records are released when the
  cycle that made them ends.
- **Randomness.** Each board, device, attempt and cycle draws from its own
  random stream, so a run does not depend on how often the line is polled.

## Faults (scenario "demo")

| Fault | What it does | What should catch it |
|---|---|---|
| Bit wear (always on) | Torque drifts down about 0.001 N m per cycle | The torque controller |
| `BadComponentLot` U7 reel 2 | 60 % of its boards have weak RF; about half of those fail functional test, the rest ship | Rework; a field return traced by serial to the lot |
| `FixtureWear` from FCT cycle 200 | 30 % false `boot` failures; changing the pins clears them, which happens the first time the tester is held | A fail-share chart on `boot`, then a hold and a ticket |
| `FirmwareShift` work order 3 | Idle current is 30 mA high | Rework (reflash); lot release rejects the order |
| `CoaBias` shipment 3 | The certificate reads 6 mA off | Incoming inspection holds the shipment |

`LineTruth` records the real cause of every defect. Tests compare it with what
the site found.

## Changes outside the simulator

- **Runtime: holds.** `Site._react` passes a new hold to equipment that has
  `set_hold`. `release_hold` passes the release once no hold remains on that
  tool. Before, a hold reached the station only at its next dispatch.
- **Runtime: retests.** The controller skips retest runs, whose results are
  all later attempts, instead of waiting for a first attempt that never
  comes.
- **Runtime: restart.** `resume_assembly_line(site, line)` reads how many
  runs each station stored, how many boards each stored shipment held, and
  at which cycle each station was held. The line carries on after them:
  serials and wear continue, pins changed during a hold stay changed, and
  shipments the site never stored are sent again rather than stopping the
  start.
- **Service.** `equipment.kind = "assembly"`:
  - `[equipment]` takes the line's options and a `scenario`;
  - `feed_account` (default `ems-feed`) names the account the loop uses to
    send the supplier's data before each tick;
  - unknown options and wrong values are refused by `check-config`;
  - if sending the supplier's data fails, the loop collects nothing from
    the stations that step, so no record refers to a board the site lacks;
  - each shipment's certificate and ten-board sample are written to the log,
    for incoming inspection through `POST /api/v1/quality/material-lots`;
  - a line left standing for more than an hour skips the gap
    (`max_gap_s`) instead of building a backlog.

## Review

Four reviewers, each followed by a verifier who tried to refute every
finding, read the change before it was merged. 18 findings held up; the
important ones: bit wear without end, work-order measurements sent too early
or never, a service that could not start again after the supplier feed
failed, and rework piling up without limit. All were fixed in the same PR,
and a second, separate review checked the fixes.

## Left out

- **Part replacement in genealogy.** A repaired board keeps its old
  component lot, so containment includes too many units rather than too few.
  The records have no "removed" link yet.
- **Units in progress at a restart.** They are not resumed. Their records stop
  where they stopped, and an open defect waits for a technician
  (`close_defect`). A work order with such units gets no release
  measurement; the order in progress gets one from the devices built after
  the restart.
- **Automatic incoming inspection under the service.** The service logs
  each shipment's paperwork; a quality engineer enters it. Tests inspect
  shipments directly.
- **Traces and anomaly detection on stations.** OPC UA stations report none
  either.
- **Missed cycles.** Unlike the OPC UA adapter, the simulated stations buffer
  every cycle.
- **Faults in configuration files.** Faults can't be written in TOML; only
  the named scenarios can be chosen.
- **Other plan steps.** Paste printing (step 5) and the serial and yield
  screens (step 6).
