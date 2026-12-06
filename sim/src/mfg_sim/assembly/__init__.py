"""A simulated consumer-device assembly line.

Boards bought from a supplier are built into phones on four self-running
stations (assembly, screwdriving, functional test, rework). The line speaks
only the shared records, through one equipment adapter per station and a
supplier feed, so every module can be exercised end to end without a real
line. See :mod:`mfg_sim.assembly.line` for how it works.

    setup = build_assembly_line(seed=1, scenario="demo")
    site = Site(folder, setup.tools, equipment=setup.stations)
"""

from __future__ import annotations

import inspect
from dataclasses import dataclass
from datetime import datetime
from typing import Sequence

from mfg_contracts import ToolDef

from .faults import (SCENARIOS, BadComponentLot, CoaBias, FirmwareShift, FixtureWear,
                     TorqueShift)
from .line import (ASSY, FCT, LIMITS, PRODUCT, RECIPES, RWK, SCR, STATIONS, SUPPLIER,
                   SUPPLIER_TEST_TOOL, AssemblyLine, LineTruth, RecipePlan, Shipment,
                   StationView, SupplierFeed, tool_defs)


@dataclass(frozen=True)
class AssemblySetup:
    """A ready-to-use line: master data, one adapter per station, the supplier
    feed, and the recipes each station needs released before it runs."""

    line: AssemblyLine
    tools: tuple[ToolDef, ...]
    stations: tuple[StationView, ...]
    feed: SupplierFeed
    recipes: tuple[RecipePlan, ...]

    def station(self, tool_id: str) -> StationView:
        return next(s for s in self.stations if s.tool_id == tool_id)


#: Options :func:`build_assembly_line` passes on to :class:`AssemblyLine`.
LINE_OPTIONS = frozenset(n for n in inspect.signature(AssemblyLine.__init__).parameters
                         if n not in ("self", "seed", "start", "faults"))


def build_assembly_line(seed: int = 0, *, scenario: str | None = None,
                        faults: Sequence = (), start: datetime | None = None,
                        **options) -> AssemblySetup:
    """Build a reproducible assembly line.

    ``scenario`` names a fault set in :data:`SCENARIOS` ("demo", "quiet");
    ``faults`` adds more. ``start`` fixes when the line starts; without it
    the line starts at its first poll. Other options (``wo_size``,
    ``shipment_size``, ``wear_per_cycle``, ``max_gap_s``...) go to
    :class:`AssemblyLine`.
    """
    unknown = sorted(set(options) - LINE_OPTIONS)
    if unknown:
        raise ValueError(f"unknown assembly line options {unknown}; "
                         f"known: {sorted(LINE_OPTIONS)}")
    if scenario is not None and (not isinstance(scenario, str) or scenario not in SCENARIOS):
        raise ValueError(f"unknown scenario {scenario!r}; known: {sorted(SCENARIOS)}")
    chosen = (*SCENARIOS.get(scenario, ()), *faults)
    line = AssemblyLine(seed=seed, start=start, faults=chosen, **options)
    stations = tuple(StationView(line, t) for t in STATIONS)
    return AssemblySetup(line=line, tools=tuple(line.tools.values()), stations=stations,
                         feed=line.feed, recipes=RECIPES)


__all__ = ["ASSY", "FCT", "LIMITS", "LINE_OPTIONS", "PRODUCT", "RECIPES", "RWK", "SCENARIOS",
           "SCR", "STATIONS", "SUPPLIER", "SUPPLIER_TEST_TOOL", "AssemblyLine",
           "AssemblySetup", "BadComponentLot", "CoaBias", "FirmwareShift", "FixtureWear",
           "LineTruth", "RecipePlan", "Shipment", "StationView", "SupplierFeed",
           "TorqueShift", "build_assembly_line", "tool_defs"]
