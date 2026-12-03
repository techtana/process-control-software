"""Facility monitoring. Not a safety system: see monitor.py."""

from .monitor import SOURCE, FacilityError, FacilityMonitor

__version__ = "0.1.0"

__all__ = ["SOURCE", "FacilityError", "FacilityMonitor"]
