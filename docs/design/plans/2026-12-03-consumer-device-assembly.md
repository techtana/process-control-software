# Consumer-device assembly: what changes

**Status:** proposed on 2026-12-03, after the owner named the target: consumer
device manufacturing (electronics assembly, robotics and mechanical assembly,
test). Not chemical, not pharma, not semiconductor wafers. Step 1 done the
same day, with one addition: a line feed endpoint
(`POST /api/v1/line/records`) so test stations that only export results can
be connected before any adapter exists. Steps 2 to 6 are proposed.

## Why the suite needs more than an adapter

The suite was built around the semiconductor run-to-run picture: a *lot* goes
through a *tool*, a few continuous outputs are measured, and a controller
nudges setpoints between runs. Consumer-device lines work differently:

| Semiconductor picture (today) | Consumer-device line |
|---|---|
| Lot is the unit of tracking | Every device and board has a **serial number**; lots are work orders |
| Continuous measurements per lot | Mostly **pass/fail tests** with limits, and **defects** found by inspection (codes and locations) |
| Individuals SPC charts | **Yield** (first-pass, rolled throughput) and **attribute charts** (p, u) matter most |
| Recipe setpoints adjusted run to run | Fewer continuous knobs; feedback still applies to solder-paste printing (paste inspection to printer offsets), placement offsets, dispensing volume, torque |
| Material lots used by a run | **Component genealogy**: which reel, lot or sub-assembly went into which serial, at which position |
| Quality acts on lots | Field returns arrive **by serial**; containment is by component lot and build window |

## Equipment interfaces for this industry

SECS/GEM is out; it belongs to wafer fabs. Two standards cover most of a
consumer-device line:

- **IPC-CFX (IPC-2591)** for the electronics (SMT) part: printers, paste
  inspection, placement, reflow, optical inspection, test. Machines publish
  standard JSON messages over AMQP 1.0 (work started and completed, units
  processed and inspected, test results, faults, recipe activation, materials
  loaded). Board hand-over between machines uses IPC-HERMES-9852. Version 2.0
  was published in February 2025.
- **OPC UA** for robot cells and assembly stations, usually on a PLC:
  OPC 40010 (robotics), OPC 40001 (machinery basics), and joining or
  tightening specifications for screwdrivers. Each station still needs a
  mapping from its variables to runs, tests and defects.

Test stations often have neither and write result files or a database;
those need a small file or database adapter.

## Plan

1. **Discrete data model** (this step): serialized `Unit`s, `Assembly` links
   (component lot or sub-assembly into a serial, at a position), `TestResult`
   (pass/fail with value and limits), `Defect` (code, location, and later
   repair or scrap), and runs that name the units they processed. Collection
   answers unit history, where-used and builds-of. Quality gets first-pass
   and rolled throughput yield; SPC gets p- and u-charts.
2. **OPC UA adapter** for assembly and robot stations, tested against an
   in-process OPC UA server.
3. **IPC-CFX adapter** for SMT lines, tested against a local AMQP broker or an
   in-process stand-in.
4. **Simulated assembly line**: serialized boards, an assembly step with
   components, functional test with failures and rework, so every module can
   be exercised as for the semiconductor-style simulator. *Done 2026-12-05
   (PR #15): see [the simulated assembly line](2026-12-05-simulated-assembly-line.md).*
5. **Closed loop for paste printing**: paste inspection results to printer
   offsets, using the existing online controller.
6. **Screens**: unit lookup by serial (history, tests, defects, components),
   yield by station, return-by-serial investigation.

## Decided on 2026-12-04

**Boards are bought from an electronics manufacturing service.** So:

- The OPC UA adapter (step 2) comes first; it is built (2026-12-04).
- IPC-CFX (step 3) is dropped: there is no SMT line to connect.
- The supplier's board data (board serials, the component lots on each
  board, their test results) is received as incoming material through the
  line feed: each board becomes a `Unit` with its `Assembly` links and
  `TestResult`s, sent by a `line_feed` account. Final assembly then links each
  board serial into a device serial, so a field return traces to the
  supplier's component lots.
- Incoming inspection of boards (sampling, first-article checks, supplier
  scorecard on board yield) uses the quality module.

Sources on the standards:
[IPC-2591 CFX](https://www.electronics.org/ipc-2591-connected-factory-exchange-cfx),
[OPC Foundation: robotics companion specification](https://opcfoundation.org/news/press-releases/vdma-releases-opc-ua-companion-specifications-robotics-machine-vision/).
