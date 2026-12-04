"""The change log.

A change moves through fixed steps:

    proposed -> approved -> applied -> rolled back
            \\-> rejected

Each step appends a new copy of the change request to the record log. Earlier
copies stay, so the log shows who did what and when.

Two kinds of change exist. A normal change is proposed by one person and
decided by another. An automatic change is made by a system, such as process
control adjusting a recipe after every run. Nobody reviews those one by one,
so a person must first approve a *standing approval* that names the kind of
change and the system allowed to make it. It is in force from the moment it is
marked applied until it is rolled back. Automatic changes are still recorded
individually.
"""

from __future__ import annotations

import dataclasses
from datetime import datetime, timezone
from typing import Callable, Iterable

from mfg_contracts import ChangeRequest, ChangeStatus, ContractError

#: ``target_kind`` of a change that grants a standing approval.
STANDING_KIND = "standing_approval"

_NEXT = {
    ChangeStatus.PROPOSED: {ChangeStatus.APPROVED, ChangeStatus.REJECTED},
    ChangeStatus.APPROVED: {ChangeStatus.APPLIED},
    ChangeStatus.APPLIED: {ChangeStatus.ROLLED_BACK},
    ChangeStatus.REJECTED: set(),
    ChangeStatus.ROLLED_BACK: set(),
}


class ChangeError(ValueError):
    """A change-management rule was broken."""


