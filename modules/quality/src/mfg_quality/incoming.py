"""Incoming material quality: check what suppliers send before it reaches the line.

For each received material lot the inspector compares three things against
the material's specification: the supplier's certificate (CoA), our own
measurements, and whether the two agree. A certificate that consistently
disagrees with our measurements is a supplier problem even when both are in
specification, so the scorecard tracks that bias per supplier.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime
from statistics import fmean
from typing import Iterable, Mapping, Sequence

from mfg_contracts import (CertificateValue, Decision, MaterialLot, Measurement,
                           QualityDisposition)


@dataclass(frozen=True)
class ParameterSpec:
    lsl: float | None = None
    usl: float | None = None
    coa_tolerance: float | None = None     # largest allowed |CoA - measured|
    required: bool = True                  # must be measured by us


@dataclass(frozen=True)
class MaterialSpec:
    material_id: str
    parameters: Mapping[str, ParameterSpec]


def _outside(v: float, spec: ParameterSpec) -> bool:
    return (spec.lsl is not None and v < spec.lsl) or (spec.usl is not None and v > spec.usl)


def inspect_material(lot: MaterialLot, spec: MaterialSpec,
                     certificate: Iterable[CertificateValue],
                     measurements: Iterable[Measurement], *, decided_by: str,
                     decided_at: datetime) -> QualityDisposition:
    """Accept, hold or reject one material lot.

    Reject: our measurement or the certificate is out of specification.
    Hold: a required measurement is missing, the certificate lacks a
    parameter, or certificate and measurement disagree beyond tolerance.
    """
    if lot.material_id != spec.material_id:
        raise ValueError(f"lot {lot.material_lot_id!r} is {lot.material_id!r}, "
                         f"the spec is for {spec.material_id!r}")
    coa = {c.parameter: c.value for c in certificate if c.material_lot_id == lot.material_lot_id}
    ours = {m.parameter: m.mean for m in measurements if m.lot_id == lot.material_lot_id}
    reject, hold = [], []
    for name, ps in spec.parameters.items():
        if name in ours and _outside(ours[name], ps):
            reject.append(f"{name} measured {ours[name]:g}, outside [{ps.lsl}, {ps.usl}]")
        if name in coa and _outside(coa[name], ps):
            reject.append(f"{name} certified {coa[name]:g}, outside [{ps.lsl}, {ps.usl}]")
        if ps.required and name not in ours:
            hold.append(f"{name} not measured")
        if name not in coa:
            hold.append(f"{name} missing from the certificate")
        if (ps.coa_tolerance is not None and name in coa and name in ours
                and abs(coa[name] - ours[name]) > ps.coa_tolerance):
            hold.append(f"{name}: certificate {coa[name]:g} vs measured {ours[name]:g} "
                        f"differs by more than {ps.coa_tolerance:g}")
    decision = Decision.REJECT if reject else Decision.HOLD if hold else Decision.ACCEPT
    return QualityDisposition(disposition_id=f"IQC-{lot.material_lot_id}",
                              subject_kind="material_lot", subject_id=lot.material_lot_id,
                              decision=decision, reasons=tuple(reject + hold),
                              decided_by=decided_by, decided_at=decided_at)


@dataclass
class SupplierScore:
    supplier_id: str
    lots: int = 0
    accepted: int = 0
    held: int = 0
    rejected: int = 0
    coa_bias: dict[str, float] = field(default_factory=dict)   # mean (CoA - measured)
    coa_pairs: dict[str, int] = field(default_factory=dict)

    @property
    def acceptance_rate(self) -> float:
        return self.accepted / self.lots if self.lots else math.nan


def supplier_scorecard(lots: Iterable[MaterialLot], dispositions: Iterable[QualityDisposition],
                       certificate: Iterable[CertificateValue],
                       measurements: Iterable[Measurement]) -> dict[str, SupplierScore]:
    """Per supplier: lot outcomes and how far certificates sit from our measurements."""
    lots = {l.material_lot_id: l for l in lots}
    latest = {}
    for d in dispositions:
        if d.subject_kind == "material_lot":
            latest[d.subject_id] = d
    ours = {(m.lot_id, m.parameter): m.mean for m in measurements}
    diffs: dict[tuple[str, str], list[float]] = {}
    for c in certificate:
        lot = lots.get(c.material_lot_id)
        if lot is not None and (c.material_lot_id, c.parameter) in ours:
            diffs.setdefault((lot.supplier_id, c.parameter), []).append(
                c.value - ours[(c.material_lot_id, c.parameter)])
    out: dict[str, SupplierScore] = {}
    for lot in lots.values():
        s = out.setdefault(lot.supplier_id, SupplierScore(lot.supplier_id))
        s.lots += 1
        d = latest.get(lot.material_lot_id)
        if d is not None:
            if d.decision is Decision.ACCEPT:
                s.accepted += 1
            elif d.decision is Decision.HOLD:
                s.held += 1
            else:
                s.rejected += 1
    for (supplier, parameter), values in diffs.items():
        s = out[supplier]
        s.coa_bias[parameter] = fmean(values)
        s.coa_pairs[parameter] = len(values)
    return out


def zero_acceptance_sample_size(defect_rate: float, confidence: float = 0.95) -> int:
    """Units to inspect, accepting only if none are defective, so that a lot with
    ``defect_rate`` or worse is rejected with probability ``confidence``.

    n = ln(1 - confidence) / ln(1 - defect_rate)
    """
    if not 0 < defect_rate < 1 or not 0 < confidence < 1:
        raise ValueError("defect_rate and confidence must be between 0 and 1")
    return math.ceil(math.log(1 - confidence) / math.log(1 - defect_rate))
