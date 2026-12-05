"""Charts on station test results: values per unit, and fail share per window."""

import itertools
import math
from datetime import datetime, timedelta, timezone

import pytest

from mfg_contracts import (ChangeRequest, ChangeStatus, ContractError, ControlLimits, JsonlLog,
                           MemoryLog, Run, Severity, TestResult)
from mfg_spc import (LIMITS_KIND, TAIL, SpcError, SpcMonitor, estimate_fail_share,
                     fail_share_limit, window_start)

T0 = datetime(2027, 3, 1, 8, 0, tzinfo=timezone.utc)
_ids = itertools.count(1)


def change(target):
    return ChangeRequest(change_id=f"C{next(_ids)}", target_kind=LIMITS_KIND, target_id=target,
                         summary="limits", proposed_by="pe", proposed_at=T0,
                         status=ChangeStatus.APPROVED, decided_by="qe", decided_at=T0)


def result(i, *, passed=True, value=None, at=None, tool="SCREW-1", test="cycle_ok",
           attempt=1, run_id=None):
    return TestResult(result_id=f"TR{i}-{test}-{attempt}", unit_id=f"SN{i}", tool_id=tool,
                      test_name=test, passed=passed, value=value,
                      tested_at=at or T0 + timedelta(seconds=30 * i), attempt=attempt,
                      run_id=run_id)


def fail_share_monitor(store=None, *, center=0.02, window=60, **kw):
    spc = SpcMonitor(store if store is not None else MemoryLog(), clock=lambda: T0)
    spc.set_limits(chart_id="FS", parameter="cycle_ok", center=center, tool_id="SCREW-1",
                   source="test_fail_share", window_minutes=window, change=change("FS"), **kw)
    return spc


def hour(spc, h, units, failing, start=0):
    """Feed one hour of results: ``failing`` of ``units`` fail."""
    out = []
    for k in range(units):
        at = T0 + timedelta(hours=h, seconds=60 * k)
        out += spc.observe_test(result(start + k, passed=k >= failing, at=at))
    return out


def test_fail_share_limit_is_the_exact_binomial_tail():
    n, p = 120, 0.02
    k = fail_share_limit(n, p)

    def tail(f):
        return sum(math.comb(n, j) * p ** j * (1 - p) ** (n - j) for j in range(f, n + 1))

    assert tail(k) < TAIL <= tail(k - 1)
    assert fail_share_limit(1, 0.01) == 2, "one unit cannot be judged at a 1% share"
    assert fail_share_limit(5000, 0.5) > 2500                  # large windows do not underflow
    with pytest.raises(SpcError):
        fail_share_limit(0, 0.1)


def test_a_fail_share_window_is_charted_when_the_next_one_starts():
    spc = fail_share_monitor()
    assert hour(spc, 0, 60, 1) == []
    assert spc.chart_points("FS") == ()                         # still open
    alarms = hour(spc, 1, 60, 9, start=100)
    assert [p.value for p in spc.chart_points("FS")] == pytest.approx([1 / 60])
    assert alarms == []
    alarms = hour(spc, 2, 1, 0, start=200)                      # closes hour 1
    point = spc.chart_points("FS")[-1]
    assert (point.size, point.value, point.beyond) == (60, pytest.approx(9 / 60), True)
    assert point.ucl < 9 / 60 and point.lcl == 0.0
    assert [a.parameter for a in alarms] == ["cycle_ok"]
    a = alarms[0]
    assert a.severity is Severity.CRITICAL and a.tool_id == "SCREW-1"
    assert "9 of 60 units" in a.message and "2.00%" in a.message
    assert a.alarm_id == "SPC-FS-20270301T0900Z-beyond_3s"


def test_one_failing_unit_in_a_small_window_does_not_alarm():
    """The normal approximation would put 1 of 3 at 3.9 sigma at a 2% share."""
    spc = fail_share_monitor()
    hour(spc, 0, 3, 1)
    assert hour(spc, 1, 1, 0, start=50) == []
    assert spc.chart_points("FS")[0].z > 3 and not spc.chart_points("FS")[0].beyond


def test_fewer_failures_never_alarm_on_a_fail_share_chart():
    spc = fail_share_monitor(center=0.3, rules=("beyond_3s", "eight_side", "six_trend"))
    alarms = []
    for h in range(12):
        alarms += hour(spc, h, 100, 0, start=1000 * h)
    alarms += hour(spc, 12, 1, 0, start=99999)
    assert len(spc.chart_points("FS")) == 12 and alarms == []


def test_retests_other_tools_and_values_without_a_chart_are_left_out():
    spc = fail_share_monitor()
    spc.observe_test(result(1, passed=False))
    spc.observe_test(result(1, passed=True, attempt=2))         # retest after rework
    spc.observe_test(result(2, passed=False, tool="SCREW-2"))
    spc.observe_test(result(3, passed=False, test="leak"))
    spc.observe_test(result(1, passed=False))                   # the same result again
    spc.flush(T0 + timedelta(hours=2))
    (point,) = spc.chart_points("FS")
    assert (point.size, point.value) == (1, 1.0)


