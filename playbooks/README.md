# Playbooks

How people and the software work together to run the line. The software
enforces some of these rules (noted as **enforced**); the rest are for people
to follow. Each playbook says who does what, in what order, and what record
proves it was done.

| Playbook | When |
|---|---|
| [Change management](change-management.md) | Any change to a recipe, limit, model, controller or procedure |
| [Recipe release and rollback](recipe-release.md) | A new or changed recipe goes to the line |
| [Controller commissioning](controller-commissioning.md) | Turning automatic feedback control on or off for a tool |
| [Alarm response](alarm-response.md) | SPC, anomaly, control or facility alarm |
| [Maintenance and holds](maintenance.md) | A ticket is opened or a tool is on hold |
| [Facility monitoring and safety](facility-safety.md) | What this software does and does not do for safety |
| [Incoming material](incoming-material.md) | New supplier, new material, every received lot |
| [Outgoing quality and complaints](outgoing-quality-and-complaints.md) | Shipping a lot; a customer complaint or return |
| [Resources and procurement](resources-and-procurement.md) | Teams ask for budget, tool time or material |

## Roles

A site maps these roles to people; one person may hold several, but the
proposer and the approver of one change must differ (**enforced**).

| Role | Owns |
|---|---|
| Process engineer | Recipes, experiments, control limits, controller tuning |
| Equipment engineer / technician | Tools, anomaly models, repairs, hold releases after repair |
| Change approver | Deciding change requests in their area |
| Process control engineer | Controllers, standing approvals, adjustment limits |
| Quality engineer (materials) | Supplier qualification, incoming inspection, supplier scorecards |
| Quality engineer (product) | Lot release, complaints, corrective actions |
| Facility engineer | Facility assets, their monitoring limits, facility tickets |
| Operations lead | Daily review of holds, alarms, tickets and pending changes |
| Resource owner | Budget, tool-time and material allocation each period |

## Daily operations review

Once per shift, the operations lead reads `Site.status()` and the lists behind
it, and makes sure each item has an owner:

1. Active holds, and why each tool is held.
2. Critical and warning alarms since the last review.
3. The ticket backlog (`TicketQueue.backlog()` and `ageing()`).
4. Pending change requests older than a day.
5. Records the collector is holding (`Collector.held()`), and subscriber
   errors. Either means data is not flowing as it should.
