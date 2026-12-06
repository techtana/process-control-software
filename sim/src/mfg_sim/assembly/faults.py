"""Faults that can be switched on in the simulated assembly line.

Each fault is plain data. The line reads them while it runs; nothing a
station reports says which fault caused it, so modules under test have to
find the cause from the records, as on a real line. ``LineTruth`` keeps the
answer for test assertions.

Cycle counts start at 0 and are per station (``SCR-01`` cycles for torque
faults, ``FCT-01`` cycles for the test fixture), counted across restarts.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class TorqueShift:
    """The screwdriver's delivered torque steps by ``shift`` N m (a loose clutch,
    a wrong bit) from cycle ``start_cycle`` until ``end_cycle`` (exclusive)."""

    start_cycle: int
    shift: float
    end_cycle: int | None = None

    def active(self, cycle: int) -> bool:
        return cycle >= self.start_cycle and (self.end_cycle is None or cycle < self.end_cycle)


@dataclass(frozen=True)
class BadComponentLot:
    """One supplier component lot (reel) has a weak part.

    A share of the boards built from reel ``reel`` (1-based) at ``position``
    carry the weakness: the device's RF output is ``rf_shift`` dB lower. With
    the default shift about half of them fail functional test and half pass
    and ship, which is what a field return later traces back.
    """

    position: str = "U7"
    reel: int = 2
    share: float = 0.6
    rf_shift: float = -3.0


@dataclass(frozen=True)
class FixtureWear:
    """The functional tester's contact pins wear from FCT cycle ``start_cycle``:
    a share ``rate`` of units fail ``boot`` although nothing is wrong with them
    (false calls). Maintenance changes the pins the first time the tester is
    put on hold once the wear has started, which clears the fault; a hold
    before ``start_cycle`` changes nothing."""

    start_cycle: int
    rate: float = 0.3


@dataclass(frozen=True)
class FirmwareShift:
    """Devices of work order ``work_order`` (1-based) were flashed with a bad
    image: idle current is ``shift`` mA higher. Rework reflashes them."""

    work_order: int
    shift: float = 30.0


@dataclass(frozen=True)
class CoaBias:
    """The supplier's certificate for board shipment ``shipment`` (1-based, or
    every shipment if None) reports the boards' current draw
    (``board_current_ma``) ``offset`` mA away from what they really draw."""

    offset: float
    shipment: int | None = None

    def applies(self, shipment: int) -> bool:
        return self.shipment is None or self.shipment == shipment


#: Named fault sets, so a configuration file can choose one by name.
SCENARIOS: dict[str, tuple] = {
    "quiet": (),
    "demo": (BadComponentLot(position="U7", reel=2), FixtureWear(start_cycle=200),
             FirmwareShift(work_order=3), CoaBias(offset=6.0, shipment=3)),
}
