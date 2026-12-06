# Traceability and yield in device assembly

## What this is and why the project needs it

A consumer-device line turns parts into finished phones, earbuds or
controllers. Two questions run through everything on such a line: *what went
into this device, and what happened to it?* (traceability) and *how many
devices come out right?* (yield). The suite records the first so a field
failure can be traced back to its cause, and measures the second so a
worsening station is noticed early.

## The ideas, built up from zero

**Serial numbers.** Think of a parcel with a tracking number. Each device,
and usually each circuit board inside it, gets a unique serial number,
printed or laser-marked as a code a scanner can read. Every station that
handles the unit scans it, so each test result and each defect can be tied
to exactly one unit. A batch of units built together for one order is a
*work order*; in this project that is the `Lot` record, and each serialized
item is a `Unit`.

**Genealogy: what went into what.** A device is built from parts (chips,
screws, batteries) and from sub-assemblies (a main board, a camera module).
Parts usually arrive on reels or trays with a *lot number* from the supplier;
sub-assemblies have their own serial numbers. Each time something goes into a
unit, the line records it: "reel R-7 placed at position U12 on board B-1",
"board B-1 built into phone P-1". In this project each such fact is an
`Assembly` record. Chained together they form the unit's *genealogy*, like a
family tree read downwards.

Genealogy pays off in two directions:

- **Down from a device:** a customer returns phone P-1. Its genealogy shows
  every part lot and sub-assembly in it, and every station and recipe it went
  through.
- **Up from a part ("where-used"):** a supplier warns that reel R-7 had bad
  capacitors. Where-used follows the links upwards, through boards into
  devices, and lists every finished device that contains that reel. That list
  is what you *contain*: hold in the warehouse, or warn customers about.

**Tests and attempts.** A test station checks one thing (does it boot, is the
battery voltage within limits) and says pass or fail, often with a measured
value and the limits it was judged against. A failed unit may be reworked
(fixed) and tested again. The second try is a new *attempt*; keeping attempts
apart is what lets you tell "passed first time" from "passed eventually".

**Defects.** An inspection or test finds something wrong: a solder bridge, a
missing screw, a scratch. A defect record has a code (what kind) and a
location (where on the unit). Later someone closes it: repaired, scrapped, or
a *false call* (the inspection was wrong).

**Yield.** Yield answers "how many come out right?" in several ways:

- **First-pass yield (FPY)** of a station is the share of units that pass it
  on the first attempt. If 1,000 phones reach the functional test and 960
  pass first time, FPY is 960 / 1,000 = 96 %.
- **Final yield** counts units that eventually passed, after rework. If 30 of
  the 40 failures pass after rework, final yield is 990 / 1,000 = 99 %. The
  gap between the two (3 percentage points here) is the rework load.
- **Rolled throughput yield (RTY)** is the chance a unit goes through every
  station without a failure. It is the product of the stations' FPYs:
  RTY = FPY₁ × FPY₂ × … × FPYₙ. With three stations at 98 %, 96 % and 99 %,
  RTY = 0.98 × 0.96 × 0.99 ≈ 0.93, so 7 units in 100 need at least one fix.
  RTY is lower than any single station's yield, which is why small losses at
  many stations add up.
- **Defects per unit (DPU)** is defects found divided by units inspected. A
  unit can carry several defects, so DPU can exceed 1.
- A **Pareto** of defect codes sorts them by count, largest first. Usually a
  few codes make up most defects, and those are where to start.

**Boards from a contract manufacturer.** This project's owner buys circuit
boards from an electronics manufacturing service (EMS). The EMS knows each
board's serial number, which component lots were placed on it, and its test
results. Getting that data with the boards, and loading it as units,
assembly links and test results, extends genealogy below your own factory.
Without it, a field failure stops being traceable at the board.

## Rules of thumb and typical numbers

- FPY and RTY targets depend on the product and the station; the project has
  no recorded target values (source not recorded). Watch the trend more than
  the level.
- Always record attempts separately. Without them, rework hides inside
  final yield and FPY cannot be computed.
- Leave false calls out of DPU and Pareto by default; they say something
  about the inspection, not the product. The suite does this.

## Common misconceptions and edge cases

- **"Final yield is good, so the line is good."** A station that fails 10 %
  and fixes almost all of them has a fine final yield and a costly rework
  loop. Look at FPY.
- **Lots are not enough.** Knowing "work order 17 had a problem" forces you
  to contain the whole order. Serial-level genealogy can narrow containment
  to the units that really share the cause.
- **A unit seen by many stations is still one unit.** Each station may report
  the serial; the first record stands and later repeats are duplicates.
- **Where-used must go through sub-assemblies.** A reel goes into boards, and
  boards go into devices. Stopping at the boards misses the devices.

## How the project uses it

- Records: `Unit`, `Assembly`, `TestResult`, `Defect`, `UnitRun` in
  `contracts/src/mfg_contracts/discrete.py`.
- Collection answers unit history and where-used:
  `modules/collection/src/mfg_collection/collector.py` (`unit_history`,
  `where_used`).
- Yield and Pareto: `modules/quality/src/mfg_quality/yields.py`.
- The service exposes `GET /api/v1/units/{serial}`,
  `GET /api/v1/where-used/{part}` and `GET /api/v1/yield`; test stations send
  records to `POST /api/v1/line/records`.
- Decisions: [DECISIONS.md](../design/DECISIONS.md), 2026-12-03 and
  2026-12-04 entries.

## What we found

- 2026-12-03: the data model was tested with boards built into phones, a reel
  placed on several boards, a failed test reworked to a pass, and a defect
  repaired. Where-used through sub-assemblies and attempt counting work on
  both the in-memory and SQLite stores.
- 2026-12-05: a simulated eight-hour day on the four-station phone line
  (PR #15). Tracing a field return by serial reached the faulty component
  reel; where-used from that reel covered every faulty device that shipped,
  plus some good ones (rework does not unlink a replaced part, so the list
  errs on the side of too many). A worn test fixture showed up as a rise in
  the `boot` fail share, which held the tester and opened a ticket. Lot
  release rejected the work order built with the wrong firmware, and
  incoming inspection held the shipment whose certificate was off. Data:
  `runtime/tests/test_assembly_site.py`.
- No real line data has been loaded yet.

## Open questions

- Which data the EMS supplier can send with each board, and in what format.
- Yield targets per station.

## Sources and further reading

- The definitions of FPY, RTY and DPU used here are standard
  quality-engineering usage; no single source recorded.
- IPC, *IPC-2591 Connected Factory Exchange (CFX)*: the electronics-assembly
  data standard, whose messages include units, materials and test results.
  https://www.electronics.org/ipc-2591-connected-factory-exchange-cfx
