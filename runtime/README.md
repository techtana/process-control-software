# mfg_runtime

The site runtime for the [production system suite](../README.md): every module
wired together around the equipment. It is the only project that may import
the modules; the modules never import each other or it.

**Version** 0.1.0 · Python 3.10 or newer · a library: you call `tick` and
`process_next` from your own service loop; there is no scheduler, web service
or user interface yet

## What it does

- **Checks who is acting.** Every action a person takes starts with their
  user ID (`actor`). The runtime refuses it unless the account is active and
  its roles grant that permission (`mfg_access`), and records the refusal.
- **Looks up change requests instead of trusting them.** People raise and
  decide changes through the runtime (`propose_change`, `approve_change`,
  `reject_change`) and carry them out by change ID (`release_recipe`,
  `rollback_recipe`, `set_adjustment_limits`, `set_control_limits`, `fit_fdc`,
  `apply_change`, `roll_back_change`, `change_account`). The runtime fetches
  the change from the change log, checks it is approved, carries it out and
  marks it applied.
- **Closes the loop.** Equipment records go to collection, which pushes them
  to SPC, anomaly detection and the controllers. Station test results go to
  SPC too (values and fail shares); each `tick` also charts fail-share
  windows that have ended. A controller learns from measurements or from
  station test values, as its `output_sources` say; a run is learned from
  once every output has arrived (for test values, a first-attempt result for
  every unit the run names). Before each run the
  controller's recommendation becomes an automatic change and an adjustment,
  and recipe management dispatches the result to the equipment. A station
  that runs by itself (`autonomous`) has no lots, so it gets a new
  adjustment at the first dispatch after each run its controller learned
  from, not at every dispatch.
- **Routes alarms.** Critical SPC or anomaly alarms hold the tool, and the
  hold is passed at once to equipment that has `set_hold` (the release too,
  once no hold remains on the tool). Anomaly and
  facility warnings and critical alarms open or escalate a ticket. Facility
  alarms never hold a tool.
- **Survives restarts.** Each module keeps a named log in one SQLite
  database, `site.db`, in the site folder; traces are `.npy` files. Opening a
  site reads only what it needs (recent chart points, anomaly baselines,
  the last 500 runs per controller), not whole logs. `storage="jsonl"` keeps
  the old one-file-per-module layout; `migrate_to_sqlite(folder)` converts it. On start, chart points and anomaly models
  are rebuilt by replay, and `attach_controller` rebuilds the controller's
  estimate from collected runs.

## Use

```python
from mfg_runtime import Site, SimEquipment
from mfg_sim import build_line

setup = build_line(seed=0)
site = Site("data/site", [setup.tool], equipment=[SimEquipment(setup.line)])
site.access.bootstrap({"admin-1": "Admin One", "admin-2": "Admin Two"})
# admins add accounts through user_access changes (site.change_account);
# then, e.g.:
# c = site.propose_change("eng-1", target_kind="recipe", target_id="PROC-A@1", ...)
# site.approve_change("approver-1", c.change_id)
# site.release_recipe("eng-1", "PROC-A", 1, c.change_id)
site.tick()                                  # collect what equipment reported
site.process_next("SIM-TOOL-01", "PROC-A")   # run the next lot
site.status()                                # holds, tickets, pending changes, alarms
```

`runtime/tests/test_site.py` is a complete worked example: commissioning,
controlled production, a sensor fault that holds the tool and opens a ticket,
a hold release, and a restart.

For the simulated assembly line (`mfg_sim.assembly`), pass its
`stations` as equipment, send `setup.feed` through `site.ingest_line` as a
`line_feed` account, and after a restart call
`resume_assembly_line(site, setup.line)` so serials and tool wear carry on.
`runtime/tests/test_assembly_site.py` runs a day of it.

## Connecting real equipment

Write a class with the `Equipment` methods (`next_lot`, `process`, `poll`,
`samples`) for your tool interface. `SimEquipment` is the reference.

## Limits

- One process per site folder; the database assumes a single writer.
  `Site.backup(path)` copies it consistently while the site runs.
- Single-threaded: `tick` and `process_next` must not run at the same time.
- Controllers are stored (`controllers.jsonl`) and re-attached on start,
  with their estimates rebuilt from collected runs. Anomaly baselines and
  models are rebuilt from stored traces.
- The site folder is locked while a `Site` is open; call `close()` or use
  `with Site(...)`.
- No sign-in of its own: the caller must pass a user ID it has already
  authenticated. Do not expose the library to anything but that service.
