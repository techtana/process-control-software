"""Access records: user accounts and refused actions."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from ._base import Record, require, require_id, utc


@dataclass(frozen=True, kw_only=True)
class UserAccount(Record):
    """One person's account and roles at one point in time.

    A change of roles or status is a new copy, so the log keeps who held which
    rights when. ``change_id`` names the approved change that made this copy;
    the first administrators of a site carry ``"BOOTSTRAP"``. No passwords
    or personal data beyond a display name are kept.
    """

    user_id: str
    display_name: str
    roles: tuple[str, ...] = ()
    active: bool = True
    changed_at: datetime
    change_id: str

    def __post_init__(self) -> None:
        require_id(self.user_id, "UserAccount.user_id")
        require_id(self.change_id, "UserAccount.change_id")
        require(isinstance(self.display_name, str) and bool(self.display_name.strip()),
                "UserAccount.display_name must not be empty")
        self._set("roles", tuple(sorted(set(self.roles))))
        for r in self.roles:
            require_id(r, "UserAccount.roles item")
        require(isinstance(self.active, bool), "UserAccount.active must be True or False")
        self._set("changed_at", utc(self.changed_at, "UserAccount.changed_at"))


@dataclass(frozen=True, kw_only=True)
class AccessDenied(Record):
    """An action refused because the actor lacked the right to take it."""

    actor: str
    action: str
    target: str = ""
    reason: str
    at: datetime

    def __post_init__(self) -> None:
        require(isinstance(self.actor, str), "AccessDenied.actor must be a string")
        require_id(self.action, "AccessDenied.action")
        require(isinstance(self.reason, str) and bool(self.reason.strip()),
                "AccessDenied.reason must not be empty")
        self._set("at", utc(self.at, "AccessDenied.at"))
