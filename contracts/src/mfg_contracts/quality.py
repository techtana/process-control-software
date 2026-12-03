"""Quality records: purchased material, its certificates, use, decisions and complaints."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime
from enum import Enum

from ._base import Record, require, require_id, utc


@dataclass(frozen=True, kw_only=True)
class MaterialLot(Record):
    """A received lot of purchased material (chemical, gas, substrate, part)."""

    material_lot_id: str
    material_id: str
    supplier_id: str
    received_at: datetime
    quantity: float
    unit: str = ""

    def __post_init__(self) -> None:
        for name in ("material_lot_id", "material_id", "supplier_id"):
            require_id(getattr(self, name), f"MaterialLot.{name}")
        require(isinstance(self.quantity, (int, float)) and self.quantity > 0,
                "MaterialLot.quantity must be positive")
        self._set("quantity", float(self.quantity))
        self._set("received_at", utc(self.received_at, "MaterialLot.received_at"))


@dataclass(frozen=True, kw_only=True)
class CertificateValue(Record):
    """One value the supplier reports for a material lot (certificate of analysis)."""

    material_lot_id: str
    parameter: str
    value: float
    issued_at: datetime

    def __post_init__(self) -> None:
        require_id(self.material_lot_id, "CertificateValue.material_lot_id")
        require_id(self.parameter, "CertificateValue.parameter")
        require(isinstance(self.value, (int, float)) and math.isfinite(self.value),
                "CertificateValue.value must be a finite number")
        self._set("value", float(self.value))
        self._set("issued_at", utc(self.issued_at, "CertificateValue.issued_at"))


@dataclass(frozen=True, kw_only=True)
class MaterialUse(Record):
    """A run consumed some of a material lot. This links product to supplier."""

    run_id: str
    material_lot_id: str
    quantity: float = 0.0

    def __post_init__(self) -> None:
        require_id(self.run_id, "MaterialUse.run_id")
        require_id(self.material_lot_id, "MaterialUse.material_lot_id")
        require(isinstance(self.quantity, (int, float)) and self.quantity >= 0,
                "MaterialUse.quantity must not be negative")
        self._set("quantity", float(self.quantity))


class Decision(str, Enum):
    ACCEPT = "accept"
    HOLD = "hold"
    REJECT = "reject"


@dataclass(frozen=True, kw_only=True)
class QualityDisposition(Record):
    """A quality decision on a material lot (incoming) or a product lot (outgoing)."""

    disposition_id: str
    subject_kind: str             # "material_lot" or "product_lot"
    subject_id: str
    decision: Decision
    reasons: tuple[str, ...] = ()
    decided_by: str
    decided_at: datetime

    def __post_init__(self) -> None:
        for name in ("disposition_id", "subject_id", "decided_by"):
            require_id(getattr(self, name), f"QualityDisposition.{name}")
        require(self.subject_kind in ("material_lot", "product_lot"),
                "QualityDisposition.subject_kind must be 'material_lot' or 'product_lot'")
        self._set("decision", Decision(self.decision))
        self._set("reasons", tuple(self.reasons))
        if self.decision is not Decision.ACCEPT:
            require(len(self.reasons) > 0, "a hold or reject needs at least one reason")
        self._set("decided_at", utc(self.decided_at, "QualityDisposition.decided_at"))


@dataclass(frozen=True, kw_only=True)
class Complaint(Record):
    """A customer complaint or return about shipped product lots."""

    complaint_id: str
    customer_id: str
    product_id: str
    lot_ids: tuple[str, ...]
    description: str
    received_at: datetime

    def __post_init__(self) -> None:
        for name in ("complaint_id", "customer_id", "product_id"):
            require_id(getattr(self, name), f"Complaint.{name}")
        self._set("lot_ids", tuple(self.lot_ids))
        require(len(self.lot_ids) > 0, "a complaint must name at least one lot")
        for lot in self.lot_ids:
            require_id(lot, "Complaint.lot_ids item")
        require(isinstance(self.description, str) and bool(self.description.strip()),
                "Complaint.description must not be empty")
        self._set("received_at", utc(self.received_at, "Complaint.received_at"))
