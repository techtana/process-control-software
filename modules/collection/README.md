# mfg_collection

Fast-path data collection: lots, runs, measurements, trace references and
material use, joined and checked, and pushed to subscribers as they arrive.
Part of the [production system suite](../../README.md).

**Version** 0.1.0 · standard library and `mfg_contracts` only

## What it does

- Accepts records delivered at least once and in any order. Duplicates are
  ignored; the same ID with different content is refused.
- Checks joins: a measurement's lot matches its run's lot; a trace's tool
  matches its run's tool. A record that refers to something not yet received
  is held and accepted when that arrives.
- Pushes every accepted record to subscribers at once. A failing subscriber
  is recorded in `subscriber_errors` and does not stop collection.
- Answers run-tracking questions: `run`, `runs(tool_id=, recipe_id=, since=)`,
  `lot_history`, `measurements`, `incoming`, `traces`, `material_uses`.
- For serialized production: `unit`, `units`, `unit_runs`, `test_results`,
  `defects`, `components`, `where_used` (every finished unit containing a
  component lot or sub-assembly, through sub-assemblies) and `unit_history`.
  A test or defect naming a run must be for a unit that run processed, on the
  same tool. Closing a defect is accepted as an update; any other change to a
  stored record is refused.

## Limits

- Held records live in memory only. After a restart the sender must resend
  anything not in an `IngestReport.accepted` list.
- In-process and single-writer. Latency is a function call.
- Nothing is cached: every question is a lookup in the store, so memory does
  not grow with the number of lots. Use the SQLite store for real sites;
  with the file or memory stores lookups scan.
