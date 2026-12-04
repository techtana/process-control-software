"""Station mapping: which OPC UA nodes mean what, read from a TOML file.

Node identifiers are given without a namespace index (``s=Station.Counter``,
``i=1023``); the index is looked up from the station's namespace URI when the
adapter connects, because indexes can change when a server restarts.

Example (screwdriving station)::

    [station]
    tool_id = "SCREW-01"
    tool_type = "screwdriving"
    endpoint = "opc.tcp://10.0.0.5:4840"
    namespace = "urn:example:screwdriver"
    product_id = "PHONE-A"
    work_order_node = "s=Station.WorkOrder"   # optional; else default_work_order
    hold_node = "s=Station.Hold"              # optional; the site writes True while held
    program_node = "s=Station.Program"        # optional; receives "<recipe>@<version>"

    [cycle]
    counter = "s=Station.CycleCounter"        # increases by one per finished cycle
    serial = "s=Station.SerialNumber"
    result = "s=Station.ResultOK"             # True = OK
    fault_code = "s=Station.FaultCode"        # optional; the defect code on NOK
    cycle_time = "s=Station.CycleTime"        # optional, seconds

    [[setpoints]]
    name = "torque_target"
    node = "s=Station.TorqueTarget"
    unit = "Nm"
    lower = 0.5
    upper = 3.0

    [[measurements]]
    name = "final_torque"
    node = "s=Station.FinalTorque"
    unit = "Nm"
    lsl = 1.3
    usl = 1.7
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from mfg_contracts import ParameterDef, ParameterKind, ToolDef


class MappingError(ValueError):
    pass


@dataclass(frozen=True)
class Setpoint:
    name: str
    node: str
    unit: str = ""
    lower: float | None = None
    upper: float | None = None


@dataclass(frozen=True)
class MeasuredValue:
    name: str
    node: str
    unit: str = ""
    lsl: float | None = None
    usl: float | None = None


@dataclass(frozen=True)
class StationMapping:
    tool_id: str
    tool_type: str
    endpoint: str
    namespace: str
    product_id: str
    counter: str
    serial: str
    result: str
    fault_code: str | None = None
    cycle_time: str | None = None
    work_order_node: str | None = None
    default_work_order: str = "WO-UNASSIGNED"
    hold_node: str | None = None
    program_node: str | None = None
    default_recipe: str = "STATION-LOCAL"
    setpoints: tuple[Setpoint, ...] = ()
    measurements: tuple[MeasuredValue, ...] = ()
    poll_timeout_s: float = 5.0

    def tool_def(self) -> ToolDef:
        """Master data for this station, built from the mapping."""
        params = [ParameterDef(name=s.name, kind=ParameterKind.SETPOINT, unit=s.unit,
                               lower=s.lower, upper=s.upper) for s in self.setpoints]
        params += [ParameterDef(name=m.name, kind=ParameterKind.MEASUREMENT, unit=m.unit)
                   for m in self.measurements]
        return ToolDef(tool_id=self.tool_id, tool_type=self.tool_type, parameters=tuple(params))


def load_mapping(path: str | Path) -> StationMapping:
    try:
        data = tomllib.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise MappingError(f"cannot read {path}: {exc}") from exc
    return mapping_from_dict(data, where=str(path))


def mapping_from_dict(data: dict, where: str = "mapping") -> StationMapping:
    st, cy = data.get("station", {}), data.get("cycle", {})
    missing = [f"station.{k}" for k in ("tool_id", "tool_type", "endpoint", "namespace",
                                       "product_id") if not st.get(k)]
    missing += [f"cycle.{k}" for k in ("counter", "serial", "result") if not cy.get(k)]
    if missing:
        raise MappingError(f"{where}: missing {', '.join(missing)}")
    if not st["endpoint"].startswith("opc.tcp://"):
        raise MappingError(f"{where}: station.endpoint must start with opc.tcp://")
    setpoints = tuple(Setpoint(**s) for s in data.get("setpoints", []))
    measurements = tuple(MeasuredValue(**m) for m in data.get("measurements", []))
    names = [s.name for s in setpoints] + [m.name for m in measurements]
    dup = sorted({n for n in names if names.count(n) > 1})
    if dup:
        raise MappingError(f"{where}: names used twice: {dup}")
    return StationMapping(
        tool_id=st["tool_id"], tool_type=st["tool_type"], endpoint=st["endpoint"],
        namespace=st["namespace"], product_id=st["product_id"],
        counter=cy["counter"], serial=cy["serial"], result=cy["result"],
        fault_code=cy.get("fault_code"), cycle_time=cy.get("cycle_time"),
        work_order_node=st.get("work_order_node"),
        default_work_order=st.get("default_work_order", "WO-UNASSIGNED"),
        hold_node=st.get("hold_node"), program_node=st.get("program_node"),
        default_recipe=st.get("default_recipe", "STATION-LOCAL"),
        setpoints=setpoints, measurements=measurements,
        poll_timeout_s=float(st.get("poll_timeout_s", 5.0)))
