# Fault detection on sensor data

## What this is and why the project needs it

A machine can go wrong long before its products fail inspection: a bearing
starts to drag, a vacuum line leaks, a sensor drifts. The machine's own
sensors usually show it first, but there are many of them and each one alone
looks almost normal. Fault detection (FDC, "fault detection and
classification") watches all of them together and flags a run whose overall
pattern is unusual. The suite uses it to hold a tool and open a repair ticket.

## The ideas, built up from zero

**Traces and features.** During a run each sensor produces a *trace*: its
readings over time. Comparing whole traces is hard, so each trace is
summarised by a few *features*: the average and the scatter over the steady
middle part of the run. The ramps at the start and end are left out because
they vary for harmless reasons.

**Learning "normal" from a baseline.** Take a set of known-good runs, the
*baseline*. Features move together: when the motor works harder, current and
temperature rise together. Principal component analysis (PCA) finds these
shared directions of movement. A healthy run moves along them; a faulty run
often moves in a new direction, or too far along a usual one.

**Two scores.** For each new run:

- **T² (Hotelling's T-squared)** measures how far the run is *along* the
  usual directions, compared with how far healthy runs went. It is like a
  distance that counts a step in a usually-quiet direction as larger than
  the same step in a busy one.
- **SPE (squared prediction error)** measures how far the run sits *outside*
  the usual directions: the part the baseline pattern cannot explain. A new
  kind of fault often shows here first.

Each score has a limit set from statistics for a chosen false-alarm rate
(0.5 % in the suite): the F distribution for T², and an approximation by Box
for SPE. A run past a limit is flagged, and the alarm names the features
that contribute most, which points the technician at the sensor.

**Setpoint changes are not faults.** A controller that raises the torque
target also raises the motor current, on purpose. If the model ignored that,
every adjustment would look like a fault. The suite first removes the part
of each feature that the setpoints explain (a linear fit on the baseline),
and judges only what is left.

**When the model must not judge.** That correction is only trustworthy for
setpoints like those in the baseline. If a controller has moved the
setpoints outside that range, or in a direction the baseline never moved in,
the model would be extrapolating. The suite then reports the run as "not
judged" instead of guessing.

**Persistence.** One flagged run is a warning; two in a row are critical and
hold the tool. This trades a little speed for far fewer false holds.

## Rules of thumb and typical numbers

- The baseline needs at least twice as many runs as features, and at least
  20 (the suite enforces this).
- Expect about 1 to 2 % of healthy judged runs to cross the limit in
  practice, more than the nominal 0.5 % (simulation, below).
- Refit when many runs go unjudged; the suite warns at 25 % of the last 50.

## Common misconceptions and edge cases

- **SPE with too few leftover directions is unreliable.** When the model
  keeps almost every direction, SPE rests on one or two weak directions and
  raises many false alarms. The suite then uses T² alone.
- **A refit can teach the model a fault.** Refitting on runs that already
  carry a slow fault makes the fault look normal. The suite never refits by
  itself; a person approves the exact runs.
- **Peak values are noisy.** The maximum of a noisy trace jumps around; the
  suite leaves it out of the default features.

## How the project uses it

- `modules/fdc/src/mfg_fdc/model.py`: features, PCA, T², SPE, setpoint
  correction, the "not judged" check.
- `modules/fdc/src/mfg_fdc/monitor.py`: baselines, persistence, unjudged
  share, refit.
- Runtime: model fits and refits are `fdc_model` change requests; a critical
  alarm holds the tool and opens a priority 1 ticket
  (`runtime/src/mfg_runtime/site.py`).
- Traces are stored as files by `modules/traces`.

## What we found

All on the simulated line:

- SPE resting on one or two leftover directions gave 4 to 12 % false alarms;
  fixed 2026-12-02 by using T² alone in that case.
- Runs with setpoints outside the baseline gave readings up to about 1,000
  times the limit on healthy runs; fixed by not judging them (2026-12-02).
- With a 100-run baseline, 1 to 2 % of healthy judged runs crossed the limit,
  and a sensor shift was caught within its first two runs.
- On a drifting controlled tool with a 40-run first baseline, 96 % of runs
  were unjudged after 200 runs; a refit from the last 100 runs brought that to
  26 % over the next 60 runs, with 2 of 37 judged runs flagged (2026-12-03).

## Open questions

- Assembly stations report few traces; whole-curve analysis (for example
  torque against angle) is not built.

## Sources and further reading

- J. F. MacGregor and T. Kourti, "Statistical process control of
  multivariate processes", *Control Engineering Practice*, 1995: PCA-based
  monitoring with T² and SPE.
- J. E. Jackson and G. S. Mudholkar, "Control procedures for residuals
  associated with principal component analysis", *Technometrics*, 1979: SPE
  limits.
- N. D. Tracy, J. C. Young and R. L. Mason, "Multivariate control charts for
  individual observations", *Journal of Quality Technology*, 1992: T² limits
  for new observations.
