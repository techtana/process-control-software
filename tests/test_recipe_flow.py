"""End to end: change management, recipe management and the simulated line.

This is step 1 of the scope plan: a recipe can be released, sent to a tool and
rolled back, and every setting a tool ran can be traced to an applied change.
The modules do not know each other; this test plays the part of the service
that will later sit between them.
"""

from datetime import timedelta

import numpy as np
import pytest

from mfg_change import STANDING_KIND, ChangeLog, standing_target
from mfg_contracts import ChangeStatus, JsonlLog, RecipeAdjustment
from mfg_recipe import ADJUSTMENT_KIND, LIMITS_KIND, RECIPE_KIND, RecipeError, RecipeManager
from mfg_sim import EPOCH, build_line

RECIPE = "PROC-A"


class Clock:
    def __init__(self):
        self.now = EPOCH - timedelta(days=1)

    def __call__(self):
        self.now += timedelta(seconds=1)
        return self.now


class Site:
    """The simulated line with change and recipe management in front of it."""

    def __init__(self, folder, **line_kwargs):
        self.folder = folder
        self.setup = build_line(**line_kwargs)
        self.tool_id = self.setup.tool.tool_id
        self.clock = Clock()
        self.open()

    def open(self):
        """(Re)start both modules from their files, as after a restart."""
        self.changes = ChangeLog(JsonlLog(self.folder / "changes.jsonl"), clock=self.clock)
        self.recipes = RecipeManager(JsonlLog(self.folder / "recipes.jsonl"),
                                     [self.setup.tool], clock=self.clock)

    def approved(self, kind, target, summary):
        c = self.changes.propose(target_kind=kind, target_id=target, summary=summary,
                                 proposed_by="engineer-1")
        return self.changes.approve(c.change_id, by="approver-1")

    def release(self, version):
        c = self.approved(RECIPE_KIND, f"{RECIPE}@{version}", f"Release {RECIPE} v{version}")
        self.recipes.release(RECIPE, version, c)
        return self.changes.mark_applied(c.change_id)

    def run_lot(self):
        d = self.recipes.dispatch(self.tool_id, RECIPE)
        step = self.setup.line.run_lot(d.recipe, adjustment=d.adjustment)
        assert step.run.setpoints_recommended == d.setpoints
        return step

    def adjust(self, adj_id, offsets):
        """What process control does after a run: one automatic change, one adjustment."""
        current = self.recipes.released(RECIPE)
        c = self.changes.propose_automatic(
            target_kind=ADJUSTMENT_KIND, target_id=adj_id,
            summary="Feedback adjustment within approved limits", source="control")
        adj = RecipeAdjustment(
            adjustment_id=adj_id, recipe_id=RECIPE, recipe_version=current.version,
            tool_id=self.tool_id, offsets=offsets, source="control",
            created_at=self.clock(), change_id=c.change_id)
        self.recipes.adjust(adj, c)
        self.changes.mark_applied(c.change_id)


@pytest.fixture
def site(tmp_path):
    s = Site(tmp_path, seed=21, drift_std=0.1, noise_level=0.05)
    plant = s.setup.plant
    s.recipes.create_draft(recipe_id=RECIPE, tool_type=s.setup.tool.tool_type,
                           setpoints=dict(zip(plant.setpoints, plant.baseline.tolist())),
                           created_by="engineer-1",
                           collection=s.setup.recipe.collection)
    return s


def test_a_recipe_is_released_sent_changed_and_rolled_back(site):
    plant = site.setup.plant
    knob = plant.setpoints[0]
    base = float(plant.baseline[0])

    with pytest.raises(RecipeError, match="no released version"):
        site.run_lot()                       # a draft never reaches the tool
    assert site.setup.line.tool.runs_processed == 0

    site.release(1)
    first = site.run_lot().run
    assert (first.recipe_id, first.recipe_version, first.adjustment_id) == (RECIPE, 1, None)
    assert first.setpoints_used[knob] == pytest.approx(base)

    v1 = site.recipes.get(RECIPE, 1)
    site.recipes.create_draft(
        recipe_id=RECIPE, tool_type=v1.tool_type, created_by="engineer-1",
        setpoints={**v1.setpoints, knob: base + 1.0}, collection=v1.collection)
    release_v2 = site.release(2)
    second = site.run_lot().run
    assert second.recipe_version == 2
    assert second.setpoints_used[knob] == pytest.approx(base + 1.0)

    c = site.approved(RECIPE_KIND, f"{RECIPE}@1", "Roll back to v1: v2 shifted the output")
    site.recipes.rollback(RECIPE, c)
    site.changes.mark_applied(c.change_id)
    site.changes.mark_rolled_back(release_v2.change_id, note="v2 shifted the output")
    third = site.run_lot().run
    assert third.recipe_version == 1
    assert third.setpoints_used[knob] == pytest.approx(base)

    assert site.changes.get(release_v2.change_id).status is ChangeStatus.ROLLED_BACK
    assert site.changes.pending() == ()


