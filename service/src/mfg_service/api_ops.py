"""API for maintenance tickets, the facility sensor feed and quality."""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from mfg_contracts import (CertificateValue, Complaint, FacilityReading, MaterialLot,
                           Measurement)
from mfg_quality import MaterialSpec, ParameterSpec

from . import views
from .api import actor, runner

router = APIRouter(prefix="/api/v1")


def _now() -> datetime:
    return datetime.now(timezone.utc)


# ----- bodies -----

class TicketBody(BaseModel):
    title: str
    asset_id: str
    priority: int = Field(ge=1, le=4)


class CloseBody(BaseModel):
    resolution: str
    cancelled: bool = False


class ReadingBody(BaseModel):
    asset_id: str
    sensor: str
    value: float
    measured_at: datetime
    unit: str = ""


class ReadingsBody(BaseModel):
    readings: list[ReadingBody]


class SpecBody(BaseModel):
    lsl: float | None = None
    usl: float | None = None
    coa_tolerance: float | None = None
    required: bool = True

    def spec(self) -> ParameterSpec:
        return ParameterSpec(self.lsl, self.usl, self.coa_tolerance, self.required)


class MaterialLotBody(BaseModel):
    material_lot_id: str
    material_id: str
    supplier_id: str
    quantity: float
    unit: str = ""
    received_at: datetime | None = None
    certificate: dict[str, float] = Field(default_factory=dict)
    certificate_issued_at: datetime | None = None


class InspectBody(BaseModel):
    spec: dict[str, SpecBody]
    measurements: dict[str, list[float]] = Field(default_factory=dict)
    measured_at: datetime | None = None
    source_tool_id: str = "IQC-LAB"


class ReleaseBody(BaseModel):
    specs: dict[str, SpecBody] | None = None


class ComplaintBody(BaseModel):
    complaint_id: str
    customer_id: str
    product_id: str
    lot_ids: list[str]
    description: str
    received_at: datetime | None = None


# ----- tickets -----

@router.post("/tickets", status_code=201)
def open_ticket(request: Request, body: TicketBody, uid: str = Depends(actor)):
    with runner(request).locked() as site:
        return site.open_ticket(uid, title=body.title, asset_id=body.asset_id,
                                priority=body.priority).to_dict()


@router.post("/tickets/{ticket_id}/start")
def start_ticket(request: Request, ticket_id: str, uid: str = Depends(actor)):
    with runner(request).locked() as site:
        return site.start_ticket(uid, ticket_id).to_dict()


@router.post("/tickets/{ticket_id}/close")
def close_ticket(request: Request, ticket_id: str, body: CloseBody, uid: str = Depends(actor)):
    with runner(request).locked() as site:
        return site.close_ticket(uid, ticket_id, resolution=body.resolution,
                                 cancelled=body.cancelled).to_dict()


# ----- facility feed -----

@router.post("/facility/readings")
def facility_readings(request: Request, body: ReadingsBody, uid: str = Depends(actor)):
    """For a feed account (role ``facility_feed``), normally with a bearer token."""
    readings = [FacilityReading(**r.model_dump()) for r in body.readings]
    with runner(request).locked() as site:
        alarms = site.ingest_facility(uid, readings)
    return {"accepted": len(readings), "alarms": [a.to_dict() for a in alarms]}


# ----- quality: incoming material -----

@router.post("/quality/material-lots", status_code=201)
def receive_material(request: Request, body: MaterialLotBody, uid: str = Depends(actor)):
    received = body.received_at or _now()
    lot = MaterialLot(material_lot_id=body.material_lot_id, material_id=body.material_id,
                      supplier_id=body.supplier_id, received_at=received,
                      quantity=body.quantity, unit=body.unit)
    issued = body.certificate_issued_at or received
    certs = [CertificateValue(material_lot_id=lot.material_lot_id, parameter=p, value=v,
                              issued_at=issued) for p, v in body.certificate.items()]
    with runner(request).locked() as site:
        site.receive_material(uid, lot, certs)
    return lot.to_dict()


