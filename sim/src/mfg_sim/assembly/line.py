"""The simulated consumer-device assembly line: the engine.

Phones are built from boards bought from a supplier (an electronics
manufacturing service). Four stations run by themselves, like the OPC UA
cells of a real line:

    supplier boards ─► ASSY-01 ─► SCR-01 ─► FCT-01 ─► shipped
                       assembly   screws    functional test
                                    ▲          │ fail
                                    └─ RWK-01 ◄┘ (repair, retest or scrap)

- The supplier's data for each shipment (board serials, the component lots
  on each board, the supplier's own test results) is released by the
  :class:`SupplierFeed`, for a line-feed account to send to the site.
- ``ASSY-01`` links a board and a battery lot into a new device serial.
- ``SCR-01`` drives the screws; its bit wears, so the delivered torque
  drifts down cycle by cycle unless the torque setpoint is raised. The bit
  is changed every ``bit_life`` cycles, which brings the torque back up at
  once.
- ``FCT-01`` tests boot, idle current and RF power; a failure is reported as
  a defect and the device goes to rework.
- ``RWK-01`` repairs the device and sends it back to the station it failed,
  as a retest (attempt 2 and up), or scraps it. It closes the defect.

Time is the caller's: :meth:`AssemblyLine.advance` runs every event up to
``now`` and each station's records are released only once they exist (at
the end of the cycle that produced them). The line never reads a clock.
Every random draw comes from its own stream, keyed by the seed and by the
item it belongs to (board, device, attempt, cycle), so the same seed gives
the same line whatever the polling pattern, and a restarted line can carry
on where the stored records end (:meth:`AssemblyLine.resume`).

Hidden truth (which fault caused what) is kept in :class:`LineTruth`, for
test assertions only; no record carries it.
"""

from __future__ import annotations

import bisect
import dataclasses
import heapq
import itertools
import math
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Iterable, Mapping, Sequence

import numpy as np

from mfg_contracts import (Assembly, CertificateValue, ChildKind, Defect, DefectStatus, Lot,
                           MaterialLot, MaterialUse, Measurement, ParameterDef, ParameterKind,
                           Record, Run, TestResult, ToolDef, Unit)

from .faults import BadComponentLot, CoaBias, FirmwareShift, FixtureWear, TorqueShift

ASSY, SCR, FCT, RWK = "ASSY-01", "SCR-01", "FCT-01", "RWK-01"
STATIONS = (ASSY, SCR, FCT, RWK)
SUPPLIER = "EMS-1"
SUPPLIER_TEST_TOOL = "EMS-1-ICT"           # the supplier's in-circuit tester (not a site tool)
PRODUCT = "PHONE-A"
BOARD = "BOARD-A"
#: Component positions on the board, with how many boards one reel (lot) covers.
POSITIONS = {"U1": 80, "U2": 120, "U7": None}   # U7's reel size is the line's ``reel_size``
#: Test limits (inclusive), as the stations judge them.
LIMITS = {"torque": (1.8, 2.2), "idle_current_ma": (80.0, 120.0),
          "rf_power_dbm": (18.0, 24.0), "board_current_ma": (80.0, 120.0)}
TORQUE_TARGET = 2.0
CYCLE_S = {ASSY: 50.0, SCR: 30.0, FCT: 45.0, RWK: 240.0}
BATTERY_LOT_SIZE = 200
#: Longest duration option accepted (cycle, transport, gap): 30 days.
MAX_DURATION_S = 30 * 24 * 3600.0


def tool_defs() -> tuple[ToolDef, ...]:
    """Master data for the four stations."""
    sp = ParameterKind.SETPOINT
    return (
        ToolDef(tool_id=ASSY, tool_type="final-assembly", parameters=(
            ParameterDef(name="press_force", kind=sp, unit="N", lower=150.0, upper=350.0),)),
        ToolDef(tool_id=SCR, tool_type="screw-fastening", parameters=(
            ParameterDef(name="torque_set", kind=sp, unit="N m", lower=1.0, upper=4.0),)),
        ToolDef(tool_id=FCT, tool_type="functional-test"),
        ToolDef(tool_id=RWK, tool_type="rework"),
    )


@dataclass(frozen=True)
class RecipePlan:
    """A recipe to draft and release for one station before it runs."""

    recipe_id: str
    tool_id: str
    tool_type: str
    setpoints: Mapping[str, float]


RECIPES = (
    RecipePlan("ASSY-A", ASSY, "final-assembly", {"press_force": 250.0}),
    RecipePlan("SCR-A", SCR, "screw-fastening", {"torque_set": TORQUE_TARGET}),
    RecipePlan("FCT-A", FCT, "functional-test", {}),
    RecipePlan("RWK-A", RWK, "rework", {}),
)


