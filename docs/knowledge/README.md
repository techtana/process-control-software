# Knowledge base

The ideas this project rests on, explained for someone new to manufacturing
software. The code and the design record assume you know them; these files
teach them from the beginning, say what this project found, and point to
sources.

## Reading order

1. [Traceability and yield in device assembly](traceability-and-yield.md):
   serial numbers, what went into what, and how good a line is. Start here if
   you are new to manufacturing.
2. [Statistical process control](statistical-process-control.md): telling
   ordinary variation from a real problem, with control charts.
3. [Run-to-run control](run-to-run-control.md): adjusting a process between
   units or lots so its results stay on target.
4. [Fault detection on sensor data](fault-detection.md): spotting a machine
   that behaves unusually from many sensors at once.
5. [Equipment interfaces](equipment-interfaces.md): how software talks to
   machines on a line (OPC UA, IPC-CFX, SECS/GEM).

The theory behind the offline control toolkit (noise floors, gain
identification, diagnosis) is in [`docs/architecture.md`](../architecture.md)
and [`docs/project-closure.md`](../project-closure.md).

## Glossary

| Term | Meaning |
|---|---|
| Alarm | A message that something needs attention; may hold a tool or open a ticket. |
| Attribute data | Counts and pass/fail results, as opposed to measured numbers. |
| Baseline | A period of known-good runs that a model or chart is built from. |
| Containment | Finding and holding every product that may share a problem's cause. |
| Control chart | A plot of a quantity over time with limits that mark ordinary variation. |
| Control limits | Where ordinary variation ends (usually ±3 standard deviations). Not the same as specification limits. |
| Defect | Something wrong found on a unit, with a code and a location. |
| Disturbance | Everything that moves a result that nobody set on purpose: wear, drift, temperature. |
| Feedback | Adjusting the next run from the results of earlier runs. |
| Feedforward | Adjusting a run from something measured before it, such as incoming material. |
| First-pass yield (FPY) | The share of units that pass a station on the first try. |
| Gain | How much an output moves per unit change of a setpoint. |
| Genealogy | The record of what went into each unit: parts, sub-assemblies, steps. |
| Hold | A tool stopped from processing until a person releases it. |
| Lot | A batch processed together; on a device line, usually a work order. |
| Recipe | The approved set of setpoints and settings a tool runs. |
| Rework | Fixing a failed unit and testing it again. |
| Rolled throughput yield (RTY) | The chance a unit passes every station first time; the product of the stations' FPYs. |
| Run | One unit, panel or lot processed once on one tool. |
| Serial number | A unique ID on one board, module or device. |
| Setpoint | A value the recipe tells the tool to use, such as a torque target. |
| Specification limits (LSL, USL) | The lower and upper bounds a result must meet for the customer. |
| Station | One machine or work cell on a line. |
| Trace | A sensor's readings over the course of one run. |
| Where-used | All finished units that contain a given part lot or sub-assembly. |
