# Maintenance and holds

The ticket queue is the line's view of repair work. It forwards every change
to the site's own ticketing system through a `TicketSink`; that system stays
the record for labour, parts and cost.

## Priorities

| Priority | Meaning | Start within |
|---|---|---|
| 1 | Tool held, or a facility asset out of range or silent | 1 hour |
| 2 | Warning alarm, or degraded but running | 1 shift |
| 3 | Planned work, preventive maintenance | Planned date |
| 4 | Improvements, cosmetic | When capacity allows |

Alarms open tickets automatically, one per problem: a repeat of the same
alarm on the same asset and parameter does not open another ticket, and a
more severe repeat raises the priority (**enforced**).

## Steps

Tickets are worked on the service's **Tickets** page (or the API):
anyone with `work_tickets` can start one (it is assigned to them) and close it
with a resolution; anyone with `open_ticket` can open one by hand.

1. **Triage** (operations lead, each shift): every priority 1 and 2 ticket has
   an assignee. Start it (`TicketQueue.start`).
2. **Work.** Record findings on the ticket.
3. **Close** with a resolution (**enforced**). Cancel with a reason if it was
   a false alarm.
4. **Release the hold** if there is one: a person, with a note that names the
   ticket (**enforced**: a note is required).
5. **After repair** on a tool with an anomaly model, check the next runs are
   judged healthy. A repair that changes the tool's normal behaviour (new
   part, recalibration) needs a new baseline and refit.

## Backlog health

Weekly, `TicketQueue.ageing()`: count and oldest age per priority. Priority 1
tickets older than a day and priority 2 older than a week go to the operations
review with a plan.
