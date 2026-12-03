# mfg_resources

Share a budget, tool hours and material across teams' requests, and time
material orders. Part of the [production system suite](../../README.md).

**Version** 0.1.0 · standard library only

- `allocate(requests, budget, tool_hours, materials, team_floor=0.1)`:
  mandatory requests first; then each team's floor share of what is left;
  then highest value per cost. Each deferred request gets a reason; mandatory
  work that does not fit is funded and reported as overcommitted.
- `order_dates(requests, lead_time_days, stock)`: per material, the shortfall
  and the latest date to order.

Purchasing, inventory and supplier records stay in the site's ERP. See the
[resources playbook](../../playbooks/resources-and-procurement.md).
