from datetime import datetime, timedelta, timezone

import pytest

from mfg_contracts import Alarm, JsonlLog, MemoryLog, Severity, TicketStatus
from mfg_maintenance import TicketError, TicketQueue

T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)


class Clock:
    def __init__(self):
        self.now = T0

    def __call__(self):
        return self.now


def alarm(i, severity=Severity.WARNING, tool="T1", parameter="s1.mean", source="fdc"):
    return Alarm(alarm_id=f"A{i}", source=source, severity=severity, message=f"m{i}",
                 raised_at=T0, tool_id=tool, parameter=parameter)


def test_one_ticket_per_problem_and_escalation():
    sent = []

    class Sink:
        def send(self, t):
            sent.append(t)

    q = TicketQueue(MemoryLog(), clock=Clock(), sinks=[Sink()])
    t1 = q.from_alarm(alarm(1))
    assert q.from_alarm(alarm(2)) == t1                    # same problem, same ticket
    t2 = q.from_alarm(alarm(3, severity=Severity.CRITICAL))
    assert t2.ticket_id == t1.ticket_id and t2.priority == 1
    other = q.from_alarm(alarm(4, parameter="s2.mean"))
    assert other.ticket_id != t1.ticket_id
    assert q.from_alarm(alarm(5, tool="T2")).asset_id == "T2"
    assert len(q.open_tickets()) == 3 and len(sent) == 4
    with pytest.raises(TicketError, match="names no asset"):
        q.from_alarm(alarm(6, tool=None))


def test_lifecycle_backlog_and_ageing(tmp_path):
    clock = Clock()
    q = TicketQueue(JsonlLog(tmp_path / "t.jsonl"), clock=clock)
    low = q.open(title="Paint", asset_id="EXH-1", priority=4, opened_by="tech")
    clock.now += timedelta(hours=5)
    urgent = q.open(title="Leak", asset_id="GAS-1", priority=1, opened_by="tech")
    assert [t.ticket_id for t in q.backlog()] == [urgent.ticket_id, low.ticket_id]
    clock.now += timedelta(hours=1)
    assert q.ageing() == {1: {"open": 1, "oldest_hours": 1.0},
                          4: {"open": 1, "oldest_hours": 6.0}}
    q.start(urgent.ticket_id, assignee="tech-2")
    with pytest.raises(TicketError, match="only open"):
        q.start(urgent.ticket_id, assignee="tech-3")
    with pytest.raises(TicketError, match="resolution"):
        q.close(urgent.ticket_id, resolution=" ")
    done = q.close(urgent.ticket_id, resolution="fitting replaced")
    assert done.status is TicketStatus.DONE and not done.is_open
    with pytest.raises(TicketError, match="already closed"):
        q.close(urgent.ticket_id, resolution="again")
    again = TicketQueue(JsonlLog(tmp_path / "t.jsonl"), clock=clock)
    assert again.backlog() == (low,)
    assert again.open(title="x", asset_id="A", priority=3, opened_by="t").ticket_id == "TK-000003"
