# mfg_contracts

The shared records that the production-system modules exchange. Modules talk
to each other only through these records.

**Version** 0.7.0 · record layout version 1 · standard library only ·
Python 3.10 or newer

## The records

| Record | What it says |
|---|---|
| `ToolDef`, `ParameterDef` | Master data: a tool and the setpoints, sensors and measurements it exposes, with units and allowed ranges |
| `Lot` | A unit of material that moves through the line together |
| `RecipeVersion` | One immutable version of a recipe: setpoints, load and unload context, and which sensors to collect |
| `RecipeAdjustment` | Offsets on top of a recipe version for one tool. This is how process control acts on the line |
| `AdjustmentLimits` | How far adjustments may move each setpoint of a recipe, as approved by a person |
| `Run` | One lot processed once on one tool, with the setpoints that were asked for and the setpoints that were applied |
| `Measurement` | One measured parameter on one lot, with one value per site |
| `TraceRef` | A pointer to the sensor traces of one run (the samples stay in bulk storage) |
| `Alarm` | Something a detection module wants acted on |
| `ChangeRequest` | The proposal, decision and application of one change |
| `ControlLimits` | An approved SPC chart: what it follows (`source`: measurement, station test value or test fail share per `window_minutes`), center, sigma, specification limits, rules |
| `Hold` | A tool stopped until a person releases it |
| `Ticket` | Repair work on a tool or facility asset |
| `FacilityReading` | One reading from a facility sensor |
| `MaterialLot`, `CertificateValue` | A received lot of purchased material and the supplier's certificate values |
| `MaterialUse` | A run used some of a material lot (links product to supplier) |
| `QualityDisposition` | Accept, hold or reject for a material lot or a product lot, with reasons |
| `Complaint` | A customer complaint or return naming product lots |
| `Unit` | A serialized board, sub-assembly or device, in a work order (lot) and optionally a panel |
| `Assembly` | A component lot or serialized sub-assembly went into a unit, at a position (e.g. `U12`) |
| `TestResult` | One test step on one unit: pass or fail, value and limits, attempt number |
| `Defect` | A defect found on a unit (code, location); closing it (repaired, scrapped, false call) is a new copy |
| `UnitRun` | A unit went through a run (written by collection from `Run.unit_ids`) |
| `UserAccount` | One version of a person's account: display name, roles, active, and the change that made it |
| `AccessDenied` | An action refused for lack of permission: who, what, on what, why |

## Rules the records enforce

- Records are immutable and check themselves when created. A bad value raises
  `ContractError` at once.
- A recipe that is released or retired must name a change request. An
  adjustment must always name one.
- Timestamps must carry a timezone and are stored in UTC. A timestamp without
  one is refused, never guessed.
- Numbers must be finite. A measurement that was not taken is not recorded;
  there is no "missing" placeholder.
- A run keeps both the recommended and the used setpoints, for the same
  parameters.

## Use

```python
from mfg_contracts import Lot, record_from_dict
from datetime import datetime, timezone

lot = Lot(lot_id="LOT-1", product_id="P1", created_at=datetime.now(timezone.utc))
payload = lot.to_dict()             # plain dict, safe for json.dumps
same = record_from_dict(payload)    # works for any record type
```

`from_dict` refuses unknown fields and any layout version other than its own.

## Record logs

Modules keep their state as an append-only log of records, which is also the
audit trail. Every log answers the same lookups, so a module never loads a
whole log:

| Lookup | Returns |
|---|---|
| `find(Type, **keys)` | records of a type matching index fields, oldest first (`newest_first`, `limit`) |
| `latest(Type, **keys)` | the most recent match |
| `count(Type, **keys)` | how many match |
| `current(Type, **keys)` | the latest copy of each record (by its first index field), filtered on that copy |
| `distinct(Type)` | how many different records |

Keys must be index fields (`INDEX` lists them per record type), so every
lookup is indexed in the database.

| Store | Use |
|---|---|
| `SqliteStore(path).log(name)` | A real site: one database file, many named logs, indexed lookups, durable writes, online `backup()` |
| `JsonlLog(path)` | Small sites and migration: one JSON line per record, read whole on open |
| `MemoryLog()` | Tests |

All assume one writing process.

## Tests

```bash
pytest
```

Run it in this folder for these tests only, or in the repository root for
everything.
