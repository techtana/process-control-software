from datetime import date

import pytest

from mfg_resources import Request, allocate, order_dates


def req(i, team, cost, value, **kw):
    return Request(request_id=f"Q{i:02d}", team=team, purpose="p", cost=cost, value=value, **kw)


def test_mandatory_first_then_floor_then_value():
    reqs = [
        req(1, "etch", 50, 100),            # density 2
        req(2, "etch", 30, 90),             # density 3
        req(3, "litho", 20, 10),            # density 0.5, small team's best
        req(4, "facilities", 40, 0, mandatory=True),
        req(5, "etch", 25, 60),             # density 2.4
    ]
    a = allocate(reqs, budget=130, tool_hours={})
    # 40 to the mandatory repair; 90 left. The 10 % floor (9) is too small for
    # any request, so value decides: Q02, Q05, then Q01 does not fit, Q03 does.
    assert [r.request_id for r in a.funded] == ["Q04", "Q02", "Q05", "Q03"]
    assert a.budget_left == pytest.approx(15)
    assert dict((r.request_id, why) for r, why in a.deferred) == {"Q01": "needs 50, 35 left"}


def test_floor_protects_a_small_team():
    reqs = [req(i, "big", 10, 50) for i in range(1, 10)] + [req(20, "small", 10, 5)]
    without = allocate(reqs, budget=90, tool_hours={}, team_floor=0.0)
    assert "Q20" not in [r.request_id for r in without.funded]
    with_floor = allocate(reqs, budget=90, tool_hours={}, team_floor=0.15)
    assert "Q20" in [r.request_id for r in with_floor.funded]
    assert with_floor.by_team() == {"big": 80.0, "small": 10.0}


def test_tool_hours_and_materials_limit_and_reasons_are_given():
    reqs = [req(1, "a", 1, 10, tool_hours={"ETCH-01": 8}),
            req(2, "a", 1, 9, tool_hours={"ETCH-01": 8}),
            req(3, "b", 1, 8, materials={"HF": 30})]
    a = allocate(reqs, budget=100, tool_hours={"ETCH-01": 10}, materials={"HF": 20},
                 team_floor=0.0)
    assert [r.request_id for r in a.funded] == ["Q01"]
    reasons = dict((r.request_id, why) for r, why in a.deferred)
    assert "ETCH-01" in reasons["Q02"] and "of HF" in reasons["Q03"]
    assert a.tool_hours_left == {"ETCH-01": 2.0}


def test_overcommitted_mandatory_work_is_reported_not_dropped():
    a = allocate([req(1, "f", 200, 0, mandatory=True)], budget=100, tool_hours={})
    assert a.funded and a.budget_left == -100 and "overcommitted" in a.warnings[0]


def test_validation():
    with pytest.raises(ValueError, match="negative"):
        req(1, "a", -1, 1)
    with pytest.raises(ValueError, match="unique"):
        allocate([req(1, "a", 1, 1), req(1, "b", 1, 1)], 10, {})


def test_order_dates():
    reqs = [req(1, "a", 1, 1, materials={"HF": 10}, needed_by=date(2027, 3, 1)),
            req(2, "a", 1, 1, materials={"HF": 15}, needed_by=date(2027, 2, 15)),
            req(3, "a", 1, 1, materials={"NH3": 1}, needed_by=date(2027, 2, 1)),
            req(4, "a", 1, 1, materials={"HF": 99})]
    out = order_dates(reqs, {"HF": 30, "NH3": 10}, stock={"HF": 5, "NH3": 2})
    assert out == {"HF": (date(2027, 1, 9), 20.0)}
    with pytest.raises(ValueError, match="no lead time"):
        order_dates(reqs, {"HF": 30})
