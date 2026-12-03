# mfg_workbench

Tools for process and equipment engineers. Part of the
[production system suite](../../README.md).

**Version** 0.1.0 · needs numpy, pandas and scipy

- `run_table(records)`: one row per run from line records, with setpoints
  asked for and applied, incoming measurements, and results (site mean and
  spread).
- `full_factorial`, `fractional_factorial`: two-level designs in random order,
  with centre points.
- `fit_effects`: effects with standard errors and p-values, in coded units,
  with optional interactions and covariates (such as incoming measurements).
- `gain_from_effects`: the gain in the form the online controller takes.
- `propose_setpoints`: the smallest setpoint change that reaches the targets,
  within allowed changes. A proposal for a new recipe version, not a change.
- `sample_size_two_means`: runs needed to detect a difference.

## AI skill

[`skills/process-experiment/SKILL.md`](skills/process-experiment/SKILL.md)
tells an AI assistant how to plan, run and analyse an experiment with this
package, and what it must not decide on the engineer's behalf. Copy it into
your assistant's skills folder (for Claude Code, `.claude/skills/`).
