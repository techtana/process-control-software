"""A simulated screwdriving station served over real OPC UA, for tests and demos.

It runs an OPC UA server in-process with the nodes of :func:`sim_mapping`.
Call :meth:`SimulatedStation.cycle` to finish one screwing cycle: the final
torque follows the written torque target plus an offset and noise, the result
is OK when torque and angle are inside their limits, and the counter goes up.
While the hold node is True the station refuses to cycle.
"""

from __future__ import annotations

import random
import socket

from .mapping import MeasuredValue, Setpoint, StationMapping

NAMESPACE = "urn:mfg-suite:sim:screwdriver"


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def sim_mapping(endpoint: str, tool_id: str = "SCREW-01", product_id: str = "PHONE-A"
                ) -> StationMapping:
    return StationMapping(
        tool_id=tool_id, tool_type="screwdriving", endpoint=endpoint, namespace=NAMESPACE,
        product_id=product_id, counter="s=Station.CycleCounter", serial="s=Station.SerialNumber",
        result="s=Station.ResultOK", fault_code="s=Station.FaultCode",
        cycle_time="s=Station.CycleTime", work_order_node="s=Station.WorkOrder",
        hold_node="s=Station.Hold", program_node="s=Station.Program",
        setpoints=(Setpoint("torque_target", "s=Station.TorqueTarget", "Nm", 0.5, 3.0),),
        measurements=(MeasuredValue("final_torque", "s=Station.FinalTorque", "Nm", 1.3, 1.7),
                      MeasuredValue("final_angle", "s=Station.FinalAngle", "deg", 600, 900)))


class SimulatedStation:
    def __init__(self, *, seed: int = 0, torque_offset: float = 0.0, noise: float = 0.03,
                 port: int | None = None) -> None:
        from asyncua.sync import Server
        from asyncua import ua
        self.port = port or free_port()
        self.endpoint = f"opc.tcp://127.0.0.1:{self.port}/sim-station/"
        self.rng = random.Random(seed)
        self.torque_offset = torque_offset
        self.noise = noise
        self.server = Server()
        self.server.set_endpoint(self.endpoint)
        self.server.set_server_name("Simulated screwdriving station")
        idx = self.server.register_namespace(NAMESPACE)
        obj = self.server.nodes.objects.add_object(ua.NodeId("Station", idx), "Station")

        def var(name, value, writable=False, vtype=None):
            node = obj.add_variable(ua.NodeId(f"Station.{name}", idx), name, value, vtype)
            if writable:
                node.set_writable()
            return node

        self.counter = var("CycleCounter", 0, vtype=ua.VariantType.Int64)
        self.serial = var("SerialNumber", "")
        self.result = var("ResultOK", True)
        self.fault = var("FaultCode", "")
        self.cycle_time = var("CycleTime", 0.0)
        self.work_order = var("WorkOrder", "WO-1", writable=True)
        self.hold = var("Hold", False, writable=True)
        self.program = var("Program", "", writable=True)
        self.torque_target = var("TorqueTarget", 1.5, writable=True)
        self.final_torque = var("FinalTorque", 0.0)
        self.final_angle = var("FinalAngle", 0.0)
        self.server.start()
        self.mapping = sim_mapping(self.endpoint)

    def cycle(self, serial: str) -> bool:
        """Finish one cycle on ``serial``; returns the OK result. Refuses while held."""
        if self.hold.read_value():
            raise RuntimeError("the station is on hold")
        target = float(self.torque_target.read_value())
        torque = target + self.torque_offset + self.rng.gauss(0.0, self.noise)
        angle = 720 + self.rng.gauss(0.0, 40.0)
        ok = 1.3 <= torque <= 1.7 and 600 <= angle <= 900
        self.serial.write_value(serial)
        self.final_torque.write_value(float(torque))
        self.final_angle.write_value(float(angle))
        self.result.write_value(bool(ok))
        self.fault.write_value("" if ok else ("TORQUE_HIGH" if torque > 1.7 else
                                              "TORQUE_LOW" if torque < 1.3 else "ANGLE"))
        self.cycle_time.write_value(4.2)
        from asyncua import ua
        self.counter.write_value(ua.Variant(int(self.counter.read_value()) + 1,
                                            ua.VariantType.Int64))
        return ok

    def stop(self) -> None:
        """Stop serving. Safe to call more than once."""
        if getattr(self, "_stopped", False):
            return
        self._stopped = True
        self.server.stop()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.stop()
