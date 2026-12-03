from datetime import datetime, timedelta, timezone

import pytest

from mfg_contracts import FacilityReading, MemoryLog, ParameterDef, Severity, ToolDef
from mfg_facility import FacilityError, FacilityMonitor

T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
EXHAUST = ToolDef(tool_id="EXH-1", tool_type="facility:exhaust", parameters=(
    ParameterDef(name="pressure", kind="sensor", unit="Pa", lower=-500, upper=-100),
    ParameterDef(name="flow", kind="sensor", lower=0),
))


def r(value, s=0, sensor="pressure"):
    return FacilityReading(asset_id="EXH-1", sensor=sensor, value=value,
                           measured_at=T0 + timedelta(seconds=s), unit="Pa")


def kinds(alarms):
    return [(a.alarm_id.rsplit("-", 2)[1], a.active) for a in alarms]


def test_limits_raise_once_and_clear_with_a_deadband():
    store = MemoryLog()
    mon = FacilityMonitor([EXHAUST], store)
    assert mon.observe(r(-300)) == []
    assert kinds(mon.observe(r(-90, 1))) == [("out_of_range", True)]
    assert mon.observe(r(-95, 2)) == []                       # still out, no repeat
    assert kinds(mon.observe(r(-101, 3))) == [("near_limit", True)]   # inside but within deadband
    assert [a.alarm_id.rsplit("-", 2)[1] for a in mon.active()] == ["out_of_range", "near_limit"]
    cleared = mon.observe(r(-120, 4))
    assert kinds(cleared) == [("out_of_range", False)]
    assert kinds(mon.observe(r(-300, 5))) == [("near_limit", False)]
    assert mon.active() == () and len(store) == 4
    assert mon.alarms[0].severity is Severity.CRITICAL and mon.alarms[0].tool_id == "EXH-1"


def test_rate_of_change_and_one_sided_limits():
    mon = FacilityMonitor([EXHAUST], rate_limits={("EXH-1", "pressure"): 10.0})
    mon.observe(r(-300, 0))
    assert kinds(mon.observe(r(-290, 2))) == []
    assert kinds(mon.observe(r(-250, 3))) == [("rate", True)]
    assert kinds(mon.observe(r(-1.0, 0, sensor="flow"))) == [("out_of_range", True)]
    assert mon.observe(r(1e6, 1, sensor="flow")) != []        # clears; no upper limit
    with pytest.raises(FacilityError, match="unknown sensor"):
        mon.observe(r(1, sensor="temp"))
    with pytest.raises(FacilityError, match="unknown sensors"):
        FacilityMonitor([EXHAUST], rate_limits={("EXH-1", "temp"): 1.0})


def test_silent_sensors_alarm_until_they_report():
    mon = FacilityMonitor([EXHAUST], silent_after_s=60)
    mon.observe(r(-300, 0))
    mon.observe(r(5.0, 0, sensor="flow"))
    assert mon.check_silent(T0 + timedelta(seconds=30)) == []
    silent = mon.check_silent(T0 + timedelta(seconds=90))
    assert len(silent) == 2 and all(a.severity is Severity.CRITICAL for a in silent)
    assert mon.check_silent(T0 + timedelta(seconds=120)) == []      # already active
    assert kinds(mon.observe(r(-300, 121))) == [("silent", False)]