@dataclass(frozen=True)
class Shipment:
    """What quality receives with a board shipment (not collection data).

    ``material_lot`` and ``certificate`` go to ``Site.receive_material``;
    ``sample`` is incoming inspection's measurement of a few boards, for
    ``Site.inspect_material``.
    """

    index: int
    material_lot: MaterialLot
    certificate: tuple[CertificateValue, ...]
    sample: tuple[Measurement, ...]


@dataclass
class LineTruth:
    """What really happened. For test assertions only."""

    torque_bias: dict[int, float] = field(default_factory=dict)   # SCR cycle -> N m
    board_of: dict[str, str] = field(default_factory=dict)        # device -> board
    weak_boards: set[str] = field(default_factory=set)            # carry the bad component
    bad_lot: str | None = None                                    # the bad component lot
    causes: dict[str, str] = field(default_factory=dict)          # defect -> cause
    outcomes: dict[str, str] = field(default_factory=dict)        # defect -> closing status
    shipped: list[str] = field(default_factory=list)              # passed functional test
    escapes: list[str] = field(default_factory=list)              # shipped, still weak
    scrapped: list[str] = field(default_factory=list)
    fixture_cleared_at: datetime | None = None
    coa_bias: dict[str, float] = field(default_factory=dict)      # shipment lot -> mA


@dataclass
class _Device:
    n: int
    serial: str
    wo: str
    board: str
    shipment: str
    battery: str
    weak: bool
    hard: str | None              # "boot" or "rf": a random hard fault, or None
    firmware: bool
    attempts: dict[str, int] = field(default_factory=dict)
    failed_at: str | None = None  # station to return to after rework
    defect: Defect | None = None
    cause: str | None = None
    reworks: int = 0


@dataclass
class _Job:
    device: _Device
    ready_at: datetime


@dataclass
class _Station:
    tool: ToolDef
    cycle_s: float
    dispatch: tuple | None = None          # (setpoints, recipe_id, version, adjustment_id)
    held: bool = False
    # From upstream: bounded by the buffer for SCR and FCT. Rework's queue is
    # bounded loosely: assembly stops while it holds ``rework_buffer`` units.
    queue: deque = field(default_factory=deque)
    returns: deque = field(default_factory=deque)    # back from rework (unbounded)
    reserved: int = 0                                # places promised to upstream cycles
    current: _Job | None = None
    started: datetime | None = None
    ends: datetime | None = None
    cycle: int = 0                                   # cycles started, across restarts
    this_cycle: int = 0
    this_dispatch: tuple | None = None

    @property
    def tool_id(self) -> str:
        return self.tool.tool_id


def _seconds(s: float) -> timedelta:
    return timedelta(seconds=float(s))


def _inside(value: float, limits: tuple[float, float]) -> bool:
    return limits[0] <= value <= limits[1]


def _check_number(name: str, v, *, low: float = 0.0, high: float | None = None,
                  above: bool = False) -> None:
    """Refuse an option that is not a finite number in range."""
    ok = (isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
          and (v > low if above else v >= low) and (high is None or v <= high))
    if not ok:
        rng = f"{'above' if above else 'at least'} {low:g}" + (
            f" and at most {high:g}" if high is not None else "")
        raise ValueError(f"{name} must be a number {rng}, not {v!r}")


class SupplierFeed:
    """The supplier's shipment data, released when each shipment arrives.

    A line-feed account sends it to the site (``Site.ingest_line``). Take what
    is due with :meth:`pending` and, once the site accepted it, :meth:`commit`
    it; until then the same records are offered again.
    """

    def __init__(self, line: AssemblyLine) -> None:
        self._line = line
        self._queue: deque[tuple[datetime, Record]] = deque()
        self.shipments: list[Shipment] = []

    def _push(self, at: datetime, records: Iterable[Record]) -> None:
        self._queue.extend((at, r) for r in records)

    def pending(self, now: datetime) -> list[Record]:
        self._line.advance(now)
        return [r for at, r in itertools.takewhile(lambda item: item[0] <= now, self._queue)]

    def take_shipments(self) -> list[Shipment]:
        """The shipments that arrived since the last call, and forget them."""
        out, self.shipments = self.shipments, []
        return out

    def commit(self, records: Sequence[Record]) -> None:
        for r in records:
            if not self._queue or self._queue[0][1] is not r:
                raise ValueError("commit the records pending() returned, in order")
            self._queue.popleft()


