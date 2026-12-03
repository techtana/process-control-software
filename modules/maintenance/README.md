# mfg_maintenance

One queue for tool and facility repair work. Part of the
[production system suite](../../README.md).

**Version** 0.1.0 · standard library and `mfg_contracts` only

It does what the line needs from tickets and leaves the rest to the site's
ticketing system, which it feeds through `TicketSink`:

- one ticket per problem: a repeated alarm on the same asset and parameter
  reuses the open ticket, and a more severe repeat raises its priority;
- priorities 1 (most urgent) to 4; backlog ordered by priority then age;
- `ageing()`: open count and oldest age per priority;
- start, then close with a required resolution, or cancel.
