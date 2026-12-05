"""Operations records: control limits, holds, maintenance tickets, facility readings."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime
from enum import Enum

from ._base import Record, require, require_id, utc


#: What a control chart can follow; see ``ControlLimits``.
CHART_SOURCES = ("measurement", "test_value", "test_fail_share")


@dataclass(frozen=True, kw_only=True)
class ControlLimits(Record):
    """The approved control chart for one measured parameter in one context.

    ``tool_id`` and ``recipe_id`` narrow the chart; None means "any". ``center``
    and ``sigma`` set the control limits (center ± 3 sigma). ``lsl`` and ``usl``
    are the specification limits, if any. ``rules`` names the run rules in
    force (see the SPC module). Every set of limits names its change request.

    ``source`` says what the chart follows (see ``CHART_SOURCES``):

    - ``measurement``: the mean of each ``Measurement`` of ``parameter``.
    - ``test_value``: the value of each first-attempt ``TestResult`` whose
      ``test_name`` is ``parameter``, one point per unit.
    - ``test_fail_share``: the share of units failing that test in each window
      of ``window_minutes`` (a p-chart). ``center`` is the approved fail share,
      between 0 and 1, and ``sigma`` the spread of one unit,
      sqrt(center * (1 - center)). ``usl`` may cap the share; ``lsl`` is
      meaningless here and refused.
    """

    chart_id: str
    parameter: str
    tool_id: str | None = None
    recipe_id: str | None = None
    center: float
    sigma: float
    lsl: float | None = None
    usl: float | None = None
    rules: tuple[str, ...] = ()
    created_at: datetime
    change_id: str
    source: str = "measurement"
    window_minutes: int | None = None

    def __post_init__(self) -> None:
        for name in ("chart_id", "parameter", "change_id"):
            require_id(getattr(self, name), f"ControlLimits.{name}")
        for name in ("center", "sigma"):
            v = getattr(self, name)
            require(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v),
                    f"ControlLimits.{name} must be a finite number")
            self._set(name, float(v))
        require(self.sigma > 0, "ControlLimits.sigma must be positive")
        if self.lsl is not None and self.usl is not None:
            require(self.lsl < self.usl, "ControlLimits: lsl must be below usl")
        self._set("rules", tuple(self.rules))
        self._set("created_at", utc(self.created_at, "ControlLimits.created_at"))
        require(self.source in CHART_SOURCES,
                f"ControlLimits.source must be one of {list(CHART_SOURCES)}")
        if self.source == "test_fail_share":
            w = self.window_minutes
            require(isinstance(w, int) and not isinstance(w, bool) and w >= 1,
                    "ControlLimits.window_minutes must be a whole number of minutes >= 1 "
                    "for a test_fail_share chart")
            require(0 < self.center < 1,
                    "ControlLimits.center is a fail share and must be between 0 and 1")
            require(math.isclose(self.sigma, math.sqrt(self.center * (1 - self.center)),
                                 rel_tol=1e-6),
                    "ControlLimits.sigma of a test_fail_share chart must be "
                    "sqrt(center * (1 - center))")
            require(self.lsl is None, "a test_fail_share chart takes no lsl")
            require(self.usl is None or 0 < self.usl <= 1,
                    "ControlLimits.usl of a test_fail_share chart must be in (0, 1]")
        else:
            require(self.window_minutes is None,
                    "ControlLimits.window_minutes is only for test_fail_share charts")

    def matches(self, parameter: str, tool_id: str, recipe_id: str) -> bool:
        return (self.parameter == parameter
                and self.tool_id in (None, tool_id) and self.recipe_id in (None, recipe_id))


@dataclass(frozen=True, kw_only=True)
class Hold(Record):
    """A tool stopped from processing until a person releases it.

    A hold is placed by a person or by a module reacting to an alarm. Only a
    person may release it, with a note. Release is a new copy of the record
    with ``released_at`` set.
    """

    hold_id: str
    tool_id: str
    reason: str
    placed_by: str
    placed_at: datetime
    alarm_id: str | None = None
    released_by: str | None = None
    released_at: datetime | None = None
    release_note: str = ""

    def __post_init__(self) -> None:
        for name in ("hold_id", "tool_id", "placed_by"):
            require_id(getattr(self, name), f"Hold.{name}")
        require(isinstance(self.reason, str) and bool(self.reason.strip()),
                "Hold.reason must not be empty")
        self._set("placed_at", utc(self.placed_at, "Hold.placed_at"))
        if self.released_at is not None:
            self._set("released_at", utc(self.released_at, "Hold.released_at"))
            require(self.released_at >= self.placed_at, f"hold {self.hold_id!r} released before placed")
            require(self.released_by is not None and bool(self.release_note.strip()),
                    f"hold {self.hold_id!r}: a release needs released_by and a note")

    @property
    def active(self) -> bool:
        return self.released_at is None


class TicketStatus(str, Enum):
    OPEN = "open"
    IN_PROGRESS = "in_progress"
    DONE = "done"
    CANCELLED = "cancelled"


@dataclass(frozen=True, kw_only=True)
class Ticket(Record):
    """A piece of maintenance or repair work on a tool or facility asset.

    ``priority`` runs from 1 (most urgent) to 4.
    """

    ticket_id: str
    title: str
    asset_id: str
    priority: int
    opened_by: str
    opened_at: datetime
    status: TicketStatus = TicketStatus.OPEN
    source_alarm_id: str | None = None
    assignee: str | None = None
    closed_at: datetime | None = None
    resolution: str = ""

    def __post_init__(self) -> None:
        for name in ("ticket_id", "asset_id", "opened_by"):
            require_id(getattr(self, name), f"Ticket.{name}")
        require(isinstance(self.title, str) and bool(self.title.strip()), "Ticket.title must not be empty")
        require(isinstance(self.priority, int) and not isinstance(self.priority, bool)
                and 1 <= self.priority <= 4, "Ticket.priority must be an integer from 1 to 4")
        self._set("status", TicketStatus(self.status))
        self._set("opened_at", utc(self.opened_at, "Ticket.opened_at"))
        closed = self.status in (TicketStatus.DONE, TicketStatus.CANCELLED)
        if self.closed_at is not None:
            self._set("closed_at", utc(self.closed_at, "Ticket.closed_at"))
        require(closed == (self.closed_at is not None),
                f"ticket {self.ticket_id!r}: closed_at must be set exactly when it is closed")
        if closed:
            require(bool(self.resolution.strip()), f"ticket {self.ticket_id!r}: closing needs a resolution")

    @property
    def is_open(self) -> bool:
        return self.closed_at is None


@dataclass(frozen=True, kw_only=True)
class FacilityReading(Record):
    """One reading from a facility sensor (gas, exhaust, water, power, leak...)."""

    asset_id: str
    sensor: str
    value: float
    measured_at: datetime
    unit: str = ""

    def __post_init__(self) -> None:
        require_id(self.asset_id, "FacilityReading.asset_id")
        require_id(self.sensor, "FacilityReading.sensor")
        require(isinstance(self.value, (int, float)) and not isinstance(self.value, bool)
                and math.isfinite(self.value), "FacilityReading.value must be a finite number")
        self._set("value", float(self.value))
        self._set("measured_at", utc(self.measured_at, "FacilityReading.measured_at"))


@dataclass(frozen=True, kw_only=True)
class ControllerSetting(Record):
    """A controller attached to (or detached from) one tool and recipe.

    ``settings`` is the controller's configuration as a JSON object string,
    so the runtime can re-attach the same controller after a restart. The
    latest copy for a (tool, recipe) wins; ``active=False`` means detached.
    """

    tool_id: str
    recipe_id: str
    settings: str
    attached_by: str
    attached_at: datetime
    active: bool = True

    def __post_init__(self) -> None:
        for name in ("tool_id", "recipe_id", "attached_by"):
            require_id(getattr(self, name), f"ControllerSetting.{name}")
        require(isinstance(self.settings, str) and self.settings.strip().startswith("{"),
                "ControllerSetting.settings must be a JSON object string")
        require(isinstance(self.active, bool), "ControllerSetting.active must be True or False")
        self._set("attached_at", utc(self.attached_at, "ControllerSetting.attached_at"))
