# Statistical process control

## What this is and why the project needs it

Every process varies: no two screws are driven to exactly the same torque.
Statistical process control (SPC) is a way to tell ordinary variation, which
you should leave alone, from a real change, which needs someone to act. The
suite uses it to raise alarms and hold a tool before bad product piles up.

## The ideas, built up from zero

**Ordinary variation versus a real change.** Weigh yourself every morning and
the number wanders by half a kilo without meaning anything. A jump of three
kilos overnight means something. SPC puts numbers on that intuition. Its
inventor, Walter Shewhart, called the first kind *common-cause* variation and
the second *special-cause* variation.

**The control chart.** Plot a result over time, one point per unit or
sample. Draw a centre line at the usual value, and two *control limits*
three standard deviations above and below it. The standard deviation
(sigma, σ) measures the size of ordinary variation. If the process is
behaving as usual, almost all points (about 99.7 % when the variation is
roughly bell-shaped) stay inside the limits. A point outside is a signal.

**Estimating sigma without being fooled by drift.** If you simply compute the
standard deviation of a baseline that slowly drifted, the drift inflates
sigma and the limits become too wide. Instead, use the *moving range*: the
difference between each point and the one before. Drift barely changes the
step from one point to the next. The average moving range divided by the
constant 1.128 estimates sigma.

Example: baseline torques 1.50, 1.52, 1.49, 1.51, 1.50 Nm. The moving ranges
are 0.02, 0.03, 0.02, 0.01, with an average of 0.02. Sigma ≈ 0.02 / 1.128 ≈
0.018 Nm, so the limits are 1.50 ± 3 × 0.018 = 1.45 to 1.55 Nm.

**Run rules.** A single point beyond 3σ is the clearest signal, but smaller
patterns matter too. The Western Electric rules, used in this project:

| Rule | Pattern | Severity in the suite |
|---|---|---|
| `beyond_3s` | one point beyond 3σ | critical (holds the tool) |
| `two_of_three` | 2 of 3 points beyond 2σ on the same side | warning |
| `four_of_five` | 4 of 5 points beyond 1σ on the same side | warning |
| `eight_side` | 8 points in a row on one side of the centre | warning |
| `six_trend` | 6 points in a row rising, or falling | warning |

Each rule catches a different shape: a sudden jump, a modest shift, a slow
drift. Each also adds false alarms, which is why the rules in force are part
of the approved limits.

**Control limits are not specification limits.** Specification limits (LSL
and USL) say what the customer needs; control limits say what the process
usually does. A process can be in control and still out of spec (it is
consistently bad), or out of control and still in spec (it changed, but not
enough to hurt yet). The suite raises a critical `out_of_spec` alarm for a
point outside the spec whatever the rules say.

**Capability.** Cpk compares the spec to the process spread:
Cpk = (distance from the mean to the nearer spec limit) / 3σ. With mean
1.50 Nm, σ = 0.02 Nm and limits 1.30 to 1.70, Cpk = 0.20 / 0.06 ≈ 3.3. A Cpk
below 1 means some units fall outside the spec even when nothing is wrong.
Ppk is the same with the overall standard deviation, so it includes drift.

**Attribute charts.** Many results on a device line are pass/fail or defect
counts, not measurements. Two charts handle them:

- The **p-chart** follows the share of failing units per sample (an hour, a
  shift). If p̄ is the usual failing share and a sample has n units, its
  limits are p̄ ± 3 √(p̄(1 − p̄) / n). Smaller samples get wider limits. With
  p̄ = 2 % and n = 100: 0.02 ± 3 × 0.014, so the upper limit is 6.2 % and the
  lower limit is cut at 0.
- The **u-chart** follows defects per unit, with limits ū ± 3 √(ū / n).

The ±3σ formula for the p-chart is an approximation that only works when a
sample holds enough failures on average. With p̄ = 2 % and only 3 units,
one failing unit is a share of 33 %, which the formula puts 3.9σ above the
center, yet one failure in three units happens about 6 % of the time when
nothing is wrong. The exact answer comes from the binomial distribution:
the chance of at least k failures in n units when each fails with
probability p̄. A sample is a signal when that chance is below 0.135 %, the
chance of a point beyond 3σ on one side of a normal curve. For n = 3 at 2 %,
two failures have a chance of about 0.12 % and are a signal; a single
failure is not.

## Rules of thumb and typical numbers

- Use at least 20 points to estimate limits (the suite refuses fewer).
- Expect a few false alarms: even a perfect process crosses 3σ about 3 times
  in 1,000 points, and each extra rule adds more.
- Cpk of 1.33 or more is a common capability target in industry practice
  (source not recorded).

## Common misconceptions and edge cases

- **Adjusting after every point** ("tampering") makes variation worse. React
  to signals, not to noise.
- **Charting a controlled output.** When a controller keeps an output on
  target, its chart shows only what the controller could not remove. Set the
  limits from data taken with the controller running.
- **Charting a run's average hides spread inside the run.** The suite charts
  the mean of a measurement's sites.

## How the project uses it

- `modules/spc/src/mfg_spc/monitor.py`: charts, the five rules, spec alarms,
  `estimate_limits` (moving range) and `capability`.
- `modules/spc/src/mfg_spc/attribute.py`: `p_chart` and `u_chart` for
  analysis of past samples.
- Live charts on station results (`observe_test` in `monitor.py`): a
  `test_value` chart follows one test's value per unit; a `test_fail_share`
  chart is a p-chart per time window, judged by the exact binomial chance
  and only upward (fewer failures never alarm). Retests are left out. See
  [DECISIONS.md](../design/DECISIONS.md) (2026-12-04, PR #13).
- Limits are approved through a `control_limits` change request; a critical
  SPC alarm holds the tool (`runtime/src/mfg_runtime/site.py`). The playbook
  [alarm response](../../playbooks/alarm-response.md) says who acts.
- Lot release uses the spec limits on approved measurement charts.

## What we found

- 1,000 in-control points raised at most 8 critical alarms in the test
  (`modules/spc/tests/test_spc.py`), as the 3σ rate predicts.
- A drifting baseline did not widen the moving-range sigma (same test file).

## Open questions

- Which charts each real station needs, and their rules.
- X-bar/R and EWMA charts are not implemented, nor a live u-chart on
  defects.
- The right window length per station: long enough to hold several expected
  failures, short enough to catch a problem within a shift.

## Sources and further reading

- Western Electric Company, *Statistical Quality Control Handbook*, 1956:
  the origin of the run rules.
- Douglas C. Montgomery, *Introduction to Statistical Quality Control*,
  Wiley (many editions): control charts, moving range, capability,
  attribute charts.
