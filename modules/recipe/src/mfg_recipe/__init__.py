"""Recipe management: versions, releases, rollbacks and bounded adjustments."""

from .manager import (ADJUSTMENT_KIND, LIMITS_KIND, RECIPE_KIND, Dispatch, RecipeError,
                      RecipeManager)

__version__ = "0.1.0"

__all__ = ["ADJUSTMENT_KIND", "LIMITS_KIND", "RECIPE_KIND", "Dispatch", "RecipeError",
           "RecipeManager"]
