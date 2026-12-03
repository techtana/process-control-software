# Facility monitoring and safety

## The boundary

**This software is not a safety system.** Toxic and flammable gas detection,
leak detection, fire, exhaust loss interlocks and emergency shut-offs that
protect people must run on dedicated, certified safety systems, with their
own sensors, logic, alarms and shut-off valves, designed and tested to the
site's safety standards.

The facility module may read the same signals, or copies of them, to:

- keep a history and show trends;
- warn early, before a safety limit is reached (near-limit and rate alarms);
- notice a sensor that has gone silent;
- open and track the repair work.

If this software stops, crashes or is wrong, nobody's safety may depend on it.
Its alarms never put a tool on hold or shut anything off (**enforced**: the
runtime does not hold tools on facility alarms).

## Setting up an asset

1. Add the asset to the master data as a `ToolDef` with one `SENSOR`
   parameter per signal. `lower` and `upper` are the monitoring limits, which
   should sit inside the safety system's own trip points, so this module warns
   first.
2. Set rate-of-change limits where a fast change matters (exhaust pressure,
   chiller temperature).
3. Set `silent_after_s` to a few times the normal reporting period.
4. Record the limits in a `procedure` change request.

## When a facility alarm opens a ticket

Follow the site's safety procedure first if the safety system has also
alarmed. Otherwise treat it as a maintenance ticket (see
[maintenance](maintenance.md)).
