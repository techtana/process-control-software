from datetime import datetime, timezone

import pytest

from mfg_access import (BOOTSTRAP, USER_ACCESS_KIND, AccessControl, AccessError, Policy)
from mfg_contracts import ChangeRequest, ChangeStatus, JsonlLog, MemoryLog

T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
_n = iter(range(1, 10_000))


def change(user_id, *, by="admin-1", status=ChangeStatus.APPROVED, kind=USER_ACCESS_KIND):
    extra = {} if status is ChangeStatus.PROPOSED else dict(decided_by=by, decided_at=T0)
    return ChangeRequest(change_id=f"C{next(_n)}", target_kind=kind, target_id=user_id,
                         summary="account", proposed_by="admin-1", proposed_at=T0,
                         status=status, **extra)


@pytest.fixture
def access():
    ac = AccessControl(MemoryLog(), clock=lambda: T0)
    ac.bootstrap({"admin-1": "First Admin", "admin-3": "Third Admin"})
    return ac


def test_bootstrap_only_on_an_empty_site(access):
    assert access.user("admin-1").change_id == BOOTSTRAP
    assert access.user("admin-1").roles == ("admin",)
    with pytest.raises(AccessError, match="already has accounts"):
        access.bootstrap({"admin-8": "A", "admin-9": "B"})
    empty = AccessControl(MemoryLog(), clock=lambda: T0)
    with pytest.raises(AccessError, match="at least two"):
        empty.bootstrap({"admin-1": "Only One"})


def test_permissions_follow_roles_and_refusals_are_recorded(access):
    access.apply_account_change(user_id="eng-1", display_name="Eng", change=change("eng-1"),
                                roles=["process_engineer"])
    assert access.check("eng-1", "propose:recipe").user_id == "eng-1"
    with pytest.raises(AccessError, match="lacks 'approve:recipe'"):
        access.check("eng-1", "approve:recipe", "CHG-7")
    with pytest.raises(AccessError, match="has no account"):
        access.check("nobody", "propose:recipe")
    d = access.denials[0]
    assert (d.actor, d.action, d.target) == ("eng-1", "approve:recipe", "CHG-7")
    assert len(access.denials) == 2


def test_admins_hold_no_process_rights(access):
    assert not access.has("admin-1", "approve:recipe")
    assert access.has("admin-1", "approve:user_access")


def test_account_changes_need_an_approved_unused_change_for_that_user(access):
    for bad, msg in [(change("eng-1", status=ChangeStatus.PROPOSED), "approved"),
                     (change("eng-2"), "not user_access 'eng-1'"),
                     (change("eng-1", kind="recipe"), "not user_access")]:
        with pytest.raises(AccessError, match=msg):
            access.apply_account_change(user_id="eng-1", display_name="E", change=bad)
    c = change("eng-1")
    access.apply_account_change(user_id="eng-1", display_name="E", change=c)
    with pytest.raises(AccessError, match="already been used"):
        access.apply_account_change(user_id="eng-1", roles=["technician"], change=c)
    with pytest.raises(AccessError, match="needs a display name"):
        access.apply_account_change(user_id="eng-9", change=change("eng-9"))
    with pytest.raises(AccessError, match="would not change"):
        access.apply_account_change(user_id="eng-1", display_name="E", change=change("eng-1"))


def test_nobody_approves_a_change_to_their_own_account(access):
    access.apply_account_change(user_id="admin-2", display_name="A2", roles=["admin"],
                                change=change("admin-2"))
    with pytest.raises(AccessError, match="own account"):
        access.apply_account_change(user_id="admin-2", roles=["admin", "change_approver"],
                                    change=change("admin-2", by="admin-2"))
    assert access.user("admin-2").roles == ("admin",)
    assert access.denials[-1].action == "apply:user_access"


def test_deactivated_users_are_refused(access):
    access.apply_account_change(user_id="appr", display_name="Ap", roles=["change_approver"],
                                change=change("appr"))
    assert access.has("appr", "approve:recipe")
    access.apply_account_change(user_id="appr", active=False, change=change("appr"))
    with pytest.raises(AccessError, match="deactivated"):
        access.check("appr", "approve:recipe")
    assert [a.active for a in access.history("appr")] == [True, False]


def test_unknown_roles_and_system_names_are_refused(access):
    with pytest.raises(AccessError, match="unknown roles"):
        access.apply_account_change(user_id="x", display_name="X", roles=["wizard"],
                                    change=change("x"))
    with pytest.raises(AccessError, match="system name"):
        access.apply_account_change(user_id="spc", display_name="S", change=change("spc"))


def test_site_policy_and_restart(tmp_path):
    policy = Policy({"admin": {"propose:user_access", "approve:user_access",
                               "apply:user_access"},
                     "lead": {"release_hold", "approve:recipe"}})
    path = tmp_path / "access.jsonl"
    ac = AccessControl(JsonlLog(path), policy, clock=lambda: T0)
    ac.bootstrap({"admin-1": "Admin", "admin-3": "Admin Three"})
    ac.apply_account_change(user_id="lead-1", display_name="L", roles=["lead"],
                            change=change("lead-1"))
    with pytest.raises(AccessError):
        ac.check("lead-1", "propose:recipe")
    again = AccessControl(JsonlLog(path), policy, clock=lambda: T0)
    assert again.users() == ac.users() and again.denials == ac.denials
    assert again.has("lead-1", "approve:recipe")
