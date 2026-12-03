"""A simulated process tool that accepts recipes and emits run records."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Mapping, Sequence

import numpy as np

from mfg_contracts import (ParameterKind, RecipeAdjustment, RecipeStatus, RecipeVersion,
                           Run, ToolDef, TraceRef)

from .plant import Fault, PlantModel, PlantState


@dataclass(frozen=True)
class ProcessResult:
    """What one run produced.

    ``run`` and ``trace`` are what a real tool would report. ``true_outputs``
    is the hidden truth for the metrology station and for tests; a module
    under test must never read it.
    """

    run: Run
    trace: TraceRef | None
    true_outputs: Mapping[str, float]
    incoming: Mapping[str, float]


class SimulatedTool:
    """Stands in for a tool and the computer attached to it.

    It refuses what a real line must refuse: a recipe for another tool type, a
    recipe that is not released, and setpoints it does not have. Setpoints
    outside a parameter's range are limited, and the run records both the
    requested and the applied value.
    """

    def __init__(self, tool: ToolDef, plant: PlantModel, *, seed: int = 0,
                 run_duration_s: float = 300.0, n_samples: int = 60,
                 faults: Sequence[Fault] = ()) -> None:
        self.tool = tool
        self.plant = plant
        self.run_duration_s = float(run_duration_s)
        self.n_samples = int(n_samples)
        self.faults = tuple(faults)
        self.sensors = tool.names(ParameterKind.SENSOR)
        if set(tool.names(ParameterKind.SETPOINT)) != set(plant.setpoints):
            raise ValueError("the tool's setpoint parameters must match the plant's setpoints")
        for f in self.faults:
            if f.sensor is not None and f.sensor not in self.sensors:
                raise ValueError(f"fault names unknown sensor {f.sensor!r}")
            unknown = sorted(set(f.output_shift) - set(plant.outputs))
            if unknown:
                raise ValueError(f"fault shifts unknown outputs {unknown}")
        self._state = PlantState(plant, np.random.default_rng([seed, 1]))
        self._trace_rng = np.random.default_rng([seed, 2])
        setup = np.random.default_rng([seed, 3])
        n_sensor = len(self.sensors)
        self._sensor_level = 1.0 + 9.0 * setup.random(n_sensor)
        self._sensor_coupling = setup.normal(0.0, 0.05, size=(n_sensor, len(plant.setpoints)))
        self._traces: dict[str, np.ndarray] = {}

    @property
    def runs_processed(self) -> int:
        return self._state.run_index

    def process(self, lot_id: str, recipe: RecipeVersion, *, started_at: datetime,
                adjustment: RecipeAdjustment | None = None,
                incoming: Mapping[str, float] | None = None,
                override: Mapping[str, float] | None = None,
                chamber: str | None = None) -> ProcessResult:
        """Process one lot.

        ``incoming`` holds the true incoming-material properties that disturb
        this run. ``override`` replaces setpoints at the tool, the way an
        operator would.
        """
        tool, plant = self.tool, self.plant
        if recipe.tool_type != tool.tool_type:
            raise ValueError(f"recipe {recipe.recipe_id!r} is for tool type "
                             f"{recipe.tool_type!r}, not {tool.tool_type!r}")
        if recipe.status is not RecipeStatus.RELEASED:
            raise ValueError(f"recipe {recipe.recipe_id!r} v{recipe.version} is "
                             f"{recipe.status.value}; only released recipes may run")
        if set(recipe.setpoints) != set(plant.setpoints):
            raise ValueError(f"recipe {recipe.recipe_id!r} setpoints do not match the tool: "
                             f"expected {sorted(plant.setpoints)}, got {sorted(recipe.setpoints)}")
        unknown = sorted(set(recipe.collection) - set(self.sensors))
        if unknown:
            raise ValueError(f"recipe {recipe.recipe_id!r} asks for unknown sensors {unknown}")
        if chamber is not None and chamber not in tool.chambers:
            raise ValueError(f"tool {tool.tool_id!r} has no chamber {chamber!r}")
        if adjustment is not None and adjustment.tool_id != tool.tool_id:
            raise ValueError(f"adjustment {adjustment.adjustment_id!r} is for tool "
                             f"{adjustment.tool_id!r}, not {tool.tool_id!r}")

        recommended = adjustment.apply(recipe) if adjustment is not None else dict(recipe.setpoints)
        requested = dict(recommended)
        if override:
            unknown = sorted(set(override) - set(requested))
            if unknown:
                raise ValueError(f"override names unknown setpoints {unknown}")
            requested.update({k: float(v) for k, v in override.items()})
        used = {k: tool.parameter(k).clip(v) for k, v in requested.items()}

        incoming = dict(incoming or {})
        unknown = sorted(set(incoming) - set(plant.incoming))
        if unknown:
            raise ValueError(f"unknown incoming properties {unknown}")
        x = np.array([incoming.get(n, 0.0) for n in plant.incoming])
        u = np.array([used[n] for n in plant.setpoints])

        run_index = self._state.run_index
        active = [f for f in self.faults if f.active(run_index)]
        shift = np.zeros(len(plant.outputs))
        for f in active:
            for name, value in f.output_shift.items():
                shift[plant.outputs.index(name)] += value
        y = self._state.step(u, x, shift)

        run_id = f"{tool.tool_id}-R{run_index + 1:06d}"
        run = Run(run_id=run_id, lot_id=lot_id, tool_id=tool.tool_id, chamber=chamber,
                  recipe_id=recipe.recipe_id, recipe_version=recipe.version,
                  adjustment_id=adjustment.adjustment_id if adjustment else None,
                  setpoints_recommended=recommended, setpoints_used=used,
                  started_at=started_at,
                  ended_at=started_at + timedelta(seconds=self.run_duration_s),
                  context=recipe.context)
        trace = self._record_trace(run, recipe.collection, u, active)
        return ProcessResult(run=run, trace=trace,
                             true_outputs=dict(zip(plant.outputs, y.tolist())),
                             incoming={n: float(v) for n, v in zip(plant.incoming, x)})

    def read_trace(self, ref: TraceRef) -> np.ndarray:
        """Samples behind a trace reference, shape (sensors, samples)."""
        return self._traces[ref.uri]

    def _record_trace(self, run: Run, collection: Sequence[str], u: np.ndarray,
                      active: Sequence[Fault]) -> TraceRef | None:
        # Draw every sensor each run, so the random stream does not depend on
        # which sensors the recipe asks for.
        n = self.n_samples
        t = np.linspace(0.0, 1.0, n)
        profile = np.clip(np.minimum(t, 1.0 - t) / 0.1, 0.0, 1.0)   # ramp, hold, ramp
        level = self._sensor_level * (1.0 + self._sensor_coupling @ (u - self.plant.baseline))
        data = level[:, None] * profile[None, :]
        data = data + 0.01 * self._sensor_level[:, None] * self._trace_rng.standard_normal(
            (len(self.sensors), n))
        for f in active:
            if f.sensor is not None:
                data[self.sensors.index(f.sensor)] += f.sensor_shift * profile
        if not collection:
            return None
        rows = [self.sensors.index(s) for s in collection]
        uri = f"sim://{self.tool.tool_id}/traces/{run.run_id}"
        self._traces[uri] = data[rows]
        return TraceRef(trace_id=f"{run.run_id}-T", run_id=run.run_id, tool_id=self.tool.tool_id,
                        sensors=tuple(collection), n_samples=n,
                        sample_period_s=self.run_duration_s / n,
                        started_at=run.started_at, uri=uri)
