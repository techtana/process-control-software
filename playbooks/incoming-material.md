# Incoming material

Chemicals, gases, substrates and parts are inputs to the process. Their
quality is managed before they reach the line.

## Qualifying a supplier or a new material

1. **Specification.** The materials quality engineer writes the
   `MaterialSpec`: each parameter's limits, which ones we measure ourselves,
   and how closely the supplier's certificate must agree with our measurement
   (`coa_tolerance`).
2. **Samples.** At least three lots, ideally from different production
   batches, measured by us in full.
3. **Line trial.** Process engineering runs the material on the line under a
   draft recipe or an experiment, with yield and SPC results compared to the
   current material.
4. **Agreement.** Specification, certificate content, change-notification
   terms (the supplier must tell us before changing process, site or
   sub-supplier), and the sampling plan go into the supply agreement.
   Procurement negotiates; quality signs off.

## Every received lot

1. Record the lot and the supplier's certificate values
   (`POST /api/v1/quality/material-lots`).
2. Measure what the spec requires. Sample size for attribute checks:
   `zero_acceptance_sample_size(defect_rate, confidence)`.
3. Send our measurements with the specification
   (`POST /api/v1/quality/material-lots/{id}/inspect`); the decision (accept,
   hold or reject, with reasons) is recorded.
   - Reject: return to the supplier, raise a supplier corrective action.
   - Hold: resolve (re-measure, ask the supplier) before use.
4. Runs record which material lot they used (`MaterialUse`), so any product
   lot can be traced to its suppliers and back.

## Supplier review

Quarterly, `supplier_scorecard(...)` per supplier: acceptance rate and the
average gap between certificate and our measurement per parameter. A
consistent gap, even inside specification, means their measurement or ours is
off. Raise it with the supplier before it becomes a reject. The scorecard
feeds procurement's negotiation and the decision to dual-source.
