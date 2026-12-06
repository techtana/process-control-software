# mfg_sim

A simulated tool, measurement station and line, and a simulated phone
assembly line. Both emit the shared records in
[`mfg_contracts`](../contracts/README.md), so a module can be built and
tested end to end with no real equipment.

**Version** 0.1.0 · needs `mfg_contracts` and numpy · Python 3.10 or newer

## What it simulates

- **A process tool.** It accepts a released recipe, an optional adjustment
  and an optional operator override, and reports a `Run` and a `TraceRef`.
  It refuses a recipe that is for another tool type, is not released, or names
  setpoints or sensors it does not have. Setpoints outside their range are
  limited, and the run records both the requested and the applied value.
- **A process.** Outputs respond linearly to setpoints and to incoming
  material, plus a slowly drifting, autocorrelated disturbance and noise. This
  is the same model the `r2r_control` synthetic generator uses.
- **A measurement station.** Results arrive after a delay, carry noise, hold
  one value per site, and can cover only a fraction of lots.
- **Faults.** A `Fault` shifts chosen outputs and one sensor trace for a range
  of runs, so detection modules have something to find.

## Use

```python
from mfg_sim import build_line

setup = build_line(seed=0)          # tool, plant, released recipe, change request
for _ in range(10):
    step = setup.line.run_lot(setup.recipe)
    for record in step.records:     # Lot, Measurements, Run, TraceRef, in order
        print(record)
```

`build_line` options include `sampling` (fraction of lots measured),
`metrology_delay_s`, `faults`, `setpoint_range` and the plant settings
(`drift_std`, `dist_std`, `noise_level`). The same seed always gives the same
records.

## What a module under test may read

Everything in `step.records`. Not `step.true_outputs` and not `setup.plant`:
those are the hidden truth, there for the simulator and for test assertions.

## The assembly line (`mfg_sim.assembly`)

Four stations build phones from boards bought from a supplier (`EMS-1`):

| Station | Does | Reports |
|---|---|---|
| `ASSY-01` | Builds a device serial (`DV0000001`) in a work order from a board and a battery lot | `Unit`, `Run`, `Assembly`, `MaterialUse` |
| `SCR-01` | Drives the screws; the bit wears and is changed every `bit_life` cycles (1,000) | `torque` (limits 1.8 to 2.2) |
| `FCT-01` | Functional test | `boot`, `idle_current_ma`, `rf_power_dbm`; a `Defect` on failure; once every device of a work order is tested, the order's first idle currents as a `Measurement` |
| `RWK-01` | Repairs, finds no fault, or scraps; the device goes back to the station it failed. Assembly stops while `rework_buffer` units (50) wait | The defect's closure |

The supplier's data (shipment lots, boards with their component lots,
the supplier's own tests) waits in `setup.feed` until a `line_feed` account
sends it to the site; `feed.pending(now)` offers it and `feed.commit(records)`
marks it sent. Incoming inspection gets each shipment's certificate and a
ten-board sample from `setup.feed.shipments` (`feed.take_shipments()` hands
them over once).

```python
from mfg_sim.assembly import build_assembly_line

setup = build_assembly_line(seed=0, scenario="demo")   # or "quiet", or faults=(...)
# Each station in setup.stations is equipment for mfg_runtime.Site: it runs
# once a recipe from setup.recipes is dispatched to it, and its poll(now)
# returns the records of the cycles finished by then.
```

Faults: `TorqueShift`, `BadComponentLot`, `FixtureWear`, `FirmwareShift`,
`CoaBias`. The `demo` scenario has one of each kind but the torque shift
(bit wear is always on). `setup.line.truth` (`LineTruth`) is the hidden
truth: the real cause of every defect, the weak boards, the devices shipped
and the faulty ones among them.

The line runs on the caller's clock, and each board, device, attempt and
cycle has its own random stream, so the same seed gives the same records
however often the stations are polled. After a restart,
`mfg_runtime.resume_assembly_line(site, setup.line)` carries the line on from
the counts the site stored. Design and the faults in detail:
[the plan](../docs/design/plans/2026-12-05-simulated-assembly-line.md).

## Limits

- One tool, one chamber, one product, one recipe per run.
- The process is linear and has no memory between runs beyond the disturbance.
- Traces are simple ramp-and-hold shapes kept in memory, not realistic sensor
  signals.
- Assembly line: one product; no traces on its stations; a part replaced in
  rework stays linked in genealogy; units in progress at a restart are not
  resumed.

## Tests

```bash
pytest
```
