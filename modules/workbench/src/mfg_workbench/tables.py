"""Turn line records into one analysis table: one row per run."""

from __future__ import annotations

from typing import Iterable

import numpy as np
import pandas as pd

from mfg_contracts import Measurement, Record, Run


def run_table(records: Iterable[Record]) -> pd.DataFrame:
    """One row per run, from any mix of records.

    Columns: ``run_id``, ``lot_id``, ``tool_id``, ``chamber``, ``recipe``
    (``<id>@<version>``), ``adjustment_id``, ``started_at``, then
    ``set.<name>`` (setpoints asked for), ``used.<name>`` (setpoints applied),
    ``in.<parameter>`` (the lot's measurements before the run, site mean),
    ``out.<parameter>`` and ``out.<parameter>.sd`` (the run's results: site
    mean and spread across sites). Missing values are NaN.
    """
    runs: list[Run] = []
    by_run: dict[str, list[Measurement]] = {}
    by_lot: dict[str, list[Measurement]] = {}
    for r in records:
        if isinstance(r, Run):
            runs.append(r)
        elif isinstance(r, Measurement):
            if r.run_id is not None:
                by_run.setdefault(r.run_id, []).append(r)
            else:
                by_lot.setdefault(r.lot_id, []).append(r)
    rows = []
    for run in sorted(runs, key=lambda r: r.started_at):
        row = {"run_id": run.run_id, "lot_id": run.lot_id, "tool_id": run.tool_id,
               "chamber": run.chamber, "recipe": f"{run.recipe_id}@{run.recipe_version}",
               "adjustment_id": run.adjustment_id, "started_at": run.started_at}
        for k, v in run.setpoints_recommended.items():
            row[f"set.{k}"] = v
        for k, v in run.setpoints_used.items():
            row[f"used.{k}"] = v
        for m in by_lot.get(run.lot_id, ()):
            row[f"in.{m.parameter}"] = m.mean
        for m in by_run.get(run.run_id, ()):
            row[f"out.{m.parameter}"] = m.mean
            row[f"out.{m.parameter}.sd"] = float(np.std(m.values, ddof=1)) if len(m.values) > 1 \
                else np.nan
        rows.append(row)
    return pd.DataFrame(rows)
