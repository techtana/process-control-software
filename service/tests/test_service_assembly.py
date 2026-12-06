"""The service running the simulated assembly line: configuration, the supplier
feed, the loop, the screens' data, and a restart."""

import dataclasses
import logging
from datetime import timedelta

from fastapi.testclient import TestClient

from mfg_access import USER_ACCESS_KIND
from mfg_recipe import RECIPE_KIND
from mfg_service import Dispatch, build
from mfg_sim.assembly import ASSY, FCT, RECIPES, RWK, SCR
from service_helpers import Clock, config, sign_in, staff

DISPATCH = tuple(Dispatch(r.tool_id, r.recipe_id, 0.0) for r in RECIPES)


def assembly_config(folder, **options):
    cfg = config(folder, equipment="assembly", sim_seed=5,
                 sim_options={"scenario": "demo", **options}, dispatch=False)
    return dataclasses.replace(cfg, dispatch=DISPATCH)


def commission(site):
    """Staff, the supplier feed's account, and a released recipe per station."""
    staff(site)
    c = site.propose_change("admin-1", target_kind=USER_ACCESS_KIND, target_id="ems-feed",
                            summary="supplier feed")
    site.approve_change("admin-2", c.change_id)
    site.change_account("admin-1", c.change_id, display_name="supplier feed",
                        roles=("line_feed",))
    for r in RECIPES:
        site.draft_recipe("eng-1", recipe_id=r.recipe_id, tool_type=r.tool_type,
                          setpoints=dict(r.setpoints))
        change = site.propose_change("eng-1", target_kind=RECIPE_KIND,
                                     target_id=f"{r.recipe_id}@1", summary="release")
        site.approve_change("approver-1", change.change_id)
        site.release_recipe("eng-1", r.recipe_id, 1, change.change_id)


def steps(app, clock, n, seconds=60):
    for _ in range(n):
        clock.now += timedelta(seconds=seconds)
        app.state.runner.step()


def test_the_configuration_checks_assembly_settings(tmp_path):
    assert assembly_config(tmp_path).check() == []
    bad = assembly_config(tmp_path, speed=3, scenario="chaos")
    problems = " ".join(bad.check())
    assert "['speed'] are not assembly line options" in problems
    assert "equipment.scenario must be one of" in problems
    for bad in ({"scenario": ["demo"]}, {"wo_size": 50.0}, {"buffer": True},
                {"cycle_s": {"XYZ": 1.0}}, {"feed_account": ""}, {"transport_s": 1e15},
                {"max_gap_s": 1e15}):
        assert assembly_config(tmp_path, **bad).check(), bad
    negative = dataclasses.replace(assembly_config(tmp_path), sim_seed=-1)
    assert any("seed" in p for p in negative.check())


def test_the_assembly_line_runs_under_the_service_and_resumes(tmp_path):
    clock = Clock()
    app = build(assembly_config(tmp_path), clock=clock, run_loop=False)
    runner = app.state.runner
    with runner.locked() as site:
        assert {ASSY, SCR, FCT, RWK} <= set(site.tools) and len(runner.feeds) == 1
        commission(site)
    steps(app, clock, 90)
    assert runner.health.errors == 0, runner.health.last_error
    client = TestClient(app)
    sign_in(client, "quality-1")
    device = client.get("/api/v1/units/DV0000001").json()
    assert {c["position"] for c in device["components"]} == {"MLB", "BAT"}
    board = device["components"][0]["child_id"]
    assert client.get(f"/api/v1/where-used/{board}").json()["units"] == ["DV0000001"]
    stations = {s["station"] for s in client.get("/api/v1/yield").json()["stations"]}
    assert {SCR, FCT, "EMS-1-ICT"} <= stations
    with runner.locked() as site:
        built = site.collection.run_count(tool_id=ASSY)
        assert built > 60 and site.collection.held() == ()
    runner.close()

    # A restarted service carries the line on: new serials, no refused records.
    app = build(assembly_config(tmp_path), clock=clock, run_loop=False)
    steps(app, clock, 30)
    runner = app.state.runner
    assert runner.health.errors == 0, runner.health.last_error
    with runner.locked() as site:
        runs = site.collection.runs(tool_id=ASSY)
        assert len(runs) > built
        assert site.collection.unit(f"DV{built + 1:07d}")       # serials carry on
        assert not [a for a in site.alarms() if a.alarm_id.startswith("RT-")]
        assert site.collection.held() == ()
    runner.close()


def test_without_the_feed_account_the_loop_reports_it(tmp_path):
    clock = Clock()
    app = build(assembly_config(tmp_path, feed_account="nobody"), clock=clock, run_loop=False)
    with app.state.runner.locked() as site:
        commission(site)
    steps(app, clock, 5)
    health = app.state.runner.health
    assert health.errors >= 1 and "supplier feed" in health.last_error
    with app.state.runner.locked() as site:
        assert site.collection.run_count(tool_id=ASSY) == 0     # nothing stored without boards
    app.state.runner.close()

    # Fixed and restarted, the line starts and the boards arrive.
    app = build(assembly_config(tmp_path), clock=clock, run_loop=False)
    steps(app, clock, 20)
    runner = app.state.runner
    assert runner.health.errors == 0, runner.health.last_error
    with runner.locked() as site:
        assert site.collection.run_count(tool_id=ASSY) > 0 and site.collection.held() == ()
    runner.close()


def test_shipments_are_logged_and_sent_before_the_last_collection(tmp_path, caplog):
    caplog.set_level(logging.INFO, logger="mfg_service")
    clock = Clock()
    # Small shipments: one arrives every few devices.
    app = build(assembly_config(tmp_path, shipment_size=2), clock=clock, run_loop=False)
    runner = app.state.runner
    with runner.locked() as site:
        commission(site)
    steps(app, clock, 10)
    assert "board shipment SHP-00001 arrived (2 pcs): certificate board_current_ma" in caplog.text
    clock.now += timedelta(minutes=5)          # boards arrive, then the service stops
    runner.close()
    assert runner.health.errors == 0, runner.health.last_error

    app = build(assembly_config(tmp_path, shipment_size=2), clock=clock, run_loop=False)
    with app.state.runner.locked() as site:
        assert site.collection.held() == ()   # nothing waited for a board at the stop
        built = site.collection.run_count(tool_id=ASSY)
        assert site.collection.unit(f"BRD{built:07d}")
    app.state.runner.close()
