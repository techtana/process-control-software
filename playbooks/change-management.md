# Change management

Every change to what the line does is a change request in the change log:
proposed, decided, applied, and if needed rolled back. The log is the record
auditors and investigators read.

## What needs a change request

| Change | `target_kind` | `target_id` | Enforced |
|---|---|---|---|
| Release, roll back or retire a recipe version | `recipe` | `<recipe>@<version>` | yes |
| Adjustment limits for a recipe | `adjustment_limits` | `<recipe>` | yes |
| One automatic adjustment | `adjustment` | `<adjustment id>` | yes (created by the runtime) |
| Allow a system to adjust automatically | `standing_approval` | `adjustment:control` | yes |
| SPC control limits | `control_limits` | `<chart id>` | yes |
| Anomaly model fit | `fdc_model` | `<tool>|<recipe>|<baseline runs>` | yes |
| Facility alarm limits, master data, playbooks | `procedure` (suggested) | document or asset | no — by procedure |

## Steps

1. **Propose.** State what changes, why, the evidence (experiment, data,
   ticket) and how to undo it. One change per request.
2. **Review.** The approver checks the evidence and the risk. A different
   person from the proposer (**enforced**).
3. **Decide.** Approve, or reject with a reason (**enforced**).
4. **Apply.** The runtime carries it out and marks it applied (**enforced**: a
   change is looked up by ID, must be approved and is used once).
5. **Verify.** The proposer checks the effect on the line within the agreed
   period, and records the outcome on the ticket or experiment.
6. **Roll back if needed.** Undoing is its own change request; the original is
   marked rolled back with a reason (**enforced**).

## Emergency changes

When waiting would harm people, product or equipment:

1. Put the tool on hold first. A hold needs no change request.
2. Propose and approve the change at once, by phone if needed, and record who
   approved it and when in the decision note.
3. Review it formally within one working day.

There is no way to skip the change log for a recipe or limit change. That is
deliberate.
