"""Alarms raised by any detection module."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import Enum

from ._base import Record, require, require_id, utc


class Severity(str, Enum):
    INFO = "info"
    WARNING = "warning"
    CRITICAL = "critical"


@dataclass(frozen=True, kw_only=True)
class Alarm(Record):
    """Something a detection module wants a person or another module to act on.

    These alarms inform and route work. They are not a safety function:
    protection of people stays with dedicated, certified safety systems.
    """

    alarm_id: str
    source: str                 # the module that raised it, e.g. "spc"
    severity: Severity
    message: str
    raised_at: datetime
    tool_id: str | None = None
    run_id: str | None = None
    parameter: str | None = None
    cleared_at: datetime | None = None

    def __post_init__(self) -> None:
        require_id(self.alarm_id, "Alarm.alarm_id")
        require_id(self.source, "Alarm.source")
        require(isinstance(self.message, str) and bool(self.message.strip()),
                "Alarm.message must not be empty")
        self._set("severity", Severity(self.severity))
        self._set("raised_at", utc(self.raised_at, "Alarm.raised_at"))
        if self.cleared_at is not None:
            self._set("cleared_at", utc(self.cleared_at, "Alarm.cleared_at"))
            require(self.cleared_at >= self.raised_at,
                    f"alarm {self.alarm_id!r} is cleared before it is raised")

    @property
    def active(self) -> bool:
        return self.cleared_at is None
