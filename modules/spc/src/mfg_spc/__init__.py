"""Statistical process control on measurements."""

from .monitor import (ALL_RULES, LIMITS_KIND, SOURCE, SpcError, SpcMonitor, capability,
                      estimate_limits)

__version__ = "0.1.0"

__all__ = ["ALL_RULES", "LIMITS_KIND", "SOURCE", "SpcError", "SpcMonitor", "capability",
           "estimate_limits"]
