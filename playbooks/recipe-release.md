# Recipe release and rollback

## New or changed recipe

1. **Draft.** The process engineer creates a draft version. Recipe management
   checks it against the tool master data: every setpoint present, inside its
   range, sensors that exist (**enforced**). A draft can never run
   (**enforced**).
2. **Evidence.** Attach the experiment or analysis behind the change (see the
   workbench `process-experiment` skill). For a new recipe, at least a
   qualification run set on one tool with results inside specification.
3. **Change request.** `recipe` / `<recipe>@<version>`. The approver checks
   the evidence and the difference from the released version.
4. **Release.** `Site.release_recipe(recipe, version, change_id)`. The old
   version is retired under the same change (**enforced**). Controllers on
   that recipe move their estimate to the new version automatically.
5. **First lots.** Watch the first five lots on each tool: SPC charts, anomaly
   alarms, and whether the controller is pushing against its limits
   (`Recommendation.at_limit`).
6. **Anomaly model.** If the new version moves setpoints outside the anomaly
   baseline, the anomaly module reports runs as "not judged", and warns when a
   quarter of recent runs are. Refit from recent healthy runs: get the change
   target from `GET /api/v1/fdc/{tool}/{recipe}/refit-target?runs=100`,
   propose and approve an `fdc_model` change with it, then
   `POST /api/v1/fdc/{tool}/{recipe}/refit`.

## Rollback

When a released version harms results:

1. Hold affected tools if product is at risk.
2. Change request `recipe` / `<recipe>@<previous version>` with the reason.
3. `Site.rollback_recipe(recipe, change_id)` restores the previous release.
   The last adjustment made for that version comes back with it.
4. Mark the original release change rolled back with the reason.
5. Open a ticket or investigation for the cause, and list the lots run on the
   bad version (`Genealogy.lots_run_on`) for quality review.
