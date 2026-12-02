"""The recipe manager: versions, releases, rollbacks and bounded adjustments."""

import itertools
from datetime import datetime, timedelta, timezone

import pytest

from mfg_contracts import (ChangeRequest, ChangeStatus, JsonlLog, MemoryLog, ParameterDef,
                           RecipeAdjustment, RecipeStatus, ToolDef)
from mfg_recipe import ADJUSTMENT_KIND, LIMITS_KIND, RECIPE_KIND, RecipeError, RecipeManager

T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
_ids = itertools.count(1)


def clock():
    return T0


def tool(tool_id="ETCH-01", tool_type="etcher"):
    return ToolDef(tool_id=tool_id, tool_type=tool_type, parameters=(
        ParameterDef(name="power", kind="setpoint", lower=0, upper=500),
        ParameterDef(name="pressure", kind="setpoint", lower=1, upper=50),
        ParameterDef(name="rf_forward", kind="sensor"),
    ))


TOOLS = (tool(), tool("ETCH-02"), tool("DEP-01", "deposition"))


def change(kind, target, status=ChangeStatus.APPROVED):
    """A change request in the given state, as the change log would hand it over."""
    extra = {}
    if status is not ChangeStatus.PROPOSED:
        extra = dict(decided_by="approver-1", decided_at=T0)
    if status in (ChangeStatus.APPLIED, ChangeStatus.ROLLED_BACK):
        extra["applied_at"] = T0
    return ChangeRequest(change_id=f"CHG-{next(_ids):06d}", target_kind=kind, target_id=target,
                         summary="test change", proposed_by="engineer-1",
                         proposed_at=T0 - timedelta(hours=1), status=status, **extra)


def draft(mgr, **over):
    args = dict(recipe_id="ETCH-A", tool_type="etcher",
                setpoints={"power": 300, "pressure": 10}, created_by="engineer-1",
                context={"load_port": "LP1"}, collection=("rf_forward",))
    args.update(over)
    return mgr.create_draft(**args)


def adjustment(adj_id, chg, offsets, tool_id="ETCH-01", version=1):
    return RecipeAdjustment(adjustment_id=adj_id, recipe_id="ETCH-A", recipe_version=version,
                            tool_id=tool_id, offsets=offsets, source="control", created_at=T0,
                            change_id=chg.change_id)


@pytest.fixture
def mgr():
    return RecipeManager(MemoryLog(), TOOLS, clock=clock)


@pytest.fixture
def live(mgr):
    """A manager with ETCH-A v1 released and limits of 20 W, 2 pressure units."""
    draft(mgr)
    mgr.release("ETCH-A", 1, change(RECIPE_KIND, "ETCH-A@1"))
    mgr.set_limits("ETCH-A", {"power": 20, "pressure": 2}, change(LIMITS_KIND, "ETCH-A"))
    return mgr


def test_drafts_are_numbered_and_cannot_be_dispatched(mgr):
    v1 = draft(mgr)
    v2 = draft(mgr, setpoints={"power": 310, "pressure": 10})
    assert (v1.version, v2.version) == (1, 2)
    assert v1.status is RecipeStatus.DRAFT and v1.change_id is None
    assert mgr.versions("ETCH-A") == (v1, v2)
    assert mgr.released("ETCH-A") is None
    with pytest.raises(RecipeError, match="no released version"):
        mgr.dispatch("ETCH-01", "ETCH-A")


@pytest.mark.parametrize("over, message", [
    (dict(setpoints={"power": 300}), "missing \\['pressure'\\]"),
    (dict(setpoints={"power": 300, "pressure": 10, "flow": 1}), "unknown \\['flow'\\]"),
    (dict(setpoints={"power": 501, "pressure": 10}), "outside the range"),
    (dict(collection=("nope",)), "does not have"),
    (dict(tool_type="implanter"), "no tool of type"),
    (dict(setpoints={"power": float("nan"), "pressure": 10}), "finite"),
])
def test_a_draft_that_does_not_fit_the_tool_is_refused(mgr, over, message):
    with pytest.raises(RecipeError, match=message):
        draft(mgr, **over)
    assert mgr.versions("ETCH-A") == ()


