"""Simulated tool, metrology and line for testing without real equipment.

The simulator speaks only the shared records in ``mfg_contracts``. A module
tested against it needs no change to run against a real tool adapter that
emits the same records.
"""

from .line import EPOCH, LineStep, SimulatedLine, SimulatedSetup, build_line
from .metrology import SimulatedMetrology
from .plant import Fault, PlantModel
from .tool import ProcessResult, SimulatedTool

__version__ = "0.1.0"

__all__ = ["EPOCH", "LineStep", "SimulatedLine", "SimulatedSetup", "build_line",
           "SimulatedMetrology", "Fault", "PlantModel", "ProcessResult", "SimulatedTool"]
