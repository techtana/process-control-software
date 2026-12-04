# Equipment interfaces

## What this is and why the project needs it

Software can only control and watch a line if it can talk to the machines.
Each industry has settled on its own ways of doing that. This file explains
the three that came up for this project, why the owner's line uses OPC UA,
and what a station has to offer for the suite's adapter to work.

## The ideas, built up from zero

**Host and equipment.** In every case there is a *host* (the factory
software, here the suite's site service) and *equipment* (a machine and the
computer or PLC that runs it). The host needs to do three things: tell the
machine what to run (recipe and setpoints), learn what happened (cycles,
results, measurements, faults), and sometimes stop it (holds). The standards
differ in how much of that they fix in advance.

**SECS/GEM (wafer fabs).** A family of SEMI standards (E5 message format,
E30 equipment behaviour, E37 transport over TCP/IP). It fixes a whole
conversation: the host can upload and download recipes, receives standard
"collection events" when processing starts and ends, and sends remote
commands. Nearly every semiconductor fab tool speaks it. The owner's line is
not a wafer fab, so it does not apply.

**IPC-CFX (electronics assembly).** IPC-2591, Connected Factory Exchange, is
the standard for printed-circuit-board assembly lines: paste printers, paste
inspection, placement, reflow ovens, optical inspection and test. Machines
publish JSON messages over AMQP 1.0 (a message-queue protocol) to the host
and to each other: units processed, inspected and tested, faults, materials
loaded, recipes activated. A companion standard, IPC-HERMES-9852, handles
board hand-over from machine to machine. Version 2.0 was published in
February 2025. The owner buys boards from an electronics manufacturing
service, so there is no in-house SMT line and CFX is not needed.

**OPC UA (machines and robots).** OPC Unified Architecture is a
cross-industry standard built into many PLCs and robot controllers. A server
on the machine publishes a tree of *nodes* (variables you can read or write,
and methods you can call). Each node has an identifier and belongs to a
*namespace*, named by a URI. The base standard says how to browse and read
the tree, not what the nodes mean; *companion specifications* add meaning for
a kind of machine, such as OPC 40010 for robots and OPC 40001 for machinery
in general. In practice each station still needs a mapping from its nodes to
the host's ideas of a cycle, a serial number and a result.

**Why a mapping file.** The suite's OPC UA adapter reads one TOML file per
station that names the nodes for: a cycle counter that goes up by one per
finished cycle, the serial number of the unit just processed, the OK/NOK
result, a fault code, measured values with their limits, writable setpoints
with their allowed range, and optionally a hold flag and a program name.
Node identifiers are written without the namespace *index*, because servers
may renumber namespaces on restart; the adapter looks the index up from the
namespace URI when it connects.

**Counter, not subscription.** OPC UA can push changes to subscribers. The
adapter instead polls the cycle counter: if the counter moved by more than
one since the last poll, it knows cycles were missed and counts them, rather
than losing them silently. The cost is that only the latest cycle's values
can be read, so the poll must be faster than the cycle time, or the station
must buffer results.

**Test stations without either.** Many functional and RF test stations
write result files or a database instead. They are connected through the
suite's line feed, which accepts shared records over HTTPS.

## Rules of thumb and typical numbers

- Poll faster than the shortest cycle time (`loop.tick_seconds`).
- Keep OPC UA stations on a separate station network; the adapter does not
  yet use OPC UA security policies.
- Ask the machine builder for the node list and the namespace URI before
  writing a mapping.

## Common misconceptions and edge cases

- **"It speaks OPC UA" is not enough.** Two OPC UA machines can expose
  entirely different trees; the mapping is per station.
- **A hold bit only works if the machine honours it.** The adapter writes
  the flag; the station's own logic must stop on it.
- **Namespace indexes change.** Never hard-code `ns=2`.

## How the project uses it

- Adapter: `adapters/opcua/src/mfg_opcua/` (`mapping.py`, `station.py`), with
  a simulated screwdriving station (`sim.py`). See its
  [README](../../adapters/opcua/README.md).
- The runtime pushes recipes and holds to stations and collects their cycles
  (`runtime/src/mfg_runtime/site.py`, `process_next` and `tick`).
- Service configuration: `equipment.kind = "opcua"` with station mapping
  files ([operations manual](../manuals/operations.md)).
- Decisions: [DECISIONS.md](../design/DECISIONS.md), 2026-12-04.

## What we found

- 2026-12-04: the adapter, tested against the simulated station over real
  OPC UA, turned cycles into units, runs, test results and defects that
  collection accepted; a site hold stopped the station; an unreachable
  station raised one alarm without stopping the others.
- A client left connected kept the test process from exiting; clients are now
  always disconnected.
- No real PLC has been connected yet.

## Open questions

- The node lists of the owner's actual stations.
- Whether any station needs OPC UA security (certificates, user sign-in).

## Sources and further reading

- IPC, *IPC-2591 Connected Factory Exchange (CFX)*.
  https://www.electronics.org/ipc-2591-connected-factory-exchange-cfx
- OPC Foundation, "VDMA releases OPC UA Companion Specifications for
  Robotics and Machine Vision", 2018.
  https://opcfoundation.org/news/press-releases/vdma-releases-opc-ua-companion-specifications-robotics-machine-vision/
- umati, "Connecting the world of machinery" (OPC UA for machinery).
  https://umati.org/wp-content/uploads/umati_Folder_web.pdf
- SEMI E5, E30 and E37 (SECS/GEM), from SEMI; not read for this project.