def test_automatic_adjustments_need_a_standing_approval_and_stay_inside_limits(site):
    knob = site.setup.plant.setpoints[0]
    site.release(1)
    with pytest.raises(Exception, match="no standing approval"):
        site.adjust("ADJ-000000", {knob: 0.1})

    standing = site.approved(STANDING_KIND, standing_target(ADJUSTMENT_KIND, "control"),
                             "Let process control adjust PROC-A within limits")
    site.changes.mark_applied(standing.change_id)
    with pytest.raises(RecipeError, match="no approved adjustment limits"):
        site.adjust("ADJ-000001", {knob: 0.1})

    limits = site.approved(LIMITS_KIND, RECIPE, "Allow 0.5 on the first setpoint")
    site.recipes.set_limits(RECIPE, {knob: 0.5}, limits)
    site.changes.mark_applied(limits.change_id)

    site.adjust("ADJ-000002", {knob: 0.4})
    assert site.run_lot().run.adjustment_id == "ADJ-000002"
    with pytest.raises(RecipeError, match="exceeds the approved limits"):
        site.adjust("ADJ-000003", {knob: 0.6})
    run = site.run_lot().run
    assert run.adjustment_id == "ADJ-000002", "the line keeps its last good adjustment"

    site.changes.mark_rolled_back(standing.change_id, note="controller under review")
    with pytest.raises(Exception, match="no standing approval"):
        site.adjust("ADJ-000004", {knob: 0.1})


def test_closed_loop_through_both_modules_survives_a_restart_and_is_fully_traceable(site):
    plant = site.setup.plant
    names, target = plant.setpoints, plant.nominal
    site.release(1)
    standing = site.approved(STANDING_KIND, standing_target(ADJUSTMENT_KIND, "control"),
                             "Let process control adjust PROC-A within limits")
    site.changes.mark_applied(standing.change_id)
    limits = site.approved(LIMITS_KIND, RECIPE, "Allow 4.0 on every setpoint")
    site.recipes.set_limits(RECIPE, {n: 4.0 for n in names}, limits)
    site.changes.mark_applied(limits.change_id)

    gain_pinv = np.linalg.pinv(plant.gain)
    est = np.zeros(len(plant.outputs))
    recipe = site.recipes.released(RECIPE)
    steps = []
    for i in range(200):
        if i == 100:
            site.open()                      # restart both modules mid-production
        site.adjust(f"ADJ-{i:06d}", dict(zip(names, (-gain_pinv @ est).tolist())))
        step = site.run_lot()
        steps.append(step)
        y = np.array([next(m.mean for m in step.measurements if m.parameter == o)
                      for o in plant.outputs])
        offset = np.array([step.run.setpoints_used[k] - recipe.setpoints[k] for k in names])
        est = 0.6 * est + 0.4 * (y - target - plant.gain @ offset)

    # control did its job
    reference = build_line(seed=21, drift_std=0.1, noise_level=0.05)
    open_loop = [reference.line.run_lot(reference.recipe) for _ in range(200)]

    def mse(run_steps):
        y = np.array([[s.true_outputs[o] for o in plant.outputs] for s in run_steps])
        return float(np.mean((y - target) ** 2))

    assert mse(steps) < 0.5 * mse(open_loop)

    # every run names an adjustment, and every adjustment an applied automatic change
    site.open()
    by_target = {c.target_id: c for c in site.changes.all()}
    for i, step in enumerate(steps):
        assert step.run.adjustment_id == f"ADJ-{i:06d}"
        change = by_target[step.run.adjustment_id]
        assert change.status is ChangeStatus.APPLIED and change.automatic
        assert standing.change_id in change.decision_note
    assert len(site.changes.all()) == 3 + 200
    assert site.recipes.dispatch(site.tool_id, RECIPE).adjustment.adjustment_id == "ADJ-000199"
