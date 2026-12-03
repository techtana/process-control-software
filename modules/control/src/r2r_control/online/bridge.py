"""Turn line records into the offline toolkit's ``EventTable``.

This is how data collected on the line reaches gain identification,
simulation and diagnosis. One row per run, in start order.

- ``<setpoint>_rec`` and ``<setpoint>_used`` come from the run.
- Feedforward columns are the lot's incoming measurements (site mean). A lot
  without one gets NaN; the offline toolkit does not accept missing
  feedforward values yet, so drop those rows or those columns first.
- Each output cell holds the site values, or NaN when the run was not measured;
  ``<output>_time`` is the measurement time in seconds since the epoch.
- ``control_off`` is True for runs with no adjustment, which ran the recipe as
  released. That is only a true control-off episode if the controller was
  switched off on purpose; check before using those rows as a baseline.
"""

from __future__ import annotations

from typing import Iterable, Sequence

import numpy as np
import pandas as pd

from mfg_contracts import Measurement, Run

from ..contracts.schema import EventTable


def event_table_from_records(runs: Iterable[Run], measurements: Iterable[Measurement],
                             outputs: Sequence[str], setpoints: Sequence[str] | None = None,
                             incoming: Sequence[str] = ()) -> EventTable:
    runs = sorted(runs, key=lambda r: r.started_at)
    if not runs:
        raise ValueError("no runs")
    setpoints = list(setpoints or sorted(runs[0].setpoints_used))
    by_run: dict[tuple[str, str], Measurement] = {}
    by_lot: dict[tuple[str, str], Measurement] = {}
    for m in measurements:
        if m.run_id is not None:
            by_run[(m.run_id, m.parameter)] = m
        else:
            by_lot[(m.lot_id, m.parameter)] = m
    rows = []
    for r in runs:
        row = {"timestamp": r.started_at.timestamp(), "control_off": r.adjustment_id is None,
               "run_id": r.run_id, "lot_id": r.lot_id}
        for s in setpoints:
            row[f"{s}_rec"] = r.setpoints_recommended[s]
            row[f"{s}_used"] = r.setpoints_used[s]
        for p in incoming:
            m = by_lot.get((r.lot_id, p))
            row[p] = m.mean if m is not None else np.nan
        for o in outputs:
            m = by_run.get((r.run_id, o))
            row[o] = np.array(m.values) if m is not None else np.array([np.nan])
            row[f"{o}_time"] = m.measured_at.timestamp() if m is not None else np.nan
        rows.append(row)
    return EventTable(
        frame=pd.DataFrame(rows),
        knob_cols_recommended=[f"{s}_rec" for s in setpoints],
        knob_cols_used=[f"{s}_used" for s in setpoints],
        ff_cols=list(incoming), y_cols=list(outputs),
        y_time_cols={o: f"{o}_time" for o in outputs},
        time_col="timestamp", control_off_col="control_off")
