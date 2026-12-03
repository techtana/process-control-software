# Resources and procurement

Several teams compete for one budget, a limited number of tool hours, and
material with long lead times. This playbook decides who gets what each
period, and makes sure material arrives in time.

## Each period (monthly suggested)

1. **Intake.** Teams submit requests: purpose, cost, tool hours per tool,
   material, the date it is needed, and an agreed value score. Safety,
   compliance and line-down repairs are marked mandatory.
2. **Value scores.** The resource owner and team leads agree the scores in
   one meeting, against one scale (for example expected yield or cost
   improvement per period). Scores are the only judgement in the allocation;
   keep the reasoning with each score.
3. **Allocate.** `allocate(requests, budget, tool_hours, materials,
   team_floor=...)`: mandatory first; each team's floor share; then value per
   cost. Every deferred request gets a reason.
4. **Publish** the funded and deferred lists with reasons. Deferred requests
   come back next period unless withdrawn.
5. **Overcommitment.** If mandatory work alone exceeds the budget, the
   allocation says so. Escalate; do not quietly drop mandatory work.

## Ordering material

`order_dates(funded, lead_time_days, stock)` gives, per material, the
quantity short and the latest date to order (lead time plus a safety margin).
Procurement places orders in the site's purchasing system, which remains the
record of orders, suppliers, prices and receipts.

## Buying a tool or a new material

1. Requirements and evaluation by the owning engineering team.
2. Supplier qualification with materials quality (see
   [incoming material](incoming-material.md)).
3. Procurement negotiates price, delivery, support and change-notification
   terms; engineering and quality sign off the technical and quality terms.
4. A new tool enters the master data, gets recipes through
   [recipe release](recipe-release.md), and an anomaly baseline before it runs
   product.
