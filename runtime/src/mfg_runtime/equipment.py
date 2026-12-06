"""The interface between the site runtime and equipment.

A real site writes one adapter per tool interface (SECS/GEM, OPC UA, a
vendor API). The adapter carries a dispatch to the tool and brings back what
the tool and its metrology report, as shared records. The runtime needs
nothing else from it.

``SimEquipment`` is the adapter for the simulated line. It releases each
record only when it would really be available: a run when it ends, a
measurement when it is measured. The simulated assembly line
(``mfg_sim.assembly``) brings its own adapters, one per station;
:func:`resume_assembly_line` carries it on after a restart.
"""

from __future__ import annotations

import heapq
import itertools
from datetime import datetime, timedelta
from typing import Protocol

import numpy as np

from mfg_contracts import Lot, Measurement, Record, TraceRef
from mfg_recipe import Dispatch


class Equipment(Protocol):
    tool_id: str

    def next_lot(self) -> tuple[Lot, tuple[Measurement, ...]] | None:
        """The lot waiting at the tool and its incoming measurements, or None."""

    def process(self, dispatch: Dispatch) -> None:
        """Run the waiting lot with the dispatched recipe and setpoints."""

    def poll(self, now: datetime) -> list[Record]:
        """Records that have become available by ``now``."""

    def samples(self, ref: TraceRef) -> np.ndarray:
        """Samples behind a trace reference the tool reported."""


class SimEquipment:
    """Adapter for ``mfg_sim.SimulatedLine``."""

    def __init__(self, line) -> None:
        self.line = line
        self.tool_id = line.tool.tool.tool_id
        self._queue: list = []
        self._order = itertools.count()
        self.true_outputs: dict[str, dict] = {}       # for tests only

    def fast_forward(self, runs: int, recipe) -> None:
        """Advance the simulated line past runs already recorded at this site.

        A restarted service creates a fresh simulator, which would start again
        at lot 1 and reuse run IDs the site has already stored. Replaying the
        recorded number of runs (and discarding them) continues the numbering.
        """
        for _ in range(runs):
            self.line.run_lot(recipe)

    def _push(self, at: datetime, record: Record) -> None:
        heapq.heappush(self._queue, (at, next(self._order), record))

    def next_lot(self):
        return self.line.arrive()

    def process(self, dispatch: Dispatch) -> None:
        if dispatch.tool_id != self.tool_id:
            raise ValueError(f"dispatch is for {dispatch.tool_id!r}, not {self.tool_id!r}")
        step = self.line.run_lot(dispatch.recipe, adjustment=dispatch.adjustment)
        self.true_outputs[step.run.run_id] = dict(step.true_outputs)
        self._push(step.run.ended_at, step.run)
        if step.trace is not None:
            self._push(step.run.ended_at, step.trace)
        for m in step.measurements:
            self._push(m.measured_at, m)

    def poll(self, now: datetime) -> list[Record]:
        out = []
        while self._queue and self._queue[0][0] <= now:
            out.append(heapq.heappop(self._queue)[2])
        return out

    def samples(self, ref: TraceRef) -> np.ndarray:
        return self.line.tool.read_trace(ref)


def resume_assembly_line(site, line) -> dict:
    """Carry a simulated assembly line on from what ``site`` has stored.

    A restarted service builds a fresh line, which would start again at
    device 1 and shipment 1 and reuse IDs the site already holds. This reads
    how many runs each station stored and how many board shipments arrived,
    and tells the line to continue after them. Call it once, after opening
    the site and before the first ``tick``. Returns what it found.
    """
    from mfg_collection import CollectionError
    cycles = {tool_id: site.collection.run_count(tool_id=tool_id) for tool_id in line.stations}
    shipments = 0
    while True:
        try:
            site.collection.lot(line.shipment_lot_id(shipments + 1))
        except CollectionError:
            break
        shipments += 1
    ends = [r.ended_at for tool_id in line.stations
            for r in site.collection.runs(tool_id=tool_id, limit=1)]
    at = site.clock()
    if ends and max(ends) + timedelta(seconds=1) > at:
        at = max(ends) + timedelta(seconds=1)
    devices = cycles[next(iter(line.stations))]        # one assembly run per device
    boards = [len(site.collection.units(lot_id=line.shipment_lot_id(k)))
              for k in range(1, shipments + 1)]
    held_at: dict[str, list[int]] = {}
    for hold in site.holds.all():
        if hold.tool_id in line.stations:
            starts = [r.started_at for r in site.collection.runs(tool_id=hold.tool_id)]
            held_at.setdefault(hold.tool_id, []).append(
                sum(1 for s in starts if s < hold.placed_at))
    line.resume(at=at, devices=devices, cycles=cycles, shipments=shipments,
                shipment_boards=boards, held_at=held_at)
    return {"at": at, "devices": devices, "cycles": cycles, "shipments": shipments,
            "shipment_boards": boards, "held_at": held_at}
