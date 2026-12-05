# mfg_spc

Statistical process control on measurements and station test results.
Part of the [production system suite](../../README.md).

**Version** 0.2.0 · standard library and `mfg_contracts` only

## What it does

- One chart per parameter and context (tool, recipe, both or neither). What
  a point is depends on the chart's `source`:
  - `measurement`: the mean of a `Measurement`'s sites (`observe`).
  - `test_value`: the value of one unit's first-attempt `TestResult`, where
    `test_name` is the chart's parameter (`observe_test`).
  - `test_fail_share`: the share of units failing that test in each window
    of `window_minutes` (a p-chart, `observe_test`).
- Retests (attempt above 1) are never charted: they show how the repair went,
  not how the station runs.
- Western Electric rules: `beyond_3s` (critical), `two_of_three`,
  `four_of_five`, `eight_side`, `six_trend` (warnings). Points outside the
  specification limits raise a critical `out_of_spec` alarm.
- Limits are approved through a `control_limits` change request, used once.
  `estimate_limits(values)` proposes center and sigma from a baseline (sigma
  from the moving range, so drift does not widen it).
- `capability(values, lsl, usl)` gives Cpk and Ppk.
- Alarm IDs are deterministic, so replaying records raises nothing new.

## Fail-share charts (station pass/fail)

- Approve `center` as the usual fail share (for example 0.02); `sigma`
  follows from it and may be left out. `estimate_fail_share(passed)`
  proposes the center from a baseline with at least 5 failing units.
- Windows are aligned to multiples of `window_minutes` from midnight UTC
  (60 gives clock hours; 480 gives 00:00, 08:00 and 16:00 UTC). A window is
  charted when a result from a later window arrives, or by `flush(now)` once
  one more whole window has passed. The runtime calls `flush` on every tick.
- A result for a window already charted is left out and counted
  (`late_results`).
- Only more failures alarm. A window is beyond its limit when that many
  failures in that many units would happen less than 0.135 % of the time at
  the approved share: the exact binomial chance (`fail_share_limit`), not
  the ±3σ approximation. At a 2 % share the approximation would alarm on one
  failure in three units; the exact chance does not.
- Rules default to `beyond_3s` only; the zone rules assume roughly normal
  points, which small windows at low shares are not. `usl` caps the share
  (`out_of_spec`); `lsl` is refused.
- `chart_points(chart_id)` gives each point with its size and own limits.

## Attribute charts

`p_chart(failing, sizes)` for the share of failing units per sample and
`u_chart(defects, units)` for defects per unit, each with per-sample 3-sigma
limits (samples may differ in size). Give `center=` to monitor new samples
against an approved center.

## Limits

- Individuals and p-charts only; no X-bar/R, EWMA or live u-charts yet.
- A fail-share chart for any tool (`tool_id` None) mixes stations in one
  window; its alarms name no tool and so hold nothing.
- On a controlled tool, chart the outputs against limits set from controlled
  data; limits from before control was switched on will be too wide.
