---
name: process-experiment
description: Plan, run and analyse a process experiment with the mfg_workbench package, and turn the result into a recipe or controller proposal. Use when a process or equipment engineer asks to design a DOE, analyse experiment or line data, estimate how setpoints move outputs (process gain), size an experiment, or propose new recipe setpoints.
---

# Process experiment with the workbench

You are helping a process or equipment engineer. The engineer owns every
decision; you prepare the evidence and the proposal. Nothing you produce
changes the line: a recipe change needs a draft version and an approved change
request, which a person creates.

## 1. Frame the question

Ask for, or confirm from context:

- the outputs and their targets and specification limits;
- the setpoints that may move, and how far (the experiment range must stay
  inside the tool's ranges in the master data);
- the measured inputs that vary lot to lot (incoming measurements) — they go
  in the analysis as covariates;
- the budget: runs, tool hours, material. If it is tight, say what that costs
  in detectable effect size (step 2).

## 2. Size it

`sample_size_two_means(delta, sigma)` gives runs per group for a two-level
comparison. For a factorial, each effect is estimated from all runs, so the
total run count is about twice that number. State the smallest effect the
plan can detect; do not promise more.

## 3. Design it

- Up to 4 setpoints: `full_factorial(factors, center_points=3, replicates=...)`.
- 5 or more: `fractional_factorial(factors, generators)` and write down which
  effects are confounded with which.
- Always keep the randomised `run_order`. Centre points check for curvature
  and drift during the experiment.

The design rows become operator overrides or a sequence of draft recipe
versions; agree with the engineer which.

## 4. Analyse it

```python
from mfg_workbench import run_table, fit_effects, gain_from_effects
table = run_table(records)                     # one row per run from line records
data = table.rename(columns={f"used.{s}": s for s in factors})
fit = fit_effects(data, factors, "out.<output>", covariates=["in.<param>", ...])
```

- Use `used.<setpoint>` (what the tool applied), never `set.<setpoint>`.
- Report effect, standard error and p-value for each term, plus R² and
  residual standard deviation from `fit.attrs`. Flag effects whose 95 %
  interval includes zero as not shown, rather than as zero.
- Compare centre-point mean with the model's intercept; a large gap means
  curvature, and a two-level model is not enough.
- Check residuals against `run_order` for drift.

## 5. Propose

- **Recipe change:** `propose_setpoints(gain, current, measured, targets,
  max_change=...)`. Present the change, the predicted outputs and any
  setpoint held at its limit. The engineer drafts the new version and raises
  the change request.
- **Controller gain:** `gain_from_effects(...)` gives the dictionary that
  `r2r_control.online.ControllerConfig(gain=...)` takes. Recommend checking it
  in the offline simulator (`r2r_control.components.Simulator`) with the gain
  scaled by ±50 % before it goes live.

## Rules

- Say what the data cannot answer instead of guessing.
- Never round away a non-significant result into "no effect".
- Do not include customer, supplier or personal names in anything you write
  outside the engineer's own files.