def test_a_recipe_keeps_its_tool_type(mgr):
    draft(mgr)
    with pytest.raises(RecipeError, match="is for tool type"):
        draft(mgr, tool_type="deposition")


def test_release_retires_the_previous_version_under_the_same_change(mgr):
    draft(mgr)
    c1 = change(RECIPE_KIND, "ETCH-A@1")
    r1 = mgr.release("ETCH-A", 1, c1)
    assert r1.status is RecipeStatus.RELEASED and r1.change_id == c1.change_id
    assert mgr.dispatch("ETCH-02", "ETCH-A").setpoints == {"power": 300.0, "pressure": 10.0}

    draft(mgr, setpoints={"power": 320, "pressure": 12})
    c2 = change(RECIPE_KIND, "ETCH-A@2")
    mgr.release("ETCH-A", 2, c2)
    old, new = mgr.versions("ETCH-A")
    assert (old.status, old.change_id) == (RecipeStatus.RETIRED, c2.change_id)
    assert (new.status, new.change_id) == (RecipeStatus.RELEASED, c2.change_id)
    assert mgr.released("ETCH-A") == new
    assert [h.status.value for h in mgr.history("ETCH-A", 1)] == [
        "draft", "released", "retired"]
    assert mgr.dispatch("ETCH-01", "ETCH-A").recipe.version == 2


@pytest.mark.parametrize("bad, message", [
    (lambda: change(RECIPE_KIND, "ETCH-A@1", ChangeStatus.PROPOSED), "must be approved"),
    (lambda: change(RECIPE_KIND, "ETCH-A@1", ChangeStatus.REJECTED), "must be approved"),
    (lambda: change(RECIPE_KIND, "ETCH-A@1", ChangeStatus.APPLIED), "must be approved"),
    (lambda: change(RECIPE_KIND, "ETCH-A@2"), "not recipe 'ETCH-A@1'"),
    (lambda: change(RECIPE_KIND, "ETCH-B@1"), "not recipe 'ETCH-A@1'"),
    (lambda: change(ADJUSTMENT_KIND, "ETCH-A@1"), "not recipe 'ETCH-A@1'"),
    (lambda: None, "change request is required"),
])
def test_release_needs_an_approved_change_for_exactly_that_version(mgr, bad, message):
    draft(mgr)
    with pytest.raises(RecipeError, match=message):
        mgr.release("ETCH-A", 1, bad())
    assert mgr.released("ETCH-A") is None
    assert len(mgr.history("ETCH-A", 1)) == 1


def test_a_change_request_can_be_used_once(live):
    c = change(RECIPE_KIND, "ETCH-A@1")
    live.retire("ETCH-A", c)
    with pytest.raises(RecipeError, match="already been used"):
        live.release("ETCH-A", 1, c)
    assert live.released("ETCH-A") is None


def test_rollback_restores_the_previous_release(live):
    draft(live, setpoints={"power": 350, "pressure": 10})
    live.release("ETCH-A", 2, change(RECIPE_KIND, "ETCH-A@2"))
    with pytest.raises(RecipeError, match="not recipe 'ETCH-A@1'"):
        live.rollback("ETCH-A", change(RECIPE_KIND, "ETCH-A@2"))
    back = live.rollback("ETCH-A", change(RECIPE_KIND, "ETCH-A@1"))
    assert back.version == 1 and live.released("ETCH-A") == back
    assert live.get("ETCH-A", 2).status is RecipeStatus.RETIRED
    assert live.dispatch("ETCH-01", "ETCH-A").setpoints["power"] == 300.0
    # rolling back again returns to version 2
    assert live.rollback("ETCH-A", change(RECIPE_KIND, "ETCH-A@2")).version == 2


