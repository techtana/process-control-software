"""Change requests: the record behind every change to the line."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import Enum

from ._base import Record, require, require_id, utc


class ChangeStatus(str, Enum):
    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    APPLIED = "applied"
    ROLLED_BACK = "rolled_back"


_DECIDED = {ChangeStatus.APPROVED, ChangeStatus.REJECTED,
            ChangeStatus.APPLIED, ChangeStatus.ROLLED_BACK}


@dataclass(frozen=True, kw_only=True)
class ChangeRequest(Record):
    """A proposed, reviewed and recorded change.

    ``automatic`` marks changes made by a system inside limits that a person
    approved in advance, such as a feedback adjustment from process control.
    They are still recorded one by one.
    """

    change_id: str
    target_kind: str            # e.g. "recipe", "adjustment", "controller", "limit"
    target_id: str
    summary: str
    proposed_by: str
    proposed_at: datetime
    status: ChangeStatus = ChangeStatus.PROPOSED
    automatic: bool = False
    decided_by: str | None = None
    decided_at: datetime | None = None
    applied_at: datetime | None = None
    decision_note: str = ""     # why it was approved, rejected or rolled back

    def __post_init__(self) -> None:
        for name in ("change_id", "target_kind", "target_id", "proposed_by"):
            require_id(getattr(self, name), f"ChangeRequest.{name}")
        require(isinstance(self.summary, str) and bool(self.summary.strip()),
                "ChangeRequest.summary must not be empty")
        self._set("status", ChangeStatus(self.status))
        self._set("proposed_at", utc(self.proposed_at, "ChangeRequest.proposed_at"))
        if self.decided_at is not None:
            self._set("decided_at", utc(self.decided_at, "ChangeRequest.decided_at"))
            require(self.decided_at >= self.proposed_at,
                    f"change {self.change_id!r} is decided before it is proposed")
        if self.applied_at is not None:
            self._set("applied_at", utc(self.applied_at, "ChangeRequest.applied_at"))
        if self.status in _DECIDED:
            require(self.decided_by is not None and self.decided_at is not None,
                    f"change {self.change_id!r}: status {self.status.value!r} "
                    "needs decided_by and decided_at")
        if self.status in (ChangeStatus.APPLIED, ChangeStatus.ROLLED_BACK):
            require(self.applied_at is not None,
                    f"change {self.change_id!r}: status {self.status.value!r} "
                    "needs applied_at")

    @property
    def permits_write(self) -> bool:
        """True when this change allows its target to be written to a tool."""
        return self.status in (ChangeStatus.APPROVED, ChangeStatus.APPLIED)
