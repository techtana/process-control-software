"""A one-tool simulated line: lots arrive, run, and are measured."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Mapping, Sequence

import numpy as np

from mfg_contracts import (ChangeRequest, ChangeStatus, Lot, Measurement, ParameterDef,
                           ParameterKind, RecipeAdjustment, RecipeStatus, RecipeVersion, Run,
                           ToolDef, TraceRef)

from .metrology import SimulatedMetrology
from .plant import Fault, PlantModel
from .tool import SimulatedTool

#: Fixed start of simulated time, so records are identical from run to run.
EPOCH = datetime(2026, 1, 1, tzinfo=timezone.utc)


@dataclass(frozen=True)
class LineStep:
    """Everything the line reported for one lot.

    All fields except ``true_outputs`` are records a real line would emit.
    """

    lot: Lot
    incoming: tuple[Measurement, ...]
    run: Run
    trace: TraceRef | None
    measurements: tuple[Measurement, ...]
    true_outputs: Mapping[str, float]

    @property
    def records(self) -> tuple:
        """The emitted records in the order they become available."""
        trace = (self.trace,) if self.trace is not None else ()
        return (self.lot, *self.incoming, self.run, *trace, *self.measurements)


class SimulatedLine:
    """Feeds lots through one tool and one measurement station."""

    def __init__(self, tool: SimulatedTool, metrology: SimulatedMetrology,
                 incoming_metrology: SimulatedMetrology, *, seed: int = 0,
                 product_id: str = "PRODUCT-A", start: datetime = EPOCH,
                 interval_s: float = 900.0, incoming_std: float = 1.0) -> None:
        self.tool = tool
        self.metrology = metrology
        self.incoming_metrology = incoming_metrology
        self.product_id = product_id
        self.start = start
        self.interval_s = float(interval_s)
        self.incoming_std = float(incoming_std)
        self._rng = np.random.default_rng([seed, 5])
        self._lots = 0
        self._pending = None

    def arrive(self) -> tuple[Lot, tuple[Measurement, ...]]:
        """The next lot reaches the tool and is inspected, before it is processed.

        Calling it again before :meth:`run_lot` returns the same lot. This is
        when feedforward control can read the lot's incoming measurements.
        """
        if self._pending is None:
            arrives = self.start + timedelta(seconds=self.interval_s * self._lots)
            self._lots += 1
            lot = Lot(lot_id=f"LOT-{self._lots:06d}", product_id=self.product_id,
                      created_at=arrives)
            names = self.tool.plant.incoming
            true_incoming = dict(zip(
                names, (self.incoming_std * self._rng.standard_normal(len(names))).tolist()))
            incoming = self.incoming_metrology.measure_incoming(lot.lot_id, true_incoming,
                                                                arrives)
            self._pending = (lot, incoming, true_incoming)
        return self._pending[0], self._pending[1]

    def run_lot(self, recipe: RecipeVersion, *, adjustment: RecipeAdjustment | None = None,
                override: Mapping[str, float] | None = None) -> LineStep:
        """Process the lot that has arrived (or the next one), and measure it.

        If the tool refuses the recipe, the lot stays waiting for the next call.
        """
        self.arrive()
        lot, incoming, true_incoming = self._pending
        result = self.tool.process(lot.lot_id, recipe, started_at=lot.created_at,
                                   adjustment=adjustment, incoming=true_incoming,
                                   override=override)
        self._pending = None
        measurements = self.metrology.measure_run(result.run, result.true_outputs)
        return LineStep(lot=lot, incoming=incoming, run=result.run, trace=result.trace,
                        measurements=measurements, true_outputs=result.true_outputs)


@dataclass(frozen=True)
class SimulatedSetup:
    """A ready-to-use line with its master data and a released recipe."""

    line: SimulatedLine
    tool: ToolDef
    plant: PlantModel
    recipe: RecipeVersion
    release: ChangeRequest


def build_line(seed: int = 0, *, n_setpoint: int = 3, n_out: int = 2, n_incoming: int = 2,
               n_sensor: int = 4, setpoint_range: float = 5.0, sampling: float = 1.0,
               metrology_delay_s: float = 600.0, faults: Sequence[Fault] = (),
               collect_traces: bool = True, **plant_kwargs) -> SimulatedSetup:
    """Build a reproducible one-tool line.

    The released recipe sits at the plant's baseline, so with no adjustment
    the outputs wander around their nominal values under the disturbance.
    ``setpoint_range`` is how far each setpoint may move from the baseline
    before the tool limits it.
    """
    plant = PlantModel.random(seed, n_setpoint=n_setpoint, n_out=n_out,
                              n_incoming=n_incoming, **plant_kwargs)
    parameters = [
        ParameterDef(name=n, kind=ParameterKind.SETPOINT,
                     lower=float(b - setpoint_range), upper=float(b + setpoint_range))
        for n, b in zip(plant.setpoints, plant.baseline)]
    parameters += [ParameterDef(name=f"s{j}", kind=ParameterKind.SENSOR)
                   for j in range(n_sensor)]
    parameters += [ParameterDef(name=n, kind=ParameterKind.MEASUREMENT)
                   for n in (*plant.outputs, *plant.incoming)]
    tool_def = ToolDef(tool_id="SIM-TOOL-01", tool_type="sim-process", chambers=("A",),
                       parameters=tuple(parameters))

    release = ChangeRequest(
        change_id="CHG-SIM-000001", target_kind="recipe", target_id="SIM-RECIPE@1",
        summary="Release the baseline recipe for the simulated tool.",
        proposed_by="sim-engineer", proposed_at=EPOCH - timedelta(days=2),
        status=ChangeStatus.APPLIED, decided_by="sim-approver",
        decided_at=EPOCH - timedelta(days=1), applied_at=EPOCH - timedelta(days=1))
    recipe = RecipeVersion(
        recipe_id="SIM-RECIPE", version=1, tool_type=tool_def.tool_type,
        setpoints=dict(zip(plant.setpoints, plant.baseline.tolist())),
        context={"load_port": "LP1", "unload_port": "LP2"},
        collection=tool_def.names(ParameterKind.SENSOR) if collect_traces else (),
        status=RecipeStatus.RELEASED, created_at=EPOCH - timedelta(days=2),
        created_by="sim-engineer", change_id=release.change_id)

    tool = SimulatedTool(tool_def, plant, seed=seed, faults=faults)
    metrology = SimulatedMetrology("SIM-METRO-01", seed=seed, sampling=sampling,
                                   delay_s=metrology_delay_s)
    incoming_metrology = SimulatedMetrology("SIM-INCOMING-01", seed=seed + 1, delay_s=0.0)
    line = SimulatedLine(tool, metrology, incoming_metrology, seed=seed)
    return SimulatedSetup(line=line, tool=tool_def, plant=plant, recipe=recipe, release=release)
