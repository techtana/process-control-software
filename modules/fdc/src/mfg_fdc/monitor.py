"""Run-by-run fault detection for tools, with alarms."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Mapping, Sequence

import numpy as np

from mfg_contracts import Alarm, Run, Severity, TraceRef

from .model import FdcError, FdcModel, FdcScore, summarize

SOURCE = "fdc"


@dataclass
class _Entry:
    model: FdcModel | None = None
    baseline: list[tuple[dict, dict]] = field(default_factory=list)
    consecutive: int = 0


class FdcMonitor:
    """One model per (tool, recipe). Collects a baseline, then scores every run.

    A model is fitted from the first ``baseline_runs`` runs only when
    :meth:`fit` is called, so a person can first check the baseline was
    healthy. A run past its limits raises a warning; ``persist`` such runs in
    a row raise a critical alarm. A run whose setpoints the baseline did not
    cover raises an information alarm asking for a new baseline, and is not
    judged.

    ``store`` (optional) is a record log that alarms are appended to.
    """

    def __init__(self, store=None, *, use_context: bool = True, persist: int = 2,
                 alpha: float = 0.005, max_baseline: int = 200) -> None:
        self._store = store
        self.use_context = use_context
        self.persist = persist
        self.alpha = alpha
        self.max_baseline = max_baseline
        self._entries: dict[tuple[str, str], _Entry] = {}
        self.alarms: list[Alarm] = []
        self.scores: dict[str, FdcScore] = {}

    def _entry(self, run: Run) -> _Entry:
        return self._entries.setdefault((run.tool_id, run.recipe_id), _Entry())

    def baseline_size(self, tool_id: str, recipe_id: str) -> int:
        e = self._entries.get((tool_id, recipe_id))
        return 0 if e is None else len(e.baseline)

    def is_fitted(self, tool_id: str, recipe_id: str) -> bool:
        e = self._entries.get((tool_id, recipe_id))
        return e is not None and e.model is not None

    def fit(self, tool_id: str, recipe_id: str) -> FdcModel:
        """Fit the model from the baseline collected so far."""
        e = self._entries.get((tool_id, recipe_id))
        if e is None or not e.baseline:
            raise FdcError(f"no baseline runs for {tool_id!r} / {recipe_id!r}")
        feats, ctx = zip(*e.baseline)
        model = FdcModel(sorted(feats[0]), sorted(ctx[0]) if self.use_context else (),
                         alpha=self.alpha)
        model.fit(list(feats), list(ctx) if self.use_context else None)
        e.model = model
        return model

    def observe(self, run: Run, trace: TraceRef, samples: np.ndarray) -> Alarm | None:
        """Summarize one run. Before a fit it joins the baseline; after, it is scored."""
        features = summarize(samples, trace.sensors)
        context = dict(run.setpoints_used)
        e = self._entry(run)
        if e.model is None:
            if len(e.baseline) < self.max_baseline:
                e.baseline.append((features, context))
            return None
        score = e.model.score(features, context if self.use_context else None)
        self.scores[run.run_id] = score
        if score.extrapolated:
            return self._emit(Alarm(
                alarm_id=f"FDC-CTX-{run.run_id}", source=SOURCE, severity=Severity.INFO,
                message=(f"{run.tool_id}: run {run.run_id} used setpoints outside the anomaly "
                         "model baseline and was not judged; collect a new baseline and refit"),
                raised_at=run.ended_at, tool_id=run.tool_id, run_id=run.run_id))
        if not score.fault:
            e.consecutive = 0
            return None
        e.consecutive += 1
        severity = Severity.CRITICAL if e.consecutive >= self.persist else Severity.WARNING
        top = ", ".join(f"{name} {share:.0%}" for name, share in score.top(3))
        alarm = Alarm(alarm_id=f"FDC-{run.run_id}", source=SOURCE, severity=severity,
                      message=(f"{run.tool_id}: run {run.run_id} is {score.ratio:.1f}x past "
                               f"its fault limit ({e.consecutive} in a row); top: {top}"),
                      raised_at=run.ended_at, tool_id=run.tool_id, run_id=run.run_id,
                      parameter=score.top(1)[0][0])
        return self._emit(alarm)

    def _emit(self, alarm: Alarm) -> Alarm:
        if self._store is not None:
            self._store.append(alarm)
        self.alarms.append(alarm)
        return alarm
