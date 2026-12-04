"""OPC UA equipment adapter for assembly and robot stations."""

from .mapping import (MappingError, MeasuredValue, Setpoint, StationMapping, load_mapping,
                      mapping_from_dict)
from .station import OpcUaStation, StationError

__version__ = "0.1.0"

__all__ = ["MappingError", "MeasuredValue", "Setpoint", "StationMapping", "load_mapping",
           "mapping_from_dict", "OpcUaStation", "StationError"]
