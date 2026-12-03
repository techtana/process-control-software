"""Process engineering workbench: analysis tables, experiments and calculators."""

from .doe import (fit_effects, fractional_factorial, full_factorial, gain_from_effects,
                  propose_setpoints, sample_size_two_means)
from .tables import run_table

__version__ = "0.1.0"

__all__ = ["fit_effects", "fractional_factorial", "full_factorial", "gain_from_effects",
           "propose_setpoints", "sample_size_two_means", "run_table"]
