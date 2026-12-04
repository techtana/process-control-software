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

A site maps these roles to people as accounts; one person may hold several,
but the proposer and the approver of one change must differ (**enforced**).
The runtime refuses any action the person's roles do not allow, and records
the refusal (**enforced**). The default role names and permissions are in
`modules/access/src/mfg_access/control.py`; a site may supply its own
`Policy`.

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

### Default permissions

| Role (account role name) | May |
|---|---|
| Process engineer (`process_engineer`) | Draft recipes; propose and apply recipe, adjustment-limit and control-limit changes; propose procedures; release holds; open tickets |
| Equipment engineer (`equipment_engineer`) | Propose and apply anomaly-model fits; propose procedures; release holds; open and work tickets |
| Technician (`technician`) | Release holds; open and work tickets; close defects (repaired, scrapped, false call) |
| Process control engineer (`process_control_engineer`) | Propose and apply standing approvals and adjustment limits; attach controllers |
| Change approver (`change_approver`) | Approve or reject recipe, limit, model, standing-approval and procedure changes |
| Facility engineer (`facility_engineer`) | Propose procedures; open and work tickets |
| Quality engineer (`quality_engineer`) | Receive and inspect material; decide lot release; record complaints; open tickets; propose procedures |
| Operations lead (`operations_lead`) | Approve and apply procedure changes; release holds; open and work tickets |
| Administrator (`admin`) | Propose, approve and apply account changes only |
| Facility feed (`facility_feed`) | Send facility sensor readings. For a system account, not a person |
| Line feed (`line_feed`) | Send units, runs, component links, test results and defects from test stations and line systems. For a system account |

### Account changes

1. A new site starts with `site.access.bootstrap({...})`: at least two
   administrators, because nobody approves their own proposal. Keep three.
2. Every new account, role change or deactivation is a `user_access` change
   request targeting the user ID: one administrator proposes, another
   approves, then it is applied with `site.change_account` (**enforced**).
3. Nobody decides or applies a change to their own account (**enforced**).
4. When someone leaves or changes job, deactivate or change their account the
   same day. Their past actions stay attributed to them.
5. Monthly, the operations lead reviews the accounts and the recorded
   refusals (`AccessDenied` in the site's `access.jsonl`).

## Daily operations review

Once per shift, the operations lead reads the service's **Overview** screen
(or `GET /api/v1/status`), and makes sure each item has an owner:

1. Active holds, and why each tool is held.
2. Critical and warning alarms since the last review.
3. The ticket backlog (`TicketQueue.backlog()` and `ageing()`).
4. Pending change requests older than a day.
5. Records the collector is holding (`Collector.held()`), and subscriber
   errors. Either means data is not flowing as it should.