def test_flush_waits_a_whole_window_and_late_results_are_counted():
    spc = fail_share_monitor()
    hour(spc, 0, 10, 0)
    assert spc.flush(T0 + timedelta(hours=1, minutes=59)) == []
    assert spc.chart_points("FS") == ()
    spc.flush(T0 + timedelta(hours=2))
    assert len(spc.chart_points("FS")) == 1
    spc.observe_test(result(77, passed=False, at=T0 + timedelta(minutes=30)))
    assert spc.late_results("FS") == 1 and len(spc.chart_points("FS")) == 1


def test_windows_are_aligned_to_midnight_utc():
    at = datetime(2027, 3, 1, 13, 47, tzinfo=timezone.utc)
    assert window_start(at, 60) == datetime(2027, 3, 1, 13, tzinfo=timezone.utc)
    assert window_start(at, 480) == datetime(2027, 3, 1, 8, tzinfo=timezone.utc)


def test_a_test_value_chart_follows_first_attempt_values():
    spc = SpcMonitor(MemoryLog(), clock=lambda: T0)
    spc.set_limits(chart_id="TQ", parameter="torque", center=2.0, sigma=0.05,
                   tool_id="SCREW-1", source="test_value", rules=("beyond_3s",),
                   change=change("TQ"))
    run = Run(run_id="R1", lot_id="WO1", tool_id="SCREW-1", recipe_id="SCREW-A",
              recipe_version=1, setpoints_recommended={}, setpoints_used={}, started_at=T0,
              ended_at=T0, unit_ids=("SN1",))
    assert spc.observe_test(result(1, test="torque", value=2.01, run_id="R1"), run) == []
    assert spc.observe_test(result(2, test="torque", value=2.4, attempt=2)) == []
    assert spc.observe_test(result(3, test="torque", passed=False)) == []      # no value
    (alarm,) = spc.observe_test(result(4, test="torque", value=2.2))
    assert alarm.severity is Severity.CRITICAL and "beyond 3 sigma" in alarm.message
    assert spc.points("TQ") == pytest.approx((2.01, 2.2))


def test_measurement_charts_ignore_test_results_and_back():
    spc = fail_share_monitor()
    spc.set_limits(chart_id="M", parameter="cycle_ok", center=0, sigma=1, change=change("M"))
    spc.observe_test(result(1, passed=False))
    assert spc.points("M") == ()


def test_fail_share_limits_rules_and_validation():
    spc = fail_share_monitor()
    lim = spc.charts()[0]
    assert lim.sigma == pytest.approx(math.sqrt(0.02 * 0.98))
    assert lim.rules == ("beyond_3s",) and lim.window_minutes == 60
    assert ControlLimits.from_dict(lim.to_dict()) == lim
    with pytest.raises(SpcError, match="between 0 and 1"):
        fail_share_monitor(center=1.5)
    with pytest.raises(SpcError, match="window_minutes"):
        fail_share_monitor(window=None)
    with pytest.raises(SpcError, match="lsl"):
        fail_share_monitor(lsl=0.01)
    with pytest.raises(SpcError, match="sigma"):
        fail_share_monitor(sigma=0.5)
    with pytest.raises(SpcError, match="sigma is required"):
        SpcMonitor(MemoryLog()).set_limits(chart_id="X", parameter="x", center=1,
                                           change=change("X"))
    with pytest.raises(ContractError, match="only for test_fail_share"):
        ControlLimits(chart_id="X", parameter="x", center=1, sigma=1, window_minutes=5,
                      created_at=T0, change_id="C")
    with pytest.raises(ContractError, match="source"):
        ControlLimits(chart_id="X", parameter="x", center=1, sigma=1, source="defects",
                      created_at=T0, change_id="C")
    stored = {k: v for k, v in lim.to_dict().items() if k not in ("source", "window_minutes")}
    assert ControlLimits.from_dict(stored).source == "measurement",         "limits stored before 0.7.0 still load, as measurement charts"


def test_usl_caps_the_fail_share():
    spc = fail_share_monitor(usl=0.05)
    hour(spc, 0, 40, 3)                                          # 7.5%
    alarms = hour(spc, 1, 1, 0, start=99)
    assert "out_of_spec" in {a.alarm_id.rsplit("-", 1)[1] for a in alarms}


def test_estimate_fail_share():
    assert estimate_fail_share([False] * 5 + [True] * 245) == pytest.approx(0.02)
    with pytest.raises(SpcError, match="at least 5 failing"):
        estimate_fail_share([False] * 4 + [True] * 1000)
    with pytest.raises(SpcError, match="every unit"):
        estimate_fail_share([False] * 6)


def test_a_restarted_monitor_raises_nothing_new(tmp_path):
    path = tmp_path / "spc.jsonl"
    spc = fail_share_monitor(JsonlLog(path))
    first = hour(spc, 0, 60, 9) + hour(spc, 1, 1, 0, start=100)
    assert len(first) == 1
    again = SpcMonitor(JsonlLog(path), clock=lambda: T0)
    assert hour(again, 0, 60, 9) + hour(again, 1, 1, 0, start=100) == []
    assert again.chart_points("FS") == spc.chart_points("FS")