@router.post("/quality/material-lots/{material_lot_id}/inspect")
def inspect(request: Request, material_lot_id: str, body: InspectBody,
            uid: str = Depends(actor)):
    at = body.measured_at or _now()
    stamp = int(at.timestamp())
    measurements = [Measurement(measurement_id=f"{material_lot_id}-{p}-{stamp}",
                                lot_id=material_lot_id, parameter=p, values=tuple(v),
                                measured_at=at, source_tool_id=body.source_tool_id)
                    for p, v in body.measurements.items()]
    with runner(request).locked() as site:
        material = site.material_lot(material_lot_id).material_id
        spec = MaterialSpec(material, {p: s.spec() for p, s in body.spec.items()})
        return site.inspect_material(uid, material_lot_id, spec, measurements).to_dict()


@router.get("/quality/suppliers")
def suppliers(request: Request, uid: str = Depends(actor)):
    with runner(request).locked() as site:
        return views.supplier_scores(site)


# ----- quality: product lots and complaints -----

@router.get("/quality/lots/{lot_id}")
def lot(request: Request, lot_id: str, uid: str = Depends(actor)):
    with runner(request).locked() as site:
        return views.lot(site, lot_id)


@router.post("/quality/lots/{lot_id}/release")
def release(request: Request, lot_id: str, body: ReleaseBody, uid: str = Depends(actor)):
    specs = None if body.specs is None else {p: s.spec() for p, s in body.specs.items()}
    with runner(request).locked() as site:
        return site.release_lot(uid, lot_id, specs).to_dict()


@router.get("/quality/dispositions/{subject_id}")
def dispositions(request: Request, subject_id: str, uid: str = Depends(actor)):
    with runner(request).locked() as site:
        return [d.to_dict() for d in site.dispositions(subject_id)]


@router.post("/quality/complaints", status_code=201)
def record_complaint(request: Request, body: ComplaintBody, uid: str = Depends(actor)):
    c = Complaint(complaint_id=body.complaint_id, customer_id=body.customer_id,
                  product_id=body.product_id, lot_ids=tuple(body.lot_ids),
                  description=body.description, received_at=body.received_at or _now())
    with runner(request).locked() as site:
        return site.record_complaint(uid, c).to_dict()


@router.get("/quality/complaints")
def complaints(request: Request, limit: int = 50, uid: str = Depends(actor)):
    with runner(request).locked() as site:
        return [c.to_dict() for c in site.complaints(limit)]


@router.get("/quality/complaints/{complaint_id}")
def investigation(request: Request, complaint_id: str, uid: str = Depends(actor)):
    with runner(request).locked() as site:
        return views.investigation(site, complaint_id)


# ----- serialized units -----

class LineRecordsBody(BaseModel):
    records: list[dict]


class CloseDefectBody(BaseModel):
    status: str = Field(pattern="^(repaired|scrapped|false_call)$")
    note: str = ""


@router.post("/line/records")
def line_records(request: Request, body: LineRecordsBody, uid: str = Depends(actor)):
    """For a line or test-station account (role ``line_feed``). Each item is a
    record in the shared JSON form (``"record": "Unit"``, ``"TestResult"``, ...)."""
    from fastapi import HTTPException
    from mfg_contracts import record_from_dict
    records = []
    for i, item in enumerate(body.records):
        try:
            records.append(record_from_dict(item))
        except (ValueError, TypeError, KeyError) as exc:
            raise HTTPException(422, f"record {i} cannot be read: {exc}") from None
    with runner(request).locked() as site:
        report = site.ingest_line(uid, records)
    return {"accepted": len(report.accepted), "duplicates": len(report.duplicates),
            "held": len(report.held),
            "refused": [{"record": type(r).__name__, "reason": why}
                        for r, why in report.refused]}


@router.get("/units/{unit_id}")
def unit(request: Request, unit_id: str, uid: str = Depends(actor)):
    with runner(request).locked() as site:
        return views.unit_history(site, unit_id)


@router.get("/where-used/{child_id}")
def where_used(request: Request, child_id: str, uid: str = Depends(actor)):
    """Every finished unit containing a component lot or sub-assembly."""
    with runner(request).locked() as site:
        return {"child_id": child_id, "units": list(site.collection.where_used(child_id))}


@router.post("/defects/{defect_id}/close")
def close_defect(request: Request, defect_id: str, body: CloseDefectBody,
                 uid: str = Depends(actor)):
    with runner(request).locked() as site:
        return site.close_defect(uid, defect_id, status=body.status, note=body.note).to_dict()


@router.get("/yield")
def line_yield(request: Request, limit: int = 5000, by: str = "tool_id",
               uid: str = Depends(actor)):
    with runner(request).locked() as site:
        return views.line_yield(site, limit, by)
