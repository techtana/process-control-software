# mfg_traces

Bulk-path storage for sensor traces, kept apart from the fast path. Part of
the [production system suite](../../README.md).

**Version** 0.1.0 · needs numpy

Records carry a `TraceRef` (where the samples are and their shape); the
samples live here, one `.npy` file per run, written atomically. `put` checks
the shape against the reference and refuses different samples under an
existing reference. Without a folder, traces stay in memory (for tests).

## Limits

- Local disk only; no retention policy, compression or object storage yet.
