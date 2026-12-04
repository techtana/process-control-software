"""The OPC UA adapter against a simulated screwdriving station over real OPC UA."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from mfg_collection import Collector
from mfg_contracts import (Defect, MemoryLog, RecipeStatus, RecipeVersion, Run, TestResult,
                           Unit)
from mfg_opcua import MappingError, OpcUaStation, StationError, load_mapping
from mfg_opcua.mapping import mapping_from_dict
from mfg_opcua.sim import SimulatedStation, free_port, sim_mapping

T0 = datetime(2027, 1, 1, tzinfo=timezone.utc)


@pytest.fixture
def sim():
    with SimulatedStation(seed=1) as s:
        yield s


@pytest.fixture
def adapter(sim):
    a = OpcUaStation(sim.mapping)
    yield a
    a.close()


def dispatch(torque, version=1):
    recipe = RecipeVersion(recipe_id="SCREW-A", version=version, tool_type="screwdriving",
                           setpoints={"torque_target": torque}, status=RecipeStatus.RELEASED,
                           created_at=T0, created_by="eng-1", change_id="C1")
    return SimpleNamespace(tool_id="SCREW-01", recipe=recipe, adjustment=None,
                           setpoints={"torque_target": torque})


def test_mapping_file_and_master_data(tmp_path):
    path = tmp_path / "screw.toml"
    path.write_text('''
[station]
tool_id = "SCREW-01"
tool_type = "screwdriving"
endpoint = "opc.tcp://10.0.0.5:4840"
namespace = "urn:x"
product_id = "PHONE-A"
[cycle]
counter = "s=C"
serial = "s=S"
result = "s=R"
[[setpoints]]
name = "torque_target"
node = "s=T"
lower = 0.5
upper = 3.0
[[measurements]]
name = "final_torque"
node = "s=F"
lsl = 1.3
usl = 1.7
''', encoding="utf-8")
    m = load_mapping(path)
    tool = m.tool_def()
    assert tool.tool_id == "SCREW-01" and tool.parameter("torque_target").upper == 3.0
    assert tool.names("measurement") == ("final_torque",)
    with pytest.raises(MappingError, match="cycle.serial"):
        mapping_from_dict({"station": {"tool_id": "a", "tool_type": "b", "endpoint":
                                       "opc.tcp://x", "namespace": "n", "product_id": "p"},
                           "cycle": {"counter": "s=C", "result": "s=R"}})
    with pytest.raises(MappingError, match="opc.tcp"):
        mapping_from_dict({"station": {"tool_id": "a", "tool_type": "b", "endpoint": "http://x",
                                       "namespace": "n", "product_id": "p"},
                           "cycle": {"counter": "c", "serial": "s", "result": "r"}})


def test_cycles_become_records_the_collector_accepts(sim, adapter):
    assert adapter.poll(T0) == []                 # first contact: start from the current count
    adapter.process(dispatch(1.5))
    assert sim.torque_target.read_value() == 1.5 and sim.program.read_value() == "SCREW-A@1"
    assert sim.cycle("SN-0001")
    records = adapter.poll(T0)
    kinds = [type(r).__name__ for r in records]
    assert kinds == ["Lot", "Unit", "Run", "TestResult", "TestResult", "TestResult"]
    run = records[2]
    assert run.unit_ids == ("SN-0001",) and run.recipe_id == "SCREW-A" and run.lot_id == "WO-1"
    assert run.setpoints_used == {"torque_target": 1.5}
    assert run.ended_at - run.started_at == timedelta(seconds=4.2)
    tests = {r.test_name: r for r in records if isinstance(r, TestResult)}
    assert tests["cycle_ok"].passed and tests["final_torque"].lsl == 1.3
    assert adapter.poll(T0) == []                 # nothing new

    c = Collector(MemoryLog())
    rep = c.ingest(records)
    assert len(rep.accepted) == len(records) and not rep.refused
    assert c.unit_history("SN-0001")["tests"][0].unit_id == "SN-0001"


def test_a_bad_screw_gives_a_defect_and_rework_counts_attempts(sim, adapter):
    adapter.poll(T0)
    adapter.process(dispatch(2.2))                # torque target far above the limit
    assert not sim.cycle("SN-0002")
    first = adapter.poll(T0)
    defect = next(r for r in first if isinstance(r, Defect))
    assert defect.code == "TORQUE_HIGH" and defect.unit_id == "SN-0002"
    adapter.process(dispatch(1.5, version=2))     # corrected recipe; the unit is reworked
    assert sim.torque_target.read_value() == 1.5
    assert sim.cycle("SN-0002")
    second = adapter.poll(T0 + timedelta(minutes=1))
    ok = next(r for r in second if isinstance(r, TestResult) and r.test_name == "cycle_ok")
    assert ok.passed and ok.attempt == 2
    c = Collector(MemoryLog())
    assert not c.ingest(first + second).refused
    assert [t.attempt for t in c.test_results(unit_id="SN-0002", test_name="cycle_ok")] == [1, 2]


def test_setpoints_are_written_only_when_they_change(sim, adapter):
    adapter.process(dispatch(1.5))
    sim.torque_target.write_value(1.1)            # someone changed it at the station
    adapter.process(dispatch(1.5))                # same dispatch: not rewritten
    assert sim.torque_target.read_value() == 1.1
    adapter.poll(T0)
    sim.cycle("SN-0003")
    run = next(r for r in adapter.poll(T0) if isinstance(r, Run))
    assert run.setpoints_recommended == {"torque_target": 1.5}
    assert run.setpoints_used == {"torque_target": 1.1}       # the difference is kept


def test_missed_cycles_hold_and_connection_errors(sim, adapter):
    adapter.poll(T0)
    for i in range(3):
        sim.cycle(f"SN-1{i}")
    records = adapter.poll(T0)
    assert adapter.missed_cycles == 2
    assert next(r for r in records if isinstance(r, Unit)).unit_id == "SN-12"
    adapter.set_hold(True)
    assert sim.hold.read_value() is True
    with pytest.raises(RuntimeError, match="on hold"):
        sim.cycle("SN-20")
    adapter.set_hold(False)
    assert sim.cycle("SN-20")

    import threading
    before = threading.active_count()
    dead = OpcUaStation(sim_mapping(f"opc.tcp://127.0.0.1:{free_port()}/none/"))
    with pytest.raises(StationError, match="cannot connect"):
        dead.poll(T0)
    assert threading.active_count() <= before, "a failed connection left a thread running"
    with pytest.raises(StationError):
        adapter.samples(None)
