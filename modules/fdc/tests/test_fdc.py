"""Fault detection: false-alarm rate, detection, setpoint adjustment, monitor."""

from datetime import datetime, timezone

import numpy as np
import pytest

from mfg_contracts import Run, Severity, TraceRef
from mfg_fdc import FdcError, FdcModel, FdcMonitor, summarize

T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
SENSORS = ("a", "b", "c")


def runs(n, seed, *, shift=None, setpoint_moves=0.0):
    """Synthetic traces: levels depend on a setpoint; ``shift`` adds to sensor b."""
    rng = np.random.default_rng(seed)
    out = []
    for i in range(n):
        u = setpoint_moves * rng.standard_normal()
        level = np.array([5.0, 2.0, 8.0]) * (1 + 0.05 * u * np.array([1, -2, 0.5]))
        t = np.linspace(0, 1, 50)
        profile = np.clip(np.minimum(t, 1 - t) / 0.1, 0, 1)
        data = level[:, None] * profile + 0.02 * rng.standard_normal((3, 50))
        if shift:
            data[1] += shift * profile
        out.append((summarize(data, SENSORS), {"u": u}, data))
    return out


def test_summarize_uses_the_steady_window():
    data = np.vstack([np.r_[np.zeros(10), np.full(30, 4.0), np.zeros(10)]])
    f = summarize(data, ["x"], features=("mean", "max"))
    assert f["x.mean"] == pytest.approx(4.0) and f["x.max"] == 4.0
    with pytest.raises(FdcError):
        summarize(data, ["x", "y"])


def test_false_alarm_rate_and_detection():
    train = runs(150, 1)
    model = FdcModel(sorted(train[0][0])).fit([f for f, _, _ in train])
    healthy = [model.score(f).fault for f, _, _ in runs(1000, 2)]
    assert np.mean(healthy) < 0.03
    faulty = [model.score(f) for f, _, _ in runs(50, 3, shift=0.2)]
    assert np.mean([s.fault for s in faulty]) > 0.95
    top = faulty[0].top(1)[0][0]
    assert top.startswith("b."), top


def test_setpoint_moves_are_not_faults_when_context_is_used():
    train = runs(150, 1, setpoint_moves=1.0)
    feats = [f for f, _, _ in train]
    plain = FdcModel(sorted(feats[0])).fit(feats)
    adjusted = FdcModel(sorted(feats[0]), ["u"]).fit(feats, [c for _, c, _ in train])
    test = runs(300, 2, setpoint_moves=2.0)          # bigger moves than seen in training
    plain_rate = np.mean([plain.score(f).fault for f, _, _ in test])
    adjusted_rate = np.mean([adjusted.score(f, c).fault for f, c, _ in test])
    assert adjusted_rate < 0.03 < plain_rate
    faulty = runs(50, 3, shift=0.2, setpoint_moves=2.0)
    assert np.mean([adjusted.score(f, c).fault for f, c, _ in faulty]) > 0.9


def test_model_needs_enough_runs_and_complete_rows():
    train = runs(10, 1)
    with pytest.raises(FdcError, match="at least"):
        FdcModel(sorted(train[0][0])).fit([f for f, _, _ in train])
    with pytest.raises(FdcError, match="not fitted"):
        FdcModel(["a.mean"]).score({"a.mean": 1})
    big = runs(60, 1)
    m = FdcModel(sorted(big[0][0])).fit([f for f, _, _ in big])
    with pytest.raises(FdcError, match="missing"):
        m.score({"a.mean": 1.0})


def test_monitor_collects_a_baseline_then_escalates_persistent_faults():
    mon = FdcMonitor(persist=2)

    def run_record(i, u):
        return Run(run_id=f"R{i}", lot_id=f"L{i}", tool_id="T1", recipe_id="RC",
                   recipe_version=1, setpoints_recommended={"u": 0.0},
                   setpoints_used={"u": float(u)}, started_at=T0, ended_at=T0)

    ref = TraceRef(trace_id="x", run_id="R0", tool_id="T1", sensors=SENSORS, n_samples=50,
                   sample_period_s=1, started_at=T0, uri="x")
    data = runs(80, 1, setpoint_moves=1.0)
    for i, (_, ctx, samples) in enumerate(data):
        assert mon.observe(run_record(i, ctx["u"]), ref, samples) is None
    assert mon.baseline_size("T1", "RC") == 80 and not mon.is_fitted("T1", "RC")
    mon.fit("T1", "RC")
    alarms = []
    for j, (_, ctx, samples) in enumerate(runs(3, 9, shift=0.3, setpoint_moves=1.0)):
        alarms.append(mon.observe(run_record(100 + j, ctx["u"]), ref, samples))
    assert [a.severity for a in alarms] == [Severity.WARNING, Severity.CRITICAL, Severity.CRITICAL]
    assert "top: b." in alarms[0].message
    with pytest.raises(FdcError, match="no baseline"):
        mon.fit("T9", "RC")


def test_setpoints_outside_the_baseline_are_not_judged():
    train = runs(150, 1, setpoint_moves=1.0)
    feats = [f for f, _, _ in train]
    model = FdcModel(sorted(feats[0]), ["u"]).fit(feats, [c for _, c, _ in train])
    inside = runs(50, 2, setpoint_moves=1.0)
    assert np.mean([model.score(f, c).extrapolated for f, c, _ in inside]) < 0.05
    far = runs(20, 3, setpoint_moves=20.0)
    scores = [model.score(f, c) for f, c, _ in far if abs(c["u"]) > 10]
    assert scores and all(s.extrapolated and not s.fault for s in scores)

    mon = FdcMonitor()
    ref = TraceRef(trace_id="x", run_id="R0", tool_id="T1", sensors=SENSORS, n_samples=50,
                   sample_period_s=1, started_at=T0, uri="x")

    def run_record(i, u):
        return Run(run_id=f"R{i}", lot_id=f"L{i}", tool_id="T1", recipe_id="RC",
                   recipe_version=1, setpoints_recommended={"u": 0.0},
                   setpoints_used={"u": float(u)}, started_at=T0, ended_at=T0)

    for i, (_, ctx, samples) in enumerate(train):
        mon.observe(run_record(i, ctx["u"]), ref, samples)
    mon.fit("T1", "RC")
    alarm = mon.observe(run_record(999, 50.0), ref, train[0][2])
    assert alarm.severity is Severity.INFO and "refit" in alarm.message


def test_t2_alone_when_too_few_directions_are_left():
    train = runs(150, 1)
    model = FdcModel(sorted(train[0][0])).fit([f for f, _, _ in train])
    assert not model.uses_spe and model.k == len(model.features)
    assert model.spe_limit == float("inf")
