"""Shared records for the production system.

Modules exchange these records and nothing else. A module may import this
package; it may not import another module. The package depends only on the
Python standard library.
"""

from ._base import SCHEMA_VERSION, ContractError, Record
from .access import AccessDenied, UserAccount
from .alarm import Alarm, Severity
from .change import ChangeRequest, ChangeStatus
from .data import Measurement, TraceRef
from .discrete import (Assembly, ChildKind, Defect, DefectStatus, TestResult, Unit,
                       UnitRun)
from .master import Lot, ParameterDef, ParameterKind, ToolDef
from .ops import CHART_SOURCES, ControllerSetting, ControlLimits, FacilityReading, Hold, Ticket, TicketStatus
from .quality import (CertificateValue, Complaint, Decision, MaterialLot, MaterialUse,
                      QualityDisposition)
from .recipe import AdjustmentLimits, RecipeAdjustment, RecipeStatus, RecipeVersion
from .run import Run
from .store import INDEX, JsonlLog, MemoryLog, SqliteLog, SqliteStore, read_jsonl

__version__ = "0.7.0"

#: Every record type by name, for decoding stored or received records.
RECORD_TYPES = {cls.__name__: cls for cls in (
    AccessDenied, AdjustmentLimits, Alarm, CertificateValue, ChangeRequest, Complaint, ControllerSetting, ControlLimits,
    FacilityReading, Hold, Lot, MaterialLot, MaterialUse, Measurement, ParameterDef,
    QualityDisposition, RecipeAdjustment, RecipeVersion, Run, Ticket, ToolDef, TraceRef,
    UserAccount, Unit, Assembly, TestResult, Defect, UnitRun)}


def record_from_dict(data):
    """Rebuild any record from :meth:`Record.to_dict` output."""
    name = data.get("record")
    if name not in RECORD_TYPES:
        raise ContractError(f"unknown record type {name!r}")
    return RECORD_TYPES[name].from_dict(data)


__all__ = ["SCHEMA_VERSION", "ContractError", "Record", "RECORD_TYPES", "record_from_dict",
           "Alarm", "Severity", "ChangeRequest", "ChangeStatus", "Measurement",
           "TraceRef", "Lot", "ParameterDef", "ParameterKind", "ToolDef",
           "CHART_SOURCES", "ControllerSetting", "ControlLimits", "FacilityReading", "Hold", "Ticket", "TicketStatus",
           "CertificateValue", "Complaint", "Decision", "MaterialLot", "MaterialUse",
           "QualityDisposition",
           "AdjustmentLimits", "RecipeAdjustment", "RecipeStatus", "RecipeVersion", "Run",
           "JsonlLog", "MemoryLog", "SqliteLog", "SqliteStore", "INDEX", "read_jsonl",
           "AccessDenied", "UserAccount", "Unit", "Assembly", "ChildKind", "TestResult",
           "Defect", "DefectStatus", "UnitRun"]
