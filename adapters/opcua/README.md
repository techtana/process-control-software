# mfg_opcua

OPC UA equipment adapter for assembly and robot stations (screwdriving,
dispensing, press-fit, test cells) in the
[production system suite](../../README.md).

**Version** 0.1.0 · needs `mfg_contracts` and `asyncua` · Python 3.11 or newer

## What it does

The station runs by itself; the adapter connects it to the site:

- **Recipe:** writes the released recipe's setpoints (and its name, if a
  program node is mapped) whenever they change.
- **Cycles:** watches a cycle counter. For each finished cycle it reads the
  serial number, OK/NOK result, fault code, cycle time and measured values,
  and reports the work order, the unit, a run naming the unit, one test result
  per measured value plus one for the cycle result, and a defect (with the
  fault code) when the cycle was not OK. Setpoints are read back from the
  station, so a value changed at the station is visible as a difference from
  the recipe.
- **Holds:** a hold placed at the site is written to the station's hold node.
  The station's own logic must stop on it.
- **Outages:** a station that cannot be reached raises one alarm at the site;
  the other stations keep running, and it reconnects on its own.

## Mapping a station

One TOML file per station; see the docstring in
[`mapping.py`](src/mfg_opcua/mapping.py) for every field. Node identifiers are
written without a namespace index; the index is looked up from the station's
namespace URI on connect. Point the service at the files:

```toml
[equipment]
kind = "opcua"
stations = ["stations/screw-01.toml", "stations/dispense-01.toml"]
```

Each station's setpoints and measured values become its master data, so its
recipes are checked against the ranges in the mapping.

## Simulated station

`mfg_opcua.sim.SimulatedStation` serves a screwdriving station over real OPC
UA in-process, for tests and demos; `sim_mapping(endpoint)` is its mapping.

## Limits

- Only the latest cycle can be read. If several cycles finish between polls,
  the ones in between are lost (`missed_cycles` counts them). Poll faster than
  the cycle time, or have the station buffer results.
- Rework attempts are counted since the adapter started.
- No security policy or user sign-in to the OPC UA server yet; use it on a
  segregated station network.
- No sensor traces (curves) yet, such as a full torque-angle curve.
