# mfg_contracts

The shared records that the production-system modules exchange. Modules talk
to each other only through these records.

**Version** 0.3.0 · record layout version 1 · standard library only ·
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
| `ControlLimits` | An approved SPC chart: center, sigma, specification limits, rules |
| `Hold` | A tool stopped until a person releases it |
| `Ticket` | Repair work on a tool or facility asset |
| `FacilityReading` | One reading from a facility sensor |
| `MaterialLot`, `CertificateValue` | A received lot of purchased material and the supplier's certificate values |
| `MaterialUse` | A run used some of a material lot (links product to supplier) |
| `QualityDisposition` | Accept, hold or reject for a material lot or a product lot, with reasons |
| `Complaint` | A customer complaint or return naming product lots |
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
audit trail. `MemoryLog` is for tests. `JsonlLog(path)` writes one JSON record
per line and forces each write to disk. It reads the file back when opened,
and stops with an error naming the line if the file is damaged. It assumes one
writing process per file.

## Tests

```bash
pytest
```

Run it in this folder for these tests only, or in the repository root for
everything.