def test_rollback_and_retire_need_something_to_act_on(mgr, live):
    with pytest.raises(RecipeError, match="no earlier release"):
        live.rollback("ETCH-A", change(RECIPE_KIND, "ETCH-A@1"))
    with pytest.raises(RecipeError, match="already released"):
        live.release("ETCH-A", 1, change(RECIPE_KIND, "ETCH-A@1"))
    live.retire("ETCH-A", change(RECIPE_KIND, "ETCH-A@1"))
    with pytest.raises(RecipeError, match="no released version"):
        live.retire("ETCH-A", change(RECIPE_KIND, "ETCH-A@1"))
    with pytest.raises(RecipeError, match="no recipe"):
        live.get("ETCH-A", 7)


def test_dispatch_checks_the_tool(live):
    with pytest.raises(RecipeError, match="unknown tool"):
        live.dispatch("NOPE", "ETCH-A")
    with pytest.raises(RecipeError, match="is for tool type"):
        live.dispatch("DEP-01", "ETCH-A")


def test_adjustment_is_per_tool_and_replaces_the_previous_one(live):
    c1 = change(ADJUSTMENT_KIND, "ADJ-1")
    d = live.adjust(adjustment("ADJ-1", c1, {"power": -5}), c1)
    assert d.setpoints == {"power": 295.0, "pressure": 10.0}
    assert live.dispatch("ETCH-01", "ETCH-A") == d
    assert live.dispatch("ETCH-02", "ETCH-A").adjustment is None

    c2 = change(ADJUSTMENT_KIND, "ADJ-2")
    live.adjust(adjustment("ADJ-2", c2, {"pressure": 1.5}), c2)
    d = live.dispatch("ETCH-01", "ETCH-A")
    assert d.adjustment.adjustment_id == "ADJ-2"
    assert d.setpoints == {"power": 300.0, "pressure": 11.5}, "offsets do not accumulate"


def refused(live, adj_id, offsets, message, *, chg=None, **kw):
    chg = chg or change(ADJUSTMENT_KIND, adj_id)
    before = live.dispatch("ETCH-01", "ETCH-A")
    with pytest.raises(RecipeError, match=message):
        live.adjust(adjustment(adj_id, chg, offsets, **kw), chg)
    assert live.dispatch("ETCH-01", "ETCH-A") == before, "a refused adjustment changes nothing"


def test_adjustments_outside_the_approved_limits_are_refused(live):
    refused(live, "ADJ-1", {"power": 20.5}, "exceeds the approved limits: power")
    refused(live, "ADJ-2", {"pressure": -2.01}, "exceeds the approved limits")
    c = change(ADJUSTMENT_KIND, "ADJ-3")
    assert live.adjust(adjustment("ADJ-3", c, {"power": 20, "pressure": -2}), c)


def test_adjustments_need_limits_and_only_listed_setpoints_may_move(mgr):
    draft(mgr)
    mgr.release("ETCH-A", 1, change(RECIPE_KIND, "ETCH-A@1"))
    refused(mgr, "ADJ-1", {"power": 1}, "no approved adjustment limits")
    mgr.set_limits("ETCH-A", {"power": 20}, change(LIMITS_KIND, "ETCH-A"))
    refused(mgr, "ADJ-2", {"pressure": 0.1}, "exceeds the approved limits: pressure")
    with pytest.raises(RecipeError, match="does not have"):
        mgr.set_limits("ETCH-A", {"flow": 1}, change(LIMITS_KIND, "ETCH-A"))
    with pytest.raises(RecipeError, match="negative"):
        mgr.set_limits("ETCH-A", {"power": -1}, change(LIMITS_KIND, "ETCH-A"))
    with pytest.raises(RecipeError, match="not adjustment_limits 'ETCH-A'"):
        mgr.set_limits("ETCH-A", {"power": 5}, change(LIMITS_KIND, "ETCH-B"))


def test_adjustments_cannot_leave_the_tool_range(mgr):
    draft(mgr, setpoints={"power": 495, "pressure": 10})
    mgr.release("ETCH-A", 1, change(RECIPE_KIND, "ETCH-A@1"))
    mgr.set_limits("ETCH-A", {"power": 20}, change(LIMITS_KIND, "ETCH-A"))
    refused(mgr, "ADJ-1", {"power": 10}, "outside the range of tool")


