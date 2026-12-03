"""Tool holds: a tool on hold runs nothing until a person releases it."""

from __future__ import annotations

import dataclasses
from datetime import datetime, timezone
from typing import Callable

from mfg_contracts import Hold

#: Names that belong to systems, not people. A system may place a hold but
#: never release one.
SYSTEM_SOURCES = frozenset({"spc", "fdc", "facility", "control", "runtime"})


class HoldError(ValueError):
    pass


class ToolOnHold(RuntimeError):
    """Raised when asked to process on a tool that is on hold."""


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class HoldBoard:
    def __init__(self, store, *, clock: Callable[[], datetime] = _utc_now) -> None:
        self._store = store
        self._clock = clock
        self._holds: dict[str, Hold] = {}
        for record in store:
            if isinstance(record, Hold):
                self._holds[record.hold_id] = record

    def active(self, tool_id: str | None = None) -> tuple[Hold, ...]:
        return tuple(h for h in self._holds.values()
                     if h.active and (tool_id is None or h.tool_id == tool_id))

    def all(self) -> tuple[Hold, ...]:
        return tuple(self._holds.values())

    def place(self, tool_id: str, *, reason: str, placed_by: str,
              alarm_id: str | None = None) -> Hold:
        hold = Hold(hold_id=f"HOLD-{len(self._holds) + 1:06d}", tool_id=tool_id, reason=reason,
                    placed_by=placed_by, placed_at=self._clock(), alarm_id=alarm_id)
        self._store.append(hold)
        self._holds[hold.hold_id] = hold
        return hold

    def release(self, hold_id: str, *, by: str, note: str) -> Hold:
        hold = self._holds.get(hold_id)
        if hold is None:
            raise HoldError(f"no hold {hold_id!r}")
        if not hold.active:
            raise HoldError(f"hold {hold_id!r} is already released")
        if by in SYSTEM_SOURCES:
            raise HoldError(f"{by!r} is a system; only a person may release a hold")
        if not note.strip():
            raise HoldError("releasing a hold needs a note")
        released = dataclasses.replace(hold, released_by=by, released_at=self._clock(),
                                       release_note=note)
        self._store.append(released)
        self._holds[hold_id] = released
        return released
