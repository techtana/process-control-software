# mfg_recipe

Recipe management for the [production system suite](../../README.md). It is
the single source of truth for what is sent to a tool.

**Version** 0.1.0 · needs `mfg_contracts` · Python 3.10 or newer · a library,
with no service, tool adapter or user interface yet

## What it does

- Keeps every version of every recipe: setpoints, load and unload context,
  and which sensors to collect.
- Checks each recipe against the tool master data: the setpoints must be the
  tool's setpoints, inside their ranges, and the sensors must exist.
- Knows which one version of a recipe is released. Releasing another retires
  it. Rolling back restores the release before.
- Holds the current adjustment for each tool, and refuses any adjustment
  beyond limits a person approved or outside the tool's range.
- Answers one question for the equipment side: what should this tool run now
  (`dispatch`).
- Keeps every state of every record. Nothing is edited or removed.

## Every write needs an approved change request

| Action | `target_kind` | `target_id` |
|---|---|---|
| Release or roll back a version | `recipe` | `<recipe_id>@<version>` of the version that becomes active |
| Retire the released version | `recipe` | `<recipe_id>@<version>` of the version retired |
| Set adjustment limits | `adjustment_limits` | `<recipe_id>` |
| Apply an adjustment | `adjustment` | `<adjustment_id>` |

The change request must be approved, must name exactly that target, and can
be used once. Creating a draft needs none, because a draft cannot run.

## Use

```python
from mfg_contracts import JsonlLog
from mfg_recipe import RecipeManager

recipes = RecipeManager(JsonlLog("data/recipes.jsonl"), tools=[etcher_1, etcher_2])

recipes.create_draft(recipe_id="ETCH-A", tool_type="etcher",
                     setpoints={"power": 300, "pressure": 10},
                     created_by="engineer-1", collection=("rf_forward",))
recipes.release("ETCH-A", 1, approved_change)       # from change management

d = recipes.dispatch("ETCH-01", "ETCH-A")
d.recipe, d.adjustment, d.setpoints                 # what the tool should run now
```

Adjustments, as process control will send them:

```python
recipes.set_limits("ETCH-A", {"power": 20}, approved_limits_change)
recipes.adjust(adjustment, approved_adjustment_change)   # replaces the previous one
```

An adjustment holds offsets from the recipe, not from the previous
adjustment, so offsets do not add up. It belongs to one recipe version: when
another version is released it stops applying.

## Limits

- It does not talk to a tool. `dispatch` says what should run; a tool adapter
  that carries it to real equipment is not built.
- It trusts the change request it is handed. It does not ask change
  management whether the request is genuine; the service that will sit
  between the two modules must do that.
- One released version per recipe for all tools of that type. Per-tool
  recipe versions and per-product recipes are not supported.
- Adjustment limits apply to a recipe across its versions.
- One writing process per log file.

## Tests

```bash
pytest
```
