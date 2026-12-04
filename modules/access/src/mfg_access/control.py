"""Accounts, roles and permission checks.

Who may do what is decided here; whether they did it is recorded by the
module that carries the action out. This module does not authenticate
anyone: the caller (a service behind the site's single sign-on) passes the ID
of a user it has already signed in. See :class:`Authenticator`.

Permissions are strings:

    propose:<target_kind>   raise a change request of that kind
    approve:<target_kind>   approve or reject one
    apply:<target_kind>     carry an approved one out, or roll it back
    draft_recipe, release_hold, attach_controller,
    open_ticket, work_tickets, feed_facility, feed_line, repair_units,
    receive_material, inspect_material, release_lot, record_complaint

``target_kind`` is the change request's kind: ``recipe``,
``adjustment_limits``, ``control_limits``, ``fdc_model``,
``standing_approval``, ``user_access``, ``procedure``.

Account changes are change requests of kind ``user_access`` targeting the
user ID. Nobody can approve a change to their own account, and an
administrator holds no process rights, so running the line and granting the
right to run it stay with different people.
"""

from __future__ import annotations

import dataclasses
from datetime import datetime, timezone
from typing import Callable, Iterable, Mapping, Protocol

from mfg_contracts import AccessDenied, ChangeRequest, ChangeStatus, ContractError, UserAccount

USER_ACCESS_KIND = "user_access"
BOOTSTRAP = "BOOTSTRAP"

#: Names that belong to systems. No account may use them.
SYSTEM_NAMES = frozenset({"control", "spc", "fdc", "facility", "runtime"})


def _perms(*items: str) -> frozenset[str]:
    return frozenset(items)


#: The default roles, from the roles table in playbooks/README.md.
DEFAULT_ROLES: Mapping[str, frozenset[str]] = {
    "process_engineer": _perms(
        "draft_recipe", "release_hold", "open_ticket",
        "propose:recipe", "apply:recipe",
        "propose:adjustment_limits", "apply:adjustment_limits",
        "propose:control_limits", "apply:control_limits",
        "propose:procedure"),
    "equipment_engineer": _perms(
        "release_hold", "open_ticket", "work_tickets",
        "propose:fdc_model", "apply:fdc_model", "propose:procedure"),
    "technician": _perms("release_hold", "open_ticket", "work_tickets", "repair_units"),
    "process_control_engineer": _perms(
        "attach_controller",
        "propose:standing_approval", "apply:standing_approval",
        "propose:adjustment_limits", "apply:adjustment_limits"),
    "change_approver": _perms(
        "approve:recipe", "approve:adjustment_limits", "approve:control_limits",
        "approve:fdc_model", "approve:standing_approval", "approve:procedure"),
    "facility_engineer": _perms("open_ticket", "work_tickets", "propose:procedure"),
    "quality_engineer": _perms(
        "receive_material", "inspect_material", "release_lot", "record_complaint",
        "open_ticket", "propose:procedure"),
    "operations_lead": _perms("release_hold", "open_ticket", "work_tickets",
                              "approve:procedure", "apply:procedure"),
    "admin": _perms("propose:user_access", "approve:user_access", "apply:user_access"),
    # Accounts for systems that send data (not people).
    "facility_feed": _perms("feed_facility"),
    "line_feed": _perms("feed_line"),     # test stations, line systems: units, tests, defects
}


class AccessError(PermissionError):
    """An action was refused. The refusal has already been recorded."""


class Authenticator(Protocol):
    """What the service in front of the runtime must provide.

    It signs the person in (for example through the site's single sign-on)
    and returns their user ID, which is then passed to every runtime action.
    This library stores no passwords and never sees credentials.
    """

    def current_user(self) -> str: ...