class AssemblyLine:
    """The whole line. Stations see it through :class:`StationView` adapters."""

    def __init__(self, *, seed: int = 0, start: datetime | None = None,
                 faults: Sequence = (), wo_size: int = 50, shipment_size: int = 100,
                 reel_size: int = 60, buffer: int = 5, rework_buffer: int = 50,
                 transport_s: float = 5.0,
                 cycle_s: Mapping[str, float] | None = None, wear_per_cycle: float = 0.001,
                 bit_life: int | None = 1000, torque_noise: float = 0.03,
                 p_hard: float = 0.01, repair_success: float = 0.85, max_attempts: int = 3,
                 max_gap_s: float | None = None) -> None:
        for name, v in (("wo_size", wo_size), ("shipment_size", shipment_size),
                        ("reel_size", reel_size), ("buffer", buffer),
                        ("rework_buffer", rework_buffer),
                        ("max_attempts", max_attempts)):
            if not isinstance(v, int) or isinstance(v, bool) or v < 1:
                raise ValueError(f"{name} must be a whole number of at least 1, not {v!r}")
        if not isinstance(seed, int) or isinstance(seed, bool) or seed < 0:
            raise ValueError(f"seed must be a whole number of at least 0, not {seed!r}")
        if bit_life is not None and (not isinstance(bit_life, int) or isinstance(bit_life, bool)
                                     or bit_life < 1):
            raise ValueError("bit_life must be a whole number of cycles, or None")
        _check_number("transport_s", transport_s, high=MAX_DURATION_S)
        _check_number("wear_per_cycle", wear_per_cycle)
        _check_number("torque_noise", torque_noise)
        _check_number("p_hard", p_hard, high=1.0)
        _check_number("repair_success", repair_success, high=1.0)
        if max_gap_s is not None:
            _check_number("max_gap_s", max_gap_s, above=True, high=MAX_DURATION_S)
        if start is not None and start.tzinfo is None:
            raise ValueError("start must carry a time zone")
        known = (TorqueShift, BadComponentLot, FixtureWear, FirmwareShift, CoaBias)
        bad = [f for f in faults if not isinstance(f, known)]
        if bad:
            raise ValueError(f"unknown faults {bad}")
        if cycle_s is not None and not isinstance(cycle_s, Mapping):
            raise ValueError(f"cycle_s must map stations to seconds, not {cycle_s!r}")
        times = dict(CYCLE_S, **dict(cycle_s or {}))
        unknown = sorted(set(times) - set(STATIONS))
        if unknown:
            raise ValueError(f"cycle_s names unknown stations {unknown}")
        for s, v in times.items():
            _check_number(f"cycle_s[{s!r}]", v, above=True, high=MAX_DURATION_S)
        self.seed = int(seed)
        self.start = start.astimezone(timezone.utc) if start is not None else None
        self.faults = tuple(faults)
        self.wo_size, self.shipment_size, self.reel_size = wo_size, shipment_size, reel_size
        self.buffer, self.transport = buffer, _seconds(transport_s)
        self.rework_buffer = rework_buffer
        self.wear_per_cycle, self.bit_life = float(wear_per_cycle), bit_life
        self.torque_noise = float(torque_noise)
        self.p_hard, self.repair_success = float(p_hard), float(repair_success)
        self.max_attempts = max_attempts
        self.max_gap = None if max_gap_s is None else _seconds(max_gap_s)
        self.tools = {t.tool_id: t for t in tool_defs()}
        self.stations = {s: _Station(self.tools[s], float(times[s])) for s in STATIONS}
        self.feed = SupplierFeed(self)
        self.truth = LineTruth()
        self.t: datetime | None = None          # line time: everything up to here has run
        self.devices = 0                        # device serials issued
        self.boards = 0                         # boards delivered
        self.shipments = 0
        self._out: dict[str, list] = {s: [] for s in STATIONS}
        self._seq = itertools.count()
        self._wo_values: dict[str, list[float]] = {}   # first-attempt idle currents
        self._wo_settled: dict[str, int] = {}          # devices done for the measurement
        self._shipment_starts: list[int] = []          # first board of each shipment ...
        self._shipment_lots: list[str] = []            # ... and its lot
        self._board_data: dict[int, tuple[float, bool, bool]] = {}
        self._fixture_cleared = False
        bad = [f for f in self.faults if isinstance(f, BadComponentLot)]
        if bad:
            self.truth.bad_lot = self.component_lot(bad[0].position, bad[0].reel)

    # ----- names -----

    def component_lot(self, position: str, reel: int) -> str:
        return f"{SUPPLIER}-{position}-L{reel:04d}"

    def shipment_lot_id(self, k: int) -> str:
        return f"SHP-{k:05d}"

    def work_order(self, n: int) -> str:
        return f"WO-{(n - 1) // self.wo_size + 1:05d}"

    def _reel(self, position: str, b: int) -> int:
        size = POSITIONS[position] or self.reel_size
        return (b - 1) // size + 1

    def _rng(self, *key: int) -> np.random.Generator:
        return np.random.default_rng([self.seed, *key])

    # ----- control from the site -----

    def set_dispatch(self, tool_id: str, dispatch) -> None:
        """Take a dispatch (recipe and setpoints) for one station. From the
        line's current time on, new cycles use it; a running cycle finishes."""
        st = self.stations[tool_id]
        setpoints = {k: float(v) for k, v in dict(dispatch.setpoints).items()}
        expected = set(st.tool.names(ParameterKind.SETPOINT))
        if set(setpoints) != expected:
            raise ValueError(f"{tool_id} takes setpoints {sorted(expected)}, "
                             f"not {sorted(setpoints)}")
        adjustment = getattr(dispatch, "adjustment", None)
        st.dispatch = (setpoints, dispatch.recipe.recipe_id, dispatch.recipe.version,
                       adjustment.adjustment_id if adjustment is not None else None)

    def set_hold(self, tool_id: str, held: bool) -> None:
        """Stop (True) or allow (False) new cycles on one station."""
        st = self.stations[tool_id]
        st.held = bool(held)
        if held:
            self._maintain(tool_id, st.cycle, self.t)

    def _maintain(self, tool_id: str, cycle: int, at: datetime | None) -> None:
        """Maintenance while a station stands at ``cycle``: the tester's worn
        pins are changed once the wear has started."""
        fixture = self._fixture()
        if (tool_id == FCT and not self._fixture_cleared and fixture is not None
                and cycle >= fixture.start_cycle):
            self._fixture_cleared = True
            self.truth.fixture_cleared_at = at

    def held(self, tool_id: str) -> bool:
        return self.stations[tool_id].held

    def take(self, tool_id: str, now: datetime) -> list[Record]:
        """A station's records that exist by ``now``, oldest first."""
        out, heap = [], self._out[tool_id]
        while heap and heap[0][0] <= now:
            out.append(heapq.heappop(heap)[2])
        return out

    def status(self) -> dict:
        """Queues and station states, for tests and health pages."""
        return {s: {"held": st.held, "dispatched": st.dispatch is not None,
                    "busy": st.current is not None, "queue": len(st.queue),
                    "returns": len(st.returns), "cycles": st.cycle}
                for s, st in self.stations.items()}

    # ----- restart -----

    def resume(self, *, at: datetime, devices: int, cycles: Mapping[str, int],
               shipments: int, shipment_boards: Sequence[int] | None = None,
               held_at: Mapping[str, Iterable[int]] | None = None) -> None:
        """Carry on after a restart, from what the site has stored.

        ``devices`` is how many devices were built (assembly runs),
        ``cycles`` the runs stored per station, ``shipments`` how many board
        shipments arrived and ``shipment_boards`` how many boards each of
        them held (default: ``shipment_size`` each). ``held_at`` gives, per
        station, its cycle count at each hold placed on it, so maintenance
        done during those holds stays done.

        Units that were between stations when the line stopped are not
        resumed: their records stop where they stopped, and the work order in
        progress gets its release measurement from the devices built after
        the restart. If devices were built from shipments the site never
        stored (the supplier feed failed), those shipments are sent again.
        Call it once, before the line first runs.
        """
        if self.t is not None:
            raise RuntimeError("resume() must be called before the line runs")
        if at.tzinfo is None:
            raise ValueError("at must carry a time zone")
        sizes = ([self.shipment_size] * int(shipments) if shipment_boards is None
                 else [int(n) for n in shipment_boards])
        if len(sizes) != int(shipments):
            raise ValueError("shipment_boards must give one count per shipment")
        self.t = at.astimezone(timezone.utc)
        self.devices = int(devices)
        self.shipments = len(sizes)
        first = 1
        for k, n in enumerate(sizes, start=1):
            self._shipment_starts.append(first)
            self._shipment_lots.append(self.shipment_lot_id(k))
            first += n
        self.boards = first - 1
        for tool_id, n in cycles.items():
            self.stations[tool_id].cycle = int(n)
        for tool_id, held in (held_at or {}).items():
            for cycle in held:
                self._maintain(tool_id, int(cycle), None)
        if self.devices % self.wo_size:
            # The order in progress: devices built before the restart are done
            # for its measurement (their values were not kept).
            self._wo_settled[self.work_order(self.devices + 1)] = self.devices % self.wo_size

    # ----- the event loop -----

    def advance(self, now: datetime) -> None:
        """Run every event up to ``now``. Calling it again for the same time does nothing."""
        now = now.astimezone(timezone.utc)
        if self.t is None:
            self.t = self.start if self.start is not None else now
        if now <= self.t:
            return
        if self.max_gap is not None and now - self.t > self.max_gap:
            # The line stood (the site was not polling): no cycles start in
            # the gap. Cycles already running finish at their own times.
            self.t = now
        while True:
            best = None
            order = (RWK, FCT, SCR, ASSY)            # downstream first, so freed places are used
            for rank, tool_id in enumerate(order):
                st = self.stations[tool_id]
                if st.current is not None:
                    key = (st.ends, 0, rank)
                else:
                    ready = self._ready(st)
                    key = None if ready is None else (ready, 1, rank)
                if key is not None and (best is None or key < best[0]):
                    best = (key, st)
            if best is None or best[0][0] > now:
                break
            (at, kind, _), st = best
            self.t = max(self.t, at)                 # events run in time order
            if kind == 0:
                self._finish(st)
            else:
                self._start(st, at)
        self.t = now

    def _next(self, tool_id: str) -> _Station | None:
        return {ASSY: self.stations[SCR], SCR: self.stations[FCT]}.get(tool_id)

    def _room(self, st: _Station) -> bool:
        nxt = self._next(st.tool_id)
        return nxt is None or len(nxt.queue) + nxt.reserved < self.buffer

    def _pick(self, st: _Station) -> deque | None:
        heads = [q for q in (st.returns, st.queue) if q]
        if not heads:
            return None
        return min(heads, key=lambda q: q[0].ready_at)

    def _ready(self, st: _Station) -> datetime | None:
        """When the idle station could start its next cycle, or None."""
        if st.dispatch is None or st.held:
            return None
        if st.tool_id == ASSY:
            if len(self.stations[RWK].queue) >= self.rework_buffer:
                return None                   # rework is backed up: stop building
            return self.t if self._room(st) else None
        q = self._pick(st)
        if q is None:
            return None
        if not self._room(st):
            return None                       # no place downstream for the unit when done
        return max(self.t, q[0].ready_at)

    def _start(self, st: _Station, at: datetime) -> None:
        if st.tool_id == ASSY:
            device = self._new_device(at)
        else:
            device = self._pick(st).popleft().device
        nxt = self._next(st.tool_id)
        if nxt is not None:
            nxt.reserved += 1
        st.this_cycle, st.cycle = st.cycle, st.cycle + 1
        jitter = self._rng(40, STATIONS.index(st.tool_id), st.this_cycle).uniform(-0.1, 0.1)
        st.current = _Job(device, at)
        st.started, st.ends = at, at + _seconds(st.cycle_s * (1.0 + jitter))
        st.this_dispatch = st.dispatch

    def _finish(self, st: _Station) -> None:
        job, start, end = st.current, st.started, st.ends
        st.current = None
        d = job.device
        handler = {ASSY: self._finish_assy, SCR: self._finish_screw, FCT: self._finish_test,
                   RWK: self._finish_rework}[st.tool_id]
        handler(st, d, start, end)

    def _emit(self, tool_id: str, at: datetime, records: Iterable[Record]) -> None:
        for r in records:
            heapq.heappush(self._out[tool_id], (at, next(self._seq), r))

    def _forward(self, st: _Station, d: _Device, end: datetime) -> None:
        nxt = self._next(st.tool_id)
        nxt.reserved -= 1
        nxt.queue.append(_Job(d, end + self.transport))

    def _to_rework(self, st: _Station, d: _Device, end: datetime) -> None:
        nxt = self._next(st.tool_id)
        if nxt is not None:
            nxt.reserved -= 1                 # the place downstream is not needed after all
        d.failed_at = st.tool_id
        self.stations[RWK].queue.append(_Job(d, end + self.transport))

    def _run(self, st: _Station, d: _Device, run_id: str, start: datetime,
             end: datetime) -> Run:
        setpoints, recipe_id, version, adjustment_id = st.this_dispatch
        used = {k: st.tool.parameter(k).clip(v) for k, v in setpoints.items()}
        return Run(run_id=run_id, lot_id=d.wo, tool_id=st.tool_id, recipe_id=recipe_id,
                   recipe_version=version, adjustment_id=adjustment_id,
                   setpoints_recommended=setpoints, setpoints_used=used, started_at=start,
                   ended_at=end, unit_ids=(d.serial,))

    def _attempt(self, st: _Station, d: _Device) -> int:
        d.attempts[st.tool_id] = d.attempts.get(st.tool_id, 0) + 1
        return d.attempts[st.tool_id]

    def _defect(self, st: _Station, d: _Device, run: Run, code: str, location: str,
                cause: str | None, end: datetime) -> Defect:
        defect = Defect(defect_id=f"{run.run_id}-D1", unit_id=d.serial, tool_id=st.tool_id,
                        code=code, location=location, found_at=end, run_id=run.run_id)
        d.defect, d.cause = defect, cause
        self.truth.causes[defect.defect_id] = cause or "none"
        return defect

    # ----- supplier -----

    def _deliver(self, at: datetime) -> None:
        """Shipment ``k`` of boards arrives at ``at``."""
        self.shipments += 1
        k = self.shipments
        lot_id = self.shipment_lot_id(k)
        built = at - timedelta(days=1)
        records: list[Record] = [Lot(lot_id=lot_id, product_id=BOARD, created_at=at)]
        currents = []
        for i in range(self.shipment_size):
            b = self.boards + i + 1
            current, ict_first_pass, _ = self._board(b)
            currents.append(current)
            board = f"BRD{b:07d}"
            records.append(Unit(unit_id=board, product_id=BOARD, created_at=built,
                                lot_id=lot_id, panel_id=f"{lot_id}-P{i // 4 + 1:03d}"))
            for pos in POSITIONS:
                records.append(Assembly(parent_unit_id=board, child_kind=ChildKind.MATERIAL_LOT,
                                        child_id=self.component_lot(pos, self._reel(pos, b)),
                                        assembled_at=built, position=pos))
            attempts = (True,) if ict_first_pass else (False, True)
            for a, ok in enumerate(attempts, start=1):
                records.append(TestResult(
                    result_id=f"{board}-ICT-A{a}", unit_id=board, tool_id=SUPPLIER_TEST_TOOL,
                    test_name="ict", passed=ok, tested_at=built + timedelta(minutes=a),
                    attempt=a))
            records.append(TestResult(
                result_id=f"{board}-CUR", unit_id=board, tool_id=SUPPLIER_TEST_TOOL,
                test_name="board_current_ma", passed=_inside(current, LIMITS["board_current_ma"]),
                value=current, lsl=LIMITS["board_current_ma"][0],
                usl=LIMITS["board_current_ma"][1], unit="mA", tested_at=built,
                attempt=1))
        self._shipment_starts.append(self.boards + 1)
        self._shipment_lots.append(lot_id)
        self.boards += self.shipment_size
        self.feed._push(at, records)

        rng = self._rng(11, k)
        offset = sum(f.offset for f in self.faults if isinstance(f, CoaBias) and f.applies(k))
        if offset:
            self.truth.coa_bias[lot_id] = offset
        sample = tuple(float(c + rng.normal(0.0, 1.0)) for c in currents[:10])
        self.feed.shipments.append(Shipment(
            index=k,
            material_lot=MaterialLot(material_lot_id=lot_id, material_id=BOARD,
                                     supplier_id=SUPPLIER, received_at=at,
                                     quantity=float(self.shipment_size), unit="pcs"),
            certificate=(CertificateValue(material_lot_id=lot_id, parameter="board_current_ma",
                                          value=float(np.mean(currents)) + offset,
                                          issued_at=built),),
            sample=(Measurement(measurement_id=f"{lot_id}-IQC", lot_id=lot_id,
                                parameter="board_current_ma", values=sample, unit="mA",
                                measured_at=at, source_tool_id="IQC-01"),)))

    def _weak_fault(self) -> BadComponentLot | None:
        return next((f for f in self.faults if isinstance(f, BadComponentLot)), None)

    def _board(self, b: int) -> tuple[float, bool, bool]:
        """Board ``b``'s true current draw, whether the supplier's test passed it
        first time, and whether it carries the weak component. Drawn from the
        board's own random stream, so a restarted line gets the same board."""
        if b not in self._board_data:
            weak_fault = self._weak_fault()
            rng = self._rng(10, b)
            current = float(100.0 + rng.normal(0.0, 4.0))
            ict_first_pass = bool(rng.random() >= 0.03)
            weak = bool(weak_fault is not None
                        and self._reel(weak_fault.position, b) == weak_fault.reel
                        and rng.random() < weak_fault.share)
            self._board_data[b] = (current, ict_first_pass, weak)
            if weak:
                self.truth.weak_boards.add(f"BRD{b:07d}")
        return self._board_data[b]

    # ----- stations -----

    def _new_device(self, at: datetime) -> _Device:
        self.devices += 1
        n = self.devices
        while self.boards < n:
            self._deliver(at)
        _, _, weak = self._board(n)
        rng = self._rng(20, n)
        hard = None
        if rng.random() < self.p_hard:
            hard = "boot" if rng.random() < 0.5 else "rf"
        wo = self.work_order(n)
        wo_index = (n - 1) // self.wo_size + 1
        firmware = any(isinstance(f, FirmwareShift) and f.work_order == wo_index
                       for f in self.faults)
        board = f"BRD{n:07d}"
        shipment = self._shipment_lots[bisect.bisect_right(self._shipment_starts, n) - 1]
        d = _Device(n=n, serial=f"DV{n:07d}", wo=wo, board=board, shipment=shipment,
                    battery=f"BAT-L{(n - 1) // BATTERY_LOT_SIZE + 1:04d}", weak=weak,
                    hard=hard, firmware=firmware)
        self.truth.board_of[d.serial] = board
        return d

    def _finish_assy(self, st: _Station, d: _Device, start: datetime, end: datetime) -> None:
        run = self._run(st, d, f"{ASSY}-{d.serial}", start, end)
        self._emit(ASSY, end, [
            Lot(lot_id=d.wo, product_id=PRODUCT, created_at=end),
            Unit(unit_id=d.serial, product_id=PRODUCT, created_at=end, lot_id=d.wo),
            run,
            Assembly(parent_unit_id=d.serial, child_kind=ChildKind.UNIT, child_id=d.board,
                     assembled_at=end, position="MLB", run_id=run.run_id),
            Assembly(parent_unit_id=d.serial, child_kind=ChildKind.MATERIAL_LOT,
                     child_id=d.battery, assembled_at=end, position="BAT",
                     run_id=run.run_id),
            MaterialUse(run_id=run.run_id, material_lot_id=d.shipment, quantity=1.0),
            MaterialUse(run_id=run.run_id, material_lot_id=d.battery, quantity=1.0)])
        self._forward(st, d, end)

    def _settle(self, d: _Device, at: datetime, value: float | None,
                run_id: str | None) -> Measurement | None:
        """Device ``d`` is done for its work order's release measurement:
        tested at FCT for the first time (``value`` is its idle current, None
        if it did not boot), or scrapped before it got there. Returns the
        order's measurement once every one of its devices is done."""
        if value is not None:
            self._wo_values.setdefault(d.wo, []).append(value)
        done = self._wo_settled[d.wo] = self._wo_settled.get(d.wo, 0) + 1
        if done < self.wo_size:
            return None
        del self._wo_settled[d.wo]
        values = self._wo_values.pop(d.wo, [])
        if not values:
            return None
        return Measurement(measurement_id=f"{d.wo}-FCT-idle_current_ma", lot_id=d.wo,
                           run_id=run_id, parameter="idle_current_ma", values=tuple(values),
                           unit="mA", measured_at=at, source_tool_id=FCT)

    def _torque_bias(self, cycle: int) -> float:
        worn = cycle % self.bit_life if self.bit_life else cycle
        shift = sum(f.shift for f in self.faults
                    if isinstance(f, TorqueShift) and f.active(cycle))
        return -self.wear_per_cycle * worn + shift

    def _finish_screw(self, st: _Station, d: _Device, start: datetime, end: datetime) -> None:
        a = self._attempt(st, d)
        run = self._run(st, d, f"{SCR}-{d.serial}-A{a}", start, end)
        c = st.this_cycle
        bias = self._torque_bias(c)
        self.truth.torque_bias[c] = bias
        value = (run.setpoints_used["torque_set"] + bias
                 + float(self._rng(30, c).normal(0.0, self.torque_noise)))
        lsl, usl = LIMITS["torque"]
        ok = _inside(value, LIMITS["torque"])
        records: list[Record] = [run, TestResult(
            result_id=f"{run.run_id}-torque", unit_id=d.serial, tool_id=SCR, test_name="torque",
            passed=ok, value=value, lsl=lsl, usl=usl, unit="N m", tested_at=end, attempt=a,
            run_id=run.run_id)]
        if ok:
            self._emit(SCR, end, records)
            self._forward(st, d, end)
            return
        records.append(self._defect(st, d, run, "TORQUE_LOW" if value < lsl else "TORQUE_HIGH",
                                    "S1", "torque", end))
        self._emit(SCR, end, records)
        self._to_rework(st, d, end)

    def _fixture(self) -> FixtureWear | None:
        return next((f for f in self.faults if isinstance(f, FixtureWear)), None)

    def _finish_test(self, st: _Station, d: _Device, start: datetime, end: datetime) -> None:
        a = self._attempt(st, d)
        run = self._run(st, d, f"{FCT}-{d.serial}-A{a}", start, end)
        rng = self._rng(21, d.n, a)
        fixture = self._fixture()
        false_call = bool(fixture is not None and not self._fixture_cleared
                          and st.this_cycle >= fixture.start_cycle
                          and rng.random() < fixture.rate)
        rng = self._rng(22, d.n, a)                    # independent of the fixture draw
        board_current, _, _ = self._board(d.n)
        idle = board_current + float(rng.normal(0.0, 2.0))
        if d.firmware:
            idle += next(f.shift for f in self.faults if isinstance(f, FirmwareShift)
                         and f.work_order == (d.n - 1) // self.wo_size + 1)
        rf = 21.0 + float(rng.normal(0.0, 0.5))
        if d.weak:
            rf += self._weak_fault().rf_shift
        if d.hard == "rf":
            rf -= 5.0
        booted = not false_call and d.hard != "boot"

        def result(name, passed, value=None):
            lsl, usl = LIMITS.get(name, (None, None))
            return TestResult(result_id=f"{run.run_id}-{name}", unit_id=d.serial, tool_id=FCT,
                              test_name=name, passed=passed, value=value,
                              lsl=lsl if value is not None else None,
                              usl=usl if value is not None else None,
                              unit={"idle_current_ma": "mA", "rf_power_dbm": "dBm"}.get(name, ""),
                              tested_at=end, attempt=a, run_id=run.run_id)

        records: list[Record] = [run, result("boot", booted)]
        failure = None
        idle_first = None
        if not booted:
            failure = ("NO_BOOT", "U1", "false_call" if false_call else "hard")
        else:
            idle_ok = _inside(idle, LIMITS["idle_current_ma"])
            rf_ok = _inside(rf, LIMITS["rf_power_dbm"])
            records += [result("idle_current_ma", idle_ok, idle),
                        result("rf_power_dbm", rf_ok, rf)]
            idle_first = idle if a == 1 else None
            if not rf_ok:
                cause = "bad_lot" if d.weak else ("hard" if d.hard == "rf" else None)
                failure = ("RF_LOW" if rf < LIMITS["rf_power_dbm"][0] else "RF_HIGH", "U7",
                           cause)
            elif not idle_ok:
                failure = ("IDLE_HIGH" if idle > LIMITS["idle_current_ma"][1] else "IDLE_LOW",
                           "U2", "firmware" if d.firmware else None)
        if a == 1:
            # Once every device of the order has had its first test (or was
            # scrapped before it), their first idle currents become the
            # order's final measurement, for lot release.
            measurement = self._settle(d, end, idle_first, run.run_id)
            if measurement is not None:
                records.append(measurement)
        if failure is None:
            self._emit(FCT, end, records)
            self.truth.shipped.append(d.serial)
            if d.weak:
                self.truth.escapes.append(d.serial)
            return
        code, location, cause = failure
        records.append(self._defect(st, d, run, code, location, cause, end))
        self._emit(FCT, end, records)
        self._to_rework(st, d, end)

    def _finish_rework(self, st: _Station, d: _Device, start: datetime, end: datetime) -> None:
        d.reworks += 1
        run = self._run(st, d, f"{RWK}-{d.serial}-R{d.reworks}", start, end)
        rng = self._rng(23, d.n, d.reworks)
        cause, back = d.cause, d.failed_at
        if d.attempts.get(back, 0) >= self.max_attempts:
            status, note = DefectStatus.SCRAPPED, "failed too often; scrapped"
        elif cause in (None, "false_call"):
            status, note = DefectStatus.FALSE_CALL, "no fault found"
        elif cause == "torque":
            status, note = DefectStatus.REPAIRED, "screws removed and driven again"
        elif cause == "firmware":
            status, note = DefectStatus.REPAIRED, "reflashed"
            d.firmware = False
        elif rng.random() < self.repair_success:
            part = "U7" if cause == "bad_lot" or d.hard == "rf" else "U1"
            status, note = DefectStatus.REPAIRED, f"replaced {part}"
            if cause == "bad_lot":
                d.weak = False
            d.hard = None
        else:
            status, note = DefectStatus.SCRAPPED, "board damaged in rework; scrapped"
        closed = dataclasses.replace(d.defect, status=status, closed_by=RWK, closed_at=end,
                                     note=note)
        self.truth.outcomes[closed.defect_id] = status.value
        self._emit(RWK, end, [run])
        # The closing copy keeps the finding station's tool, and goes out with
        # that station's records, after the open defect it closes.
        self._emit(d.defect.tool_id, end, [closed])
        d.defect, d.cause = None, None
        if status is DefectStatus.SCRAPPED:
            self.truth.scrapped.append(d.serial)
            if FCT not in d.attempts:            # never tested: done for its order
                measurement = self._settle(d, end, None, None)
                if measurement is not None:
                    self._emit(FCT, end, [measurement])
            return
        self.stations[back].returns.append(_Job(d, end + self.transport))


class StationView:
    """One station of the line, as the site runtime's equipment interface sees it.

    Like an OPC UA cell, it runs by itself (``autonomous``): the runtime
    pushes the released recipe and any adjustment with :meth:`process`, may
    stop it with :meth:`set_hold`, and collects what it reported with
    :meth:`poll`. It reports no sensor traces.
    """

    autonomous = True

    def __init__(self, line: AssemblyLine, tool_id: str) -> None:
        if tool_id not in line.stations:
            raise ValueError(f"no station {tool_id!r} on this line")
        self.line = line
        self.tool_id = tool_id
        self.feed = line.feed

    def next_lot(self):
        return None

    def process(self, dispatch) -> None:
        if dispatch.tool_id != self.tool_id:
            raise ValueError(f"dispatch is for {dispatch.tool_id!r}, not {self.tool_id!r}")
        self.line.set_dispatch(self.tool_id, dispatch)

    def set_hold(self, held: bool) -> None:
        self.line.set_hold(self.tool_id, held)

    def poll(self, now: datetime) -> list[Record]:
        self.line.advance(now)
        return self.line.take(self.tool_id, now)

    def samples(self, ref):
        raise LookupError(f"{self.tool_id} reports no sensor traces")