def standing_target(target_kind: str, source: str) -> str:
    """``target_id`` of the standing approval for ``source`` to change ``target_kind``."""
    return f"{target_kind}:{source}"


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class ChangeLog:
    """Keeps every change request and enforces the steps between them.

    ``store`` is a record log from ``mfg_contracts``; every question is a
    lookup in it, so nothing is loaded on start. ``allow_self_approval`` lets
    the proposer decide their own change; it is off by default.
    """

    def __init__(self, store, *, clock: Callable[[], datetime] = _utc_now,
                 allow_self_approval: bool = False) -> None:
        self._store = store
        self._clock = clock
        self.allow_self_approval = allow_self_approval

    # ----- reading -----

    def get(self, change_id: str) -> ChangeRequest:
        """The current state of a change."""
        change = self._store.latest(ChangeRequest, change_id=change_id)
        if change is None:
            raise ChangeError(f"no change {change_id!r}")
        return change

    def history(self, change_id: str) -> tuple[ChangeRequest, ...]:
        """Every recorded state of a change, oldest first."""
        self.get(change_id)
        return tuple(self._store.find(ChangeRequest, change_id=change_id))

    def all(self, status: ChangeStatus | str | None = None, *, newest_first: bool = False,
            limit: int | None = None, automatic: bool | None = None,
            target_kind: str | None = None) -> tuple[ChangeRequest, ...]:
        """Current state of every change, in the order they were proposed.

        ``newest_first`` and ``limit`` page through long histories;
        ``automatic=False`` leaves out changes made by systems.
        """
        keys = {}
        if status is not None:
            keys["status"] = ChangeStatus(status)
        if target_kind is not None:
            keys["target_kind"] = target_kind
        if automatic is None:
            return tuple(self._store.current(ChangeRequest, newest_first=newest_first,
                                             limit=limit, **keys))
        out = []
        for c in self._store.current(ChangeRequest, newest_first=newest_first, **keys):
            if c.automatic is automatic:
                out.append(c)
                if limit is not None and len(out) >= limit:
                    break
        return tuple(out)

    def count(self) -> int:
        """How many changes have been recorded."""
        return self._store.distinct(ChangeRequest)

    def pending(self) -> tuple[ChangeRequest, ...]:
        """Changes waiting for a decision."""
        return self.all(ChangeStatus.PROPOSED)

    def standing_approval(self, target_kind: str, source: str) -> ChangeRequest | None:
        """The standing approval in force for ``source`` on ``target_kind``, if any."""
        found = self._store.current(ChangeRequest, newest_first=True, limit=1,
                                    target_kind=STANDING_KIND,
                                    target_id=standing_target(target_kind, source),
                                    status=ChangeStatus.APPLIED)
        return found[0] if found else None

    # ----- writing -----

    def propose(self, *, target_kind: str, target_id: str, summary: str,
                proposed_by: str) -> ChangeRequest:
        """Record a new change that waits for a decision."""
        return self._add(ChangeRequest(
            change_id=self._new_id(), target_kind=target_kind, target_id=target_id,
            summary=summary, proposed_by=proposed_by, proposed_at=self._clock()))

    def approve(self, change_id: str, *, by: str, note: str = "") -> ChangeRequest:
        return self._decide(change_id, ChangeStatus.APPROVED, by, note)

    def reject(self, change_id: str, *, by: str, note: str) -> ChangeRequest:
        """Reject a change. A reason is required."""
        if not note.strip():
            raise ChangeError("a rejection needs a reason")
        return self._decide(change_id, ChangeStatus.REJECTED, by, note)

    def mark_applied(self, change_id: str) -> ChangeRequest:
        """Record that an approved change has been carried out."""
        change = self._step(change_id, ChangeStatus.APPLIED)
        return self._add(dataclasses.replace(change, status=ChangeStatus.APPLIED,
                                             applied_at=self._clock()))

    def mark_rolled_back(self, change_id: str, *, note: str) -> ChangeRequest:
        """Record that an applied change has been undone. A reason is required.

        Undoing something on the line is itself a change and needs its own
        approved change request; this only closes the original one.
        """
        if not note.strip():
            raise ChangeError("a rollback needs a reason")
        change = self._step(change_id, ChangeStatus.ROLLED_BACK)
        return self._add(dataclasses.replace(change, status=ChangeStatus.ROLLED_BACK,
                                             decision_note=note))

    def propose_automatic(self, *, target_kind: str, target_id: str, summary: str,
                          source: str) -> ChangeRequest:
        """Record a change made by a system under a standing approval.

        The change is created already approved, and names the standing
        approval that allowed it. Without one in force it is refused.
        """
        standing = self.standing_approval(target_kind, source)
        if standing is None:
            raise ChangeError(
                f"{source!r} has no standing approval for automatic {target_kind!r} changes; "
                f"propose, approve and apply a {STANDING_KIND!r} change for "
                f"{standing_target(target_kind, source)!r} first")
        now = self._clock()
        return self._add(ChangeRequest(
            change_id=self._new_id(), target_kind=target_kind, target_id=target_id,
            summary=summary, proposed_by=source, proposed_at=now,
            status=ChangeStatus.APPROVED, automatic=True, decided_by=standing.decided_by,
            decided_at=now, decision_note=f"under standing approval {standing.change_id}"))

    # ----- internals -----

    def _new_id(self) -> str:
        return f"CHG-{self._store.distinct(ChangeRequest) + 1:06d}"

    def _add(self, change: ChangeRequest) -> ChangeRequest:
        self._store.append(change)
        return change

    def _step(self, change_id: str, to: ChangeStatus) -> ChangeRequest:
        change = self.get(change_id)
        if to not in _NEXT[change.status]:
            raise ChangeError(f"change {change_id!r} is {change.status.value}; "
                              f"it cannot become {to.value}")
        return change

    def _decide(self, change_id: str, to: ChangeStatus, by: str, note: str) -> ChangeRequest:
        change = self._step(change_id, to)
        if by == change.proposed_by and not self.allow_self_approval:
            raise ChangeError(f"change {change_id!r} was proposed by {by!r}; "
                              "someone else must decide it")
        try:
            return self._add(dataclasses.replace(change, status=to, decided_by=by,
                                                 decided_at=self._clock(), decision_note=note))
        except ContractError as exc:
            raise ChangeError(str(exc)) from exc
