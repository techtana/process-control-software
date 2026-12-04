# mfg_fdc

Tool anomaly detection (fault detection) on sensor traces. Part of the
[production system suite](../../README.md).

**Version** 0.1.0 · needs numpy and scipy

## How it works

1. Each run's traces become features: mean and standard deviation of each
   sensor over the steady part of the run (`max` is available but off by
   default because it is noisy).
2. A model of healthy runs is fitted from a baseline, only when a person
   approves it (an `fdc_model` change through the runtime).
3. The part of each feature explained by the setpoints used is removed first,
   so controller adjustments are not mistaken for faults.
4. Each new run gets T² (and SPE when enough directions are left outside the
   model) against limits for the chosen false-alarm rate. One run past the
   limit is a warning; `persist` runs in a row are critical. The alarm names
   the features contributing most.
5. A run whose setpoints lie outside what the baseline covered is **not
   judged**; an information alarm asks for a new baseline.
6. `unjudged_share` measures the share of the last `window` (50) scored runs
   that were not judged, and `refit` fits a new model from given runs, such
   as the most recent ones. The runtime warns (and opens a ticket) when the
   share reaches 25 %, and refits from recent runs under an approved
   `fdc_model` change.

## Measured on the simulated line

On a controlled, drifting tool with a 100-run baseline: about 1–2 % of
healthy judged runs crossed the limit (so two in a row is rare), and a sensor
shift was caught on its first two runs. But 30–40 % of later runs were not
judged, because the controller had moved setpoints outside the baseline.

With a 40-run first baseline the unjudged share reached 96 % after 200 runs.
A refit from the last 100 runs brought it to 26 % over the next 60 runs, so
a drifting tool needs regular refits; and 2 of 37 judged runs after the
refit crossed the limit as single-run warnings, above the design rate. Both
numbers are from the simulated line only.

## Limits

- Linear setpoint correction; features are per-run summaries, not the shape
  of the trace.
- Models are per tool and recipe, with no transfer between tools.