class Policy:
    """Roles and the permissions each grants."""

    def __init__(self, roles: Mapping[str, Iterable[str]] = DEFAULT_ROLES) -> None:
        self.roles = {name: frozenset(perms) for name, perms in roles.items()}

    def permissions(self, roles: Iterable[str]) -> frozenset[str]:
        out: set[str] = set()
        for r in roles:
            out |= self.roles.get(r, frozenset())
        return frozenset(out)

    def unknown(self, roles: Iterable[str]) -> list[str]:
        return sorted(set(roles) - set(self.roles))


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class AccessControl:
    def __init__(self, store, policy: Policy | None = None, *,
                 clock: Callable[[], datetime] = _utc_now) -> None:
        self._store = store
        self.policy = policy or Policy()
        self._clock = clock
        self._accounts: dict[str, UserAccount] = {}
        self._history: dict[str, list[UserAccount]] = {}
        self._used_changes: set[str] = set()
        for record in store.find(UserAccount):
            self._accounts[record.user_id] = record
            self._history.setdefault(record.user_id, []).append(record)
            self._used_changes.add(record.change_id)

    @property
    def denials(self) -> list[AccessDenied]:
        """Every recorded refusal, oldest first (read from the store)."""
        return list(self._store.find(AccessDenied))

    def recent_denials(self, limit: int = 30) -> list[AccessDenied]:
        return list(self._store.find(AccessDenied, newest_first=True, limit=limit))

    # ----- reading -----

    def users(self) -> tuple[UserAccount, ...]:
        return tuple(self._accounts.values())

    def user(self, user_id: str) -> UserAccount | None:
        return self._accounts.get(user_id)

    def history(self, user_id: str) -> tuple[UserAccount, ...]:
        return tuple(self._history.get(user_id, ()))

    def has(self, actor: str, permission: str) -> bool:
        acct = self._accounts.get(actor)
        return (acct is not None and acct.active
                and permission in self.policy.permissions(acct.roles))

    # ----- checking -----

    def check(self, actor: str, permission: str, target: str = "") -> UserAccount:
        """Return the actor's account, or record a refusal and raise ``AccessError``."""
        acct = self._accounts.get(actor)
        if acct is None:
            reason = f"{actor!r} has no account"
        elif not acct.active:
            reason = f"{actor!r} is deactivated"
        elif permission not in self.policy.permissions(acct.roles):
            reason = (f"{actor!r} (roles: {', '.join(acct.roles) or 'none'}) "
                      f"lacks {permission!r}")
        else:
            return acct
        self.deny(actor, permission, target, reason)
        raise AccessError(reason)

    def deny(self, actor: str, action: str, target: str, reason: str) -> AccessDenied:
        """Record a refusal decided elsewhere (for example, approving one's own account)."""
        record = AccessDenied(actor=str(actor), action=action, target=target, reason=reason,
                              at=self._clock())
        self._store.append(record)
        return record

    # ----- accounts -----

    def bootstrap(self, admins: Mapping[str, str]) -> tuple[UserAccount, ...]:
        """Create the first administrators of a new site: ``{user_id: display_name}``.

        Only when there are no accounts. At least two are required, because a
        change is never approved by the person who proposed it: with one
        administrator no account could ever be added.
        """
        if self._accounts:
            raise AccessError("the site already has accounts; bootstrap is only for a new site")
        if len(admins) < 2:
            raise AccessError("bootstrap needs at least two administrators")
        accounts = [self._new(uid, name, ("admin",), True, BOOTSTRAP)
                    for uid, name in admins.items()]
        return tuple(self._save(a) for a in accounts)

    def apply_account_change(self, *, user_id: str, change: ChangeRequest,
                             display_name: str | None = None,
                             roles: Iterable[str] | None = None,
                             active: bool | None = None) -> UserAccount:
        """Create or update an account under an approved ``user_access`` change.

        Unspecified fields keep their current value. The change must target
        this user, be approved and unused, and must not have been approved by
        the user it changes.
        """
        if not isinstance(change, ChangeRequest) or change.status is not ChangeStatus.APPROVED:
            raise AccessError("an approved, not yet applied, change request is required")
        if (change.target_kind, change.target_id) != (USER_ACCESS_KIND, user_id):
            raise AccessError(f"change {change.change_id!r} is for {change.target_kind} "
                              f"{change.target_id!r}, not {USER_ACCESS_KIND} {user_id!r}")
        if change.change_id in self._used_changes:
            raise AccessError(f"change {change.change_id!r} has already been used")
        if change.decided_by == user_id:
            self.deny(user_id, f"apply:{USER_ACCESS_KIND}", user_id,
                      "a change to an account cannot be approved by its own user")
            raise AccessError(f"{user_id!r} approved a change to their own account")
        current = self._accounts.get(user_id)
        if current is None and display_name is None:
            raise AccessError(f"a new account {user_id!r} needs a display name")
        new = self._new(
            user_id,
            display_name if display_name is not None else current.display_name,
            tuple(roles) if roles is not None else (current.roles if current else ()),
            active if active is not None else (current.active if current else True),
            change.change_id)
        if current is not None and (new.display_name, new.roles, new.active) == (
                current.display_name, current.roles, current.active):
            raise AccessError(f"change {change.change_id!r} would not change {user_id!r}")
        return self._save(new)

    def _new(self, user_id, display_name, roles, active, change_id) -> UserAccount:
        if user_id in SYSTEM_NAMES:
            raise AccessError(f"{user_id!r} is a system name and cannot be an account")
        unknown = self.policy.unknown(roles)
        if unknown:
            raise AccessError(f"unknown roles {unknown}")
        try:
            return UserAccount(user_id=user_id, display_name=display_name, roles=tuple(roles),
                               active=active, changed_at=self._clock(), change_id=change_id)
        except ContractError as exc:
            raise AccessError(str(exc)) from exc

    def _save(self, account: UserAccount) -> UserAccount:
        self._store.append(account)
        self._accounts[account.user_id] = account
        self._history.setdefault(account.user_id, []).append(account)
        if account.change_id != BOOTSTRAP:
            self._used_changes.add(account.change_id)
        return account
