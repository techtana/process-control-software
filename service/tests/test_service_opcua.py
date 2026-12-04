"""The service running an OPC UA assembly station: recipe push, cycles, holds, outages."""

import pytest

from mfg_opcua.sim import SimulatedStation
from service_helpers import make, post, sign_in

RECIPE = "SCREW-A"


def mapping_file(folder, sim):
    m = sim.mapping
    path = folder / "screw.toml"
    path.write_text(f'''
[station]
tool_id = "{m.tool_id}"
tool_type = "{m.tool_type}"
endpoint = "{m.endpoint}"
namespace = "{m.namespace}"
product_id = "{m.product_id}"
work_order_node = "{m.work_order_node}"
hold_node = "{m.hold_node}"
program_node = "{m.program_node}"
[cycle]
counter = "{m.counter}"
serial = "{m.serial}"
result = "{m.result}"
fault_code = "{m.fault_code}"
cycle_time = "{m.cycle_time}"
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
''', encoding="utf-8")
    return path


@pytest.fixture
def sim():
    with SimulatedStation(seed=2) as s:
        yield s


def release_recipe(client, torque):
    eng = sign_in(client, "eng-1")
    r = post(client, f"/api/v1/recipes/{RECIPE}/drafts", eng,
             {"tool_type": "screwdriving", "setpoints": {"torque_target": torque}})
    assert r.status_code == 201, r.text
    version = r.json()["version"]
    cid = post(client, "/api/v1/changes", eng, {"target_kind": "recipe",
                                                 "target_id": f"{RECIPE}@{version}",
                                                 "summary": "screw torque"}).json()["change_id"]
    post(client, f"/api/v1/changes/{cid}/approve", sign_in(client, "approver-1"))
    eng = sign_in(client, "eng-1")
    assert post(client, f"/api/v1/recipes/{RECIPE}/release", eng,
                {"version": version, "change_id": cid}).status_code == 200


def test_an_opcua_station_runs_under_the_service(tmp_path, sim):
    from service_helpers import Dispatch
    app, client = make(tmp_path / "site", equipment="opcua",
                       stations=(mapping_file(tmp_path, sim),),
                       dispatch=False)
    runner = app.state.runner
    object.__setattr__(runner.config, "dispatch", (Dispatch("SCREW-01", RECIPE, 0.0),))
    release_recipe(client, 1.5)

    runner.step()                                   # first contact; recipe pushed
    assert sim.torque_target.read_value() == 1.5 and sim.program.read_value() == "SCREW-A@1"
    for i in range(3):
        sim.cycle(f"SN-{i}")
        runner.step()
    sign_in(client, "eng-1")
    h = client.get("/api/v1/units/SN-2").json()
    assert h["unit"]["lot_id"] == "WO-1" and h["runs"][0]["recipe_id"] == RECIPE
    assert {t["test_name"] for t in h["tests"]} == {"final_torque", "cycle_ok"}
    y = client.get("/api/v1/yield").json()
    assert y["stations"][0]["units"] == 3

    # a new recipe version reaches the station at the next step
    release_recipe(client, 1.6)
    runner.step()
    assert sim.torque_target.read_value() == 1.6

    # a hold placed at the site stops the station itself
    with runner.locked() as site:
        hold = site.holds.place("SCREW-01", reason="test hold", placed_by="spc")
    runner.step()
    assert sim.hold.read_value() is True
    with pytest.raises(RuntimeError, match="on hold"):
        sim.cycle("SN-9")
    tech = sign_in(client, "technician-1")
    post(client, f"/api/v1/holds/{hold.hold_id}/release", tech, {"note": "checked"})
    runner.step()
    assert sim.hold.read_value() is False

    # the station goes away: one alarm, the loop keeps running, recovery is noted
    sim.stop()
    runner.step()
    runner.step()
    status = client.get("/api/v1/status").json()
    assert "SCREW-01" in status["equipment_down"]
    with runner.locked() as site:
        down = [a for a in site.alarms() if a.alarm_id.startswith("RT-EQUIP-")]
    assert len(down) == 1
    runner.close()                  # disconnects the station client and its thread
