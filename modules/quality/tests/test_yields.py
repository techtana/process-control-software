from datetime import datetime, timedelta, timezone

import pytest

from mfg_contracts import Defect, TestResult
from mfg_quality import (defect_pareto, defects_per_unit, rolled_throughput_yield,
                         station_yields)

T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
_n = iter(range(1, 10_000))


def r(unit, tool, test, passed, attempt=1):
    return TestResult(result_id=f"R{next(_n)}", unit_id=unit, tool_id=tool, test_name=test,
                      passed=passed, attempt=attempt, tested_at=T0)


def d(unit, code, status="open", location=""):
    extra = {} if status == "open" else dict(closed_by="t", closed_at=T0 + timedelta(hours=1))
    return Defect(defect_id=f"D{next(_n)}", unit_id=unit, tool_id="AOI", code=code,
                  location=location, found_at=T0, status=status, **extra)


def test_first_pass_final_and_rolled_throughput_yield():
    results = [
        r("U1", "ICT", "short", True), r("U1", "ICT", "open", True),
        r("U2", "ICT", "short", False), r("U2", "ICT", "short", True, attempt=2),
        r("U2", "ICT", "open", True),
        r("U3", "ICT", "short", True), r("U3", "ICT", "open", False),       # never fixed
        r("U4", "ICT", "short", True), r("U4", "ICT", "open", True),
        r("U1", "FCT", "boot", True), r("U2", "FCT", "boot", True),
        r("U4", "FCT", "boot", False), r("U4", "FCT", "boot", True, attempt=2),
    ]
    y = station_yields(results)
    assert (y["ICT"].units, y["ICT"].first_pass, y["ICT"].final_pass) == (4, 2, 3)
    assert y["ICT"].fpy == 0.5 and y["ICT"].final_yield == 0.75
    assert y["FCT"].fpy == pytest.approx(2 / 3) and y["FCT"].retest_rate == pytest.approx(1 / 3)
    assert rolled_throughput_yield(y.values()) == pytest.approx(0.5 * 2 / 3)
    by_test = station_yields(results, by="test_name")
    assert by_test["short"].fpy == 0.75
    with pytest.raises(ValueError):
        station_yields(results, by="lot")


def test_defects_per_unit_and_pareto():
    defects = [d("U1", "BRIDGE", location="U12"), d("U2", "BRIDGE", location="U12"),
               d("U3", "MISSING", location="C4"), d("U4", "BRIDGE", status="false_call")]
    assert defects_per_unit(defects, 10) == pytest.approx(0.3)
    assert defects_per_unit(defects, 10, count_false_calls=True) == pytest.approx(0.4)
    assert defect_pareto(defects) == [("BRIDGE", 2, pytest.approx(2 / 3)),
                                      ("MISSING", 1, pytest.approx(1.0))]
    assert defect_pareto(defects, by="location")[0][:2] == ("U12", 2)
    with pytest.raises(ValueError):
        defects_per_unit(defects, 0)
