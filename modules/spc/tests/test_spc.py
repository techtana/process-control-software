"""Control charts, run rules, limits under change control, and replay."""

import itertools
import random
from datetime import datetime, timedelta, timezone

import pytest

from mfg_contracts import ChangeRequest, ChangeStatus, JsonlLog, Measurement, MemoryLog, Run, Severity
from mfg_spc import LIMITS_KIND, SpcError, SpcMonitor, capability, estimate_limits

T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
_ids = itertools.count(1)


def change(target="CH-Y", status=ChangeStatus.APPROVED):
    extra = {} if status is ChangeStatus.PROPOSED else dict(decided_by="qe", decided_at=T0)
    return ChangeRequest(change_id=f"C{next(_ids)}", target_kind=LIMITS_KIND, target_id=target,
                         summary="limits", proposed_by="pe", proposed_at=T0, status=status, **extra)


def point(i, value, tool="T1", parameter="y"):
    run = Run(run_id=f"R{i}", lot_id=f"L{i}", tool_id=tool, recipe_id="RC", recipe_version=1,
              setpoints_recommended={}, setpoints_used={}, started_at=T0, ended_at=T0)
    m = Measurement(measurement_id=f"M{i}", lot_id=f"L{i}", run_id=f"R{i}", parameter=parameter,
                    values=(value,), measured_at=T0 + timedelta(hours=i), source_tool_id="MET")
    return m, run


def monitor(rules=None, **kw):
    spc = SpcMonitor(MemoryLog(), clock=lambda: T0)
    args = dict(chart_id="CH-Y", parameter="y", center=0.0, sigma=1.0, tool_id="T1",
                change=change())
    if rules is not None:
        args["rules"] = rules
    args.update(kw)
    spc.set_limits(**args)
    return spc


def feed(spc, values, start=0, **kw):
    out = []
    for i, v in enumerate(values, start=start):
        out.extend(spc.observe(*point(i, v, **kw)))
    return out


@pytest.mark.parametrize("values, rule", [
    ([0.0, 3.2], "beyond_3s"),
    ([2.5, 0.0, 2.1], "two_of_three"),
    ([1.5, 1.2, 0.0, 1.1, 1.3], "four_of_five"),
    ([0.2] * 8, "eight_side"),
    ([-1.0, -0.6, -0.2, 0.2, 0.6, 1.0], "six_trend"),
    ([-2.5, -2.1], "two_of_three"),
])
def test_each_rule_fires_on_its_pattern(values, rule):
    alarms = feed(monitor(), values)
    assert rule in {a.alarm_id.rsplit("-", 1)[1] for a in alarms}


def test_rules_not_in_force_do_not_fire_and_spec_always_does():
    spc = monitor(rules=(), usl=2.0)
    alarms = feed(spc, [3.5, 0.2, 0.2, 0.2, 0.2, 0.2, 0.2, 0.2])
    assert [a.alarm_id.rsplit("-", 1)[1] for a in alarms] == ["out_of_spec"]
    assert alarms[0].severity is Severity.CRITICAL


def test_in_control_data_rarely_alarms():
    rng = random.Random(4)
    alarms = feed(monitor(), [rng.gauss(0, 1) for _ in range(1000)])
    assert len([a for a in alarms if a.severity is Severity.CRITICAL]) <= 8
    assert len(alarms) <= 40


def test_charts_follow_their_context():
    spc = monitor()
    assert feed(spc, [9.0], tool="T2") == []
    assert feed(spc, [9.0], parameter="z") == []
    assert len(feed(spc, [9.0])) == 1


def test_limits_need_an_approved_unused_change_for_that_chart():
    spc = SpcMonitor(MemoryLog(), clock=lambda: T0)
    args = dict(chart_id="CH-Y", parameter="y", center=0.0, sigma=1.0)
    for bad, msg in [(change(status=ChangeStatus.PROPOSED), "approved"),
                     (change(target="CH-Z"), "not control_limits"), (None, "approved")]:
        with pytest.raises(SpcError, match=msg):
            spc.set_limits(change=bad, **args)
    c = change()
    spc.set_limits(change=c, **args)
    with pytest.raises(SpcError, match="already been used"):
        spc.set_limits(change=c, **args)
    with pytest.raises(SpcError, match="unknown rules"):
        spc.set_limits(change=change(), rules=("nope",), **args)
    with pytest.raises(SpcError, match="positive"):
        spc.set_limits(change=change(), **{**args, "sigma": 0})


def test_replay_after_restart_raises_nothing_new(tmp_path):
    path = tmp_path / "spc.jsonl"
    spc = SpcMonitor(JsonlLog(path), clock=lambda: T0)
    spc.set_limits(chart_id="CH-Y", parameter="y", center=0, sigma=1, change=change())
    first = feed(spc, [0.1, 3.5, 0.2])
    assert len(first) == 1
    again = SpcMonitor(JsonlLog(path), clock=lambda: T0)
    assert again.charts() == spc.charts() and again.alarms == spc.alarms
    assert feed(again, [0.1, 3.5, 0.2]) == []
    assert again.points("CH-Y") == pytest.approx((0.1, 3.5, 0.2))


def test_estimate_limits_and_capability():
    rng = random.Random(1)
    values = [10 + rng.gauss(0, 0.5) for _ in range(400)]
    center, sigma = estimate_limits(values)
    assert center == pytest.approx(10, abs=0.1) and sigma == pytest.approx(0.5, rel=0.1)
    drifting = [v + 0.01 * i for i, v in enumerate(values)]
    assert estimate_limits(drifting)[1] == pytest.approx(sigma, rel=0.05), "drift must not widen sigma"
    cap = capability(values, lsl=8.5, usl=11.5)
    assert cap["cpk"] == pytest.approx(1.0, rel=0.15) and cap["n"] == 400
    with pytest.raises(SpcError, match="at least 20"):
        estimate_limits(values[:5])
