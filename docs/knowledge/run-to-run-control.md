# Run-to-run control

## What this is and why the project needs it

A machine's results drift: a screwdriver's clutch wears, a dispenser's
nozzle partly clogs, a printer's stencil shifts. Run-to-run (R2R) control
measures the result after each run (one unit, panel or lot) and nudges the
machine's settings before the next run, so results stay on target without a
person re-tuning it. This project started as an offline toolkit for designing
such controllers and now also runs one online.

## The ideas, built up from zero

**Thermostat between runs.** A thermostat measures the room and adjusts the
heater continuously. R2R does the same, but in steps: measure the finished
unit, decide a correction, apply it to the next unit. The settings it can
change are *setpoints* (also called knobs); the results it watches are
*outputs*.

**The model: gain plus disturbance.** Around its usual operating point a
process is close to linear:

output = gain × (setpoint − recipe value) + feedforward + disturbance + noise

- The **gain** (M) says how much each output moves per unit change of each
  setpoint. If raising the torque target by 0.1 Nm raises the measured torque
  by 0.1 Nm, the gain is 1.
- The **disturbance** is everything nobody set on purpose: wear, temperature,
  material. It changes slowly and is what the controller must cancel.
- **Noise** is the run-to-run scatter the controller cannot predict.
- **Feedforward** uses something measured *before* the run (an incoming
  part's thickness) to correct in advance, instead of waiting for the error.

**Estimating the disturbance.** After each measured run, the controller
compares what it got with what its model predicted and updates its estimate
of the disturbance. A Kalman filter does this weighting: it trusts a new
measurement more when measurements are precise and the disturbance moves
fast, and less when measurements are noisy. A simpler cousin is the EWMA
(exponentially weighted moving average): new estimate = λ × latest error +
(1 − λ) × old estimate, with λ between 0 and 1.

**Choosing the next setting.** With the disturbance estimated, the
controller picks setpoints that bring the predicted output to target. Model
predictive control (MPC) does this while respecting limits (how far each
setpoint may move, and the tool's range) and penalising large moves, so the
controller does not jump around on noise.

Example: target torque 1.50 Nm, estimated disturbance −0.08 Nm (the tool
under-delivers), gain 1. The controller raises the target setpoint by about
0.08 Nm. Because of the move penalty it may move slightly less in one step.

**What control cannot remove.** Feedback acts one run late. Disturbance that
changes faster than that (noise and quick wobble) passes straight through.
The best possible result is the *minimum-variance* benchmark (Harris index);
the offline toolkit compares a controller against it.

**Why identifying the gain needs experiments.** Under control, setpoints move
*because* the outputs moved, so a regression on running data mixes cause and
effect and gets the gain wrong. A designed experiment (DOE) moves setpoints
on purpose. The toolkit uses only DOE and open-loop runs for the gain.

## Rules of thumb and typical numbers

- Start with narrow adjustment limits; widen them through a change request.
- A gain wrong by up to about 50 % still controlled in simulation (below).
- If the controller often sits at a limit, the process has drifted beyond
  what offsets should fix: release a new recipe version instead.

## Common misconceptions and edge cases

- **Moving before you know anything.** A controller with no measurement yet
  assumes zero disturbance and may make a wild first move. The suite's
  controller holds the recipe until its first measured run.
- **More aggressive is not better.** Correcting fully for every point chases
  noise and increases variation.
- **Device assembly has fewer continuous knobs** than chip-making. R2R still
  fits solder-paste printing (paste inspection to printer offsets), placement
  offsets, dispensing volume and torque targets.

## How the project uses it

- Offline design: `modules/control/src/r2r_control/` (gain identification,
  experiment planner, simulator, optimizer, diagnostics). Theory:
  [`docs/architecture.md`](../architecture.md).
- Online controller: `modules/control/src/r2r_control/online/controller.py`
  (Kalman estimator and constrained MPC reused from the toolkit). An output
  is a measurement or a station test value (`output_sources`); on a station
  each cycle is one run, so the controller learns from every unit.
- Every adjustment is an automatic change request under a standing approval,
  inside approved limits (`modules/recipe`, `modules/change`, runtime).
- The workbench estimates gains from experiments
  (`modules/workbench/src/mfg_workbench/doe.py`).

## What we found

All on the simulated line:

- The online controller removed about two thirds of the open-loop error; the
  rest was fast disturbance no run-ahead controller can predict (2026-12-02).
- It still controlled with the gain off by 50 %; feedforward from incoming
  measurements cut the error to under a third of feedback alone (2026-12-02).
- Its first move, before any measurement, drove setpoints to their limits
  (y0 = 22.8 instead of about 13); fixed 2026-12-02 by holding the recipe
  until the first measurement.
- A 19-run experiment recovered the gain to within 0.1 (2026-12-02).
- A simulated screwdriver whose torque drifted down about 0.6 N m over 300
  cycles as its bit wore stayed within 0.1 N m of target when controlled
  from its own torque readings, inside a 0.5 N m adjustment limit
  (2026-12-04, `modules/control/tests/online/test_station_outputs.py`).
- Open in the toolkit: the gain-mismatch check reads high under feedback; see
  the [control README](../../modules/control/README.md#known-issues).

## Open questions

- Which device-line steps get a controller first (paste printing is planned).

## Sources and further reading

- E. Sachs, A. Hu, A. Ingolfsson, "Run by run process control: combining SPC
  and feedback control", *IEEE Transactions on Semiconductor Manufacturing*,
  1995: the EWMA run-to-run controller.
- T. J. Harris, "Assessment of control loop performance", *Canadian Journal
  of Chemical Engineering*, 1989: the minimum-variance benchmark.
- [`docs/project-closure.md`](../project-closure.md): what the offline
  toolkit assumes, checks and cannot do.