def test_adjustment_must_match_its_change_tool_and_released_version(live):
    other = change(ADJUSTMENT_KIND, "ADJ-1")
    with pytest.raises(RecipeError, match="names change"):
        live.adjust(adjustment("ADJ-1", other, {"power": 1}),
                    change(ADJUSTMENT_KIND, "ADJ-1"))
    refused(live, "ADJ-1", {"power": 1}, "not adjustment 'ADJ-1'",
            chg=change(ADJUSTMENT_KIND, "ADJ-9"))
    refused(live, "ADJ-1", {"power": 1}, "must be approved",
            chg=change(ADJUSTMENT_KIND, "ADJ-1", ChangeStatus.PROPOSED))
    refused(live, "ADJ-1", {"power": 1}, "but version 1 is released", version=2)
    refused(live, "ADJ-1", {"power": 1}, "unknown tool", tool_id="NOPE")
    refused(live, "ADJ-1", {"power": 1}, "does not run recipe", tool_id="DEP-01")
    refused(live, "ADJ-1", {"flow": 0.0}, "unknown setpoints")
    c = change(ADJUSTMENT_KIND, "ADJ-1")
    live.adjust(adjustment("ADJ-1", c, {"power": 1}), c)
    refused(live, "ADJ-1", {"power": 2}, "already exists")


def test_a_new_release_drops_adjustments_made_for_the_old_version(live):
    c = change(ADJUSTMENT_KIND, "ADJ-1")
    live.adjust(adjustment("ADJ-1", c, {"power": -5}), c)
    draft(live, setpoints={"power": 320, "pressure": 10})
    live.release("ETCH-A", 2, change(RECIPE_KIND, "ETCH-A@2"))
    d = live.dispatch("ETCH-01", "ETCH-A")
    assert d.adjustment is None and d.setpoints["power"] == 320.0
    # going back to version 1 brings its last adjustment back with it
    live.rollback("ETCH-A", change(RECIPE_KIND, "ETCH-A@1"))
    assert live.dispatch("ETCH-01", "ETCH-A").setpoints["power"] == 295.0


def test_state_is_rebuilt_from_the_file(tmp_path):
    path = tmp_path / "recipes.jsonl"
    mgr = RecipeManager(JsonlLog(path), TOOLS, clock=clock)
    draft(mgr)
    used = change(RECIPE_KIND, "ETCH-A@1")
    mgr.release("ETCH-A", 1, used)
    mgr.set_limits("ETCH-A", {"power": 20}, change(LIMITS_KIND, "ETCH-A"))
    c = change(ADJUSTMENT_KIND, "ADJ-1")
    mgr.adjust(adjustment("ADJ-1", c, {"power": -5}), c)
    draft(mgr, setpoints={"power": 320, "pressure": 10})
    mgr.release("ETCH-A", 2, change(RECIPE_KIND, "ETCH-A@2"))
    mgr.rollback("ETCH-A", change(RECIPE_KIND, "ETCH-A@1"))

    again = RecipeManager(JsonlLog(path), TOOLS, clock=clock)
    assert again.versions("ETCH-A") == mgr.versions("ETCH-A")
    assert again.history("ETCH-A", 1) == mgr.history("ETCH-A", 1)
    assert again.limits("ETCH-A") == mgr.limits("ETCH-A")
    assert again.dispatch("ETCH-01", "ETCH-A") == mgr.dispatch("ETCH-01", "ETCH-A")
    assert again.dispatch("ETCH-01", "ETCH-A").setpoints["power"] == 295.0
    with pytest.raises(RecipeError, match="already been used"):
        again.retire("ETCH-A", used)
    with pytest.raises(RecipeError, match="already exists"):
        again.adjust(adjustment("ADJ-1", c, {"power": 1}), c)
    assert again.rollback("ETCH-A", change(RECIPE_KIND, "ETCH-A@2")).version == 2
