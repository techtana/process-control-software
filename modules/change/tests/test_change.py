"""The change log enforces its steps and keeps every state."""

from datetime import datetime, timedelta, timezone

import pytest

from mfg_change import STANDING_KIND, ChangeError, ChangeLog, standing_target
from mfg_contracts import ChangeStatus, JsonlLog, MemoryLog


class Clock:
    """A clock that moves one minute each time it is read."""

    def __init__(self):
        self.now = datetime(2026, 1, 1, tzinfo=timezone.utc)

    def __call__(self):
        self.now += timedelta(minutes=1)
        return self.now


@pytest.fixture
def log():
    return ChangeLog(MemoryLog(), clock=Clock())


def propose(log, **over):
    args = dict(target_kind="recipe", target_id="ETCH-A@1", summary="Release ETCH-A v1",
                proposed_by="engineer-1")
    args.update(over)
    return log.propose(**args)


def test_a_change_moves_through_its_steps_and_every_state_is_kept(log):
    c = propose(log)
    assert c.change_id == "CHG-000001" and c.status is ChangeStatus.PROPOSED
    assert log.pending() == (c,) and not c.permits_write
    approved = log.approve(c.change_id, by="approver-1", note="reviewed data")
    assert approved.permits_write and approved.decided_by == "approver-1"
    assert log.pending() == ()
    applied = log.mark_applied(c.change_id)
    assert applied.applied_at > approved.decided_at > c.proposed_at
    rolled = log.mark_rolled_back(c.change_id, note="yield dropped")
    assert not rolled.permits_write and rolled.decision_note == "yield dropped"
    assert [h.status.value for h in log.history(c.change_id)] == [
        "proposed", "approved", "applied", "rolled_back"]
    assert log.get(c.change_id) == rolled


def test_ids_are_sequential_and_unknown_ids_are_refused(log):
    assert [propose(log).change_id for _ in range(3)] == [
        "CHG-000001", "CHG-000002", "CHG-000003"]
    with pytest.raises(ChangeError, match="no change"):
        log.get("CHG-999999")
    with pytest.raises(ChangeError, match="no change"):
        log.history("nope")


def test_the_proposer_cannot_decide_their_own_change(log):
    c = propose(log)
    for decide in (lambda: log.approve(c.change_id, by="engineer-1"),
                   lambda: log.reject(c.change_id, by="engineer-1", note="no")):
        with pytest.raises(ChangeError, match="someone else"):
            decide()
    assert log.get(c.change_id).status is ChangeStatus.PROPOSED
    relaxed = ChangeLog(MemoryLog(), clock=Clock(), allow_self_approval=True)
    own = propose(relaxed)
    assert relaxed.approve(own.change_id, by="engineer-1").permits_write


def test_steps_cannot_be_skipped_repeated_or_reversed(log):
    c = propose(log)
    with pytest.raises(ChangeError, match="cannot become applied"):
        log.mark_applied(c.change_id)
    with pytest.raises(ChangeError, match="cannot become rolled_back"):
        log.mark_rolled_back(c.change_id, note="x")
    log.approve(c.change_id, by="approver-1")
    for again in (lambda: log.approve(c.change_id, by="approver-2"),
                  lambda: log.reject(c.change_id, by="approver-2", note="late")):
        with pytest.raises(ChangeError, match="cannot become"):
            again()
    log.mark_applied(c.change_id)
    with pytest.raises(ChangeError, match="cannot become applied"):
        log.mark_applied(c.change_id)

    r = propose(log)
    log.reject(r.change_id, by="approver-1", note="not enough data")
    with pytest.raises(ChangeError, match="is rejected"):
        log.approve(r.change_id, by="approver-2")


def test_rejections_and_rollbacks_need_a_reason(log):
    c = propose(log)
    with pytest.raises(ChangeError, match="reason"):
        log.reject(c.change_id, by="approver-1", note="  ")
    log.approve(c.change_id, by="approver-1")
    log.mark_applied(c.change_id)
    with pytest.raises(ChangeError, match="reason"):
        log.mark_rolled_back(c.change_id, note="")


def test_automatic_changes_need_a_standing_approval_in_force(log):
    auto = dict(target_kind="adjustment", target_id="ADJ-1",
                summary="Feedback adjustment", source="control")
    with pytest.raises(ChangeError, match="no standing approval"):
        log.propose_automatic(**auto)

    standing = propose(log, target_kind=STANDING_KIND,
                       target_id=standing_target("adjustment", "control"),
                       summary="Let process control adjust ETCH-A within limits")
    with pytest.raises(ChangeError, match="no standing approval"):
        log.propose_automatic(**auto)          # proposed is not in force
    log.approve(standing.change_id, by="approver-1")
    with pytest.raises(ChangeError, match="no standing approval"):
        log.propose_automatic(**auto)          # approved is not in force either
    log.mark_applied(standing.change_id)

    change = log.propose_automatic(**auto)
    assert change.automatic and change.permits_write
    assert change.proposed_by == "control" and change.decided_by == "approver-1"
    assert standing.change_id in change.decision_note
    assert log.mark_applied(change.change_id).status is ChangeStatus.APPLIED

    # the approval covers one system and one kind of change only
    with pytest.raises(ChangeError, match="no standing approval"):
        log.propose_automatic(**{**auto, "source": "other-system"})
    with pytest.raises(ChangeError, match="no standing approval"):
        log.propose_automatic(**{**auto, "target_kind": "recipe"})

    # rolling the standing approval back stops automatic changes at once
    assert log.propose_automatic(**auto).automatic
    log.mark_rolled_back(standing.change_id, note="controller misbehaving")
    assert log.standing_approval("adjustment", "control") is None
    with pytest.raises(ChangeError, match="no standing approval"):
        log.propose_automatic(**auto)


def test_state_is_rebuilt_from_the_file(tmp_path):
    path = tmp_path / "changes.jsonl"
    log = ChangeLog(JsonlLog(path), clock=Clock())
    a, b = propose(log), propose(log, target_id="ETCH-A@2")
    log.approve(a.change_id, by="approver-1")
    log.mark_applied(a.change_id)

    again = ChangeLog(JsonlLog(path), clock=Clock())
    assert again.all() == log.all()
    assert again.history(a.change_id) == log.history(a.change_id)
    assert again.pending() == (b,)
    assert propose(again).change_id == "CHG-000003"


def test_all_can_filter_by_status(log):
    a, b = propose(log), propose(log)
    log.approve(a.change_id, by="approver-1")
    assert [c.change_id for c in log.all("approved")] == [a.change_id]
    assert [c.change_id for c in log.all(ChangeStatus.PROPOSED)] == [b.change_id]
    assert len(log.all()) == 2
