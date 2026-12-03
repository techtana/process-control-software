# mfg_sim

A simulated tool, measurement station and line. It emits the shared records
in [`mfg_contracts`](../contracts/README.md), so a module can be built and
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

## Limits

- One tool, one chamber, one product, one recipe per run.
- The process is linear and has no memory between runs beyond the disturbance.
- Traces are simple ramp-and-hold shapes kept in memory, not realistic sensor
  signals.

## Tests

```bash
pytest
```
