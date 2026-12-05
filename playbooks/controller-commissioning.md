# Controller commissioning

Turning on automatic run-to-run control for one tool and recipe.

## Before

1. **Gain.** Identify it offline from a DOE (`r2r_control` component 1, or the
   workbench `gain_from_effects`). Without a DOE the gain is not trustworthy;
   do not commission.
2. **Simulate.** Run the offline simulator with the gain off by ±50 % and the
   measured noise and delay. The controller must still reduce variation in
   every case.
3. **Adjustment limits.** Set how far each setpoint may move from the recipe
   (`adjustment_limits` change). Setpoints left out may not move at all
   (**enforced**). Start narrow.
4. **SPC and anomaly detection** are already running on the tool, so a
   misbehaving controller is caught.
5. **Station outputs.** On an assembly station the output is usually a test
   value the station reports (torque, press force, angle). Name it in
   `output_sources` as `test_value`; the test name is the output name. Check
   that the station reports the setpoints it actually used with every cycle;
   otherwise every run is skipped.

## Turn on

1. Change request `standing_approval` / `adjustment:control`, approved by the
   process control engineer's approver, and marked applied. Only then does the
   controller act (**enforced**).
2. Attach it (`POST /api/v1/controllers`, or `Site.attach_controller`). It
   rebuilds its estimate from runs already collected, survives restarts, and
   holds the recipe unchanged until it has seen its first measured run.
   A station that runs by itself gets a new adjustment after each cycle it
   learned from, at the next dispatch.
3. Every adjustment is then its own automatic change request, recorded and
   traceable from the run (**enforced**).

## Watch

For the first two weeks, daily:

- output error versus the open-loop baseline (SPC charts);
- how often recommendations sit at a limit (`at_limit`) — often means the
  limits are too tight or the process has drifted beyond what the recipe
  should handle; it calls for a new recipe version, not wider limits;
- runs the controller skipped (`OnlineController.skipped`), such as missing
  measurements, a unit with no first-attempt value, or no setpoints used;
- "adjustment refused" control alarms, which should never happen.

## Turn off

Roll back the standing approval with a reason. Automatic changes stop at once
(**enforced**). The tool keeps its last accepted adjustment; to remove it,
release the recipe again or release a version without offsets.
