# mfg_spc

Statistical process control on measurements. Part of the
[production system suite](../../README.md).

**Version** 0.1.0 · standard library and `mfg_contracts` only

## What it does

- One chart per measured parameter and context (tool, recipe, both or
  neither). A point is the mean of the measurement's sites.
- Western Electric rules: `beyond_3s` (critical), `two_of_three`,
  `four_of_five`, `eight_side`, `six_trend` (warnings). Points outside the
  specification limits raise a critical `out_of_spec` alarm.
- Limits are approved through a `control_limits` change request, used once.
  `estimate_limits(values)` proposes center and sigma from a baseline (sigma
  from the moving range, so drift does not widen it).
- `capability(values, lsl, usl)` gives Cpk and Ppk.
- Alarm IDs are deterministic, so replaying measurements raises nothing new.

## Limits

- Individuals charts only; no X-bar/R or EWMA charts yet.
- On a controlled tool, chart the outputs against limits set from controlled
  data; limits from before control was switched on will be too wide.
