# mfg_facility

Facility monitoring: gas, exhaust, water, power, chemical delivery and leak
sensors. Part of the [production system suite](../../README.md).

**Version** 0.1.0 · standard library and `mfg_contracts` only

> **Not a safety system.** Protection of people stays on dedicated, certified
> safety systems. This module records, trends, warns early and routes repair
> work. See [the facility playbook](../../playbooks/facility-safety.md).

## What it does

Assets are `ToolDef`s with `SENSOR` parameters; `lower` and `upper` are the
monitoring limits. Alarms: `out_of_range` (critical), `near_limit` (warning,
outer 10 % of the range), `rate` (warning, per-sensor rate limit), `silent`
(critical, no reading for `silent_after_s`). Range and silence alarms stay
active until the condition ends, with a deadband, and clearing is recorded.
