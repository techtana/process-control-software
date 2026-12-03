"""One queue for tool and facility repair work.

The open decision in the scope plan is to integrate with an existing ticketing
system rather than replace it. So this queue does only what the line needs
from tickets: open one per problem (not one per repeated alarm), order the
backlog, show its age, and pass every change to ``sinks`` that forward it to
the site's own ticketing system.
"""

from __future__ import annotations

import dataclasses
from datetime import datetime, timezone
from typing import Callable, Iterable, Protocol

from mfg_contracts import Alarm, Severity, Ticket, TicketStatus


class TicketError(ValueError):
    """A ticket rule was broken."""


class TicketSink(Protocol):
    """Somewhere ticket changes are forwarded to, such as an external system."""

    def send(self, ticket: Ticket) -> None: ...


#: Default priority for a ticket opened from an alarm.
ALARM_PRIORITY = {Severity.CRITICAL: 1, Severity.WARNING: 2, Severity.INFO: 4}


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _title_key(alarm: Alarm) -> str:
    return f"[{alarm.source}:{alarm.parameter or '-'}]"


class TicketQueue:
    def __init__(self, store, *, clock: Callable[[], datetime] = _utc_now,
                 sinks: Iterable[TicketSink] = ()) -> None:
        self._store = store
        self._clock = clock
        self.sinks = list(sinks)
        self._tickets: dict[str, Ticket] = {}
        for record in store:
            if isinstance(record, Ticket):
                self._tickets[record.ticket_id] = record

    def get(self, ticket_id: str) -> Ticket:
        try:
            return self._tickets[ticket_id]
        except KeyError:
            raise TicketError(f"no ticket {ticket_id!r}") from None

    def open_tickets(self, asset_id: str | None = None) -> tuple[Ticket, ...]:
        return tuple(t for t in self._tickets.values()
                     if t.is_open and (asset_id is None or t.asset_id == asset_id))

    def backlog(self) -> tuple[Ticket, ...]:
        """Open tickets, most urgent first, then oldest first."""
        return tuple(sorted(self.open_tickets(), key=lambda t: (t.priority, t.opened_at)))

    def ageing(self, now: datetime | None = None) -> dict[int, dict]:
        """Per priority: how many tickets are open and the oldest one's age in hours."""
        now = now or self._clock()
        out: dict[int, dict] = {}
        for t in self.open_tickets():
            row = out.setdefault(t.priority, {"open": 0, "oldest_hours": 0.0})
            row["open"] += 1
            row["oldest_hours"] = max(row["oldest_hours"],
                                      (now - t.opened_at).total_seconds() / 3600)
        return dict(sorted(out.items()))

    def open(self, *, title: str, asset_id: str, priority: int, opened_by: str,
             source_alarm_id: str | None = None) -> Ticket:
        ticket = Ticket(ticket_id=f"TK-{len(self._tickets) + 1:06d}", title=title,
                        asset_id=asset_id, priority=priority, opened_by=opened_by,
                        opened_at=self._clock(), source_alarm_id=source_alarm_id)
        return self._save(ticket)

    def from_alarm(self, alarm: Alarm, *, asset_id: str | None = None) -> Ticket:
        """Open a ticket for an alarm, unless the same problem already has one.

        "The same problem" is an open ticket on the same asset from the same
        source about the same parameter. A more severe repeat raises that
        ticket's priority instead of opening another.
        """
        asset = asset_id or alarm.tool_id
        if asset is None:
            raise TicketError(f"alarm {alarm.alarm_id!r} names no asset")
        priority = ALARM_PRIORITY[alarm.severity]
        for t in self.open_tickets(asset):
            if t.opened_by == alarm.source and t.title.startswith(_title_key(alarm)):
                if priority < t.priority:
                    return self._save(dataclasses.replace(t, priority=priority))
                return t
        return self.open(title=f"{_title_key(alarm)} {alarm.message}", asset_id=asset,
                         priority=priority, opened_by=alarm.source,
                         source_alarm_id=alarm.alarm_id)

    def start(self, ticket_id: str, *, assignee: str) -> Ticket:
        t = self.get(ticket_id)
        if t.status is not TicketStatus.OPEN:
            raise TicketError(f"ticket {ticket_id!r} is {t.status.value}; only open tickets can start")
        return self._save(dataclasses.replace(t, status=TicketStatus.IN_PROGRESS,
                                              assignee=assignee))

    def close(self, ticket_id: str, *, resolution: str, cancelled: bool = False) -> Ticket:
        t = self.get(ticket_id)
        if not t.is_open:
            raise TicketError(f"ticket {ticket_id!r} is already closed")
        if not resolution.strip():
            raise TicketError("closing a ticket needs a resolution")
        status = TicketStatus.CANCELLED if cancelled else TicketStatus.DONE
        return self._save(dataclasses.replace(t, status=status, closed_at=self._clock(),
                                              resolution=resolution))

    def _save(self, ticket: Ticket) -> Ticket:
        self._store.append(ticket)
        self._tickets[ticket.ticket_id] = ticket
        for sink in self.sinks:
            sink.send(ticket)
        return ticket
