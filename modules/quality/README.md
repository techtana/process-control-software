# mfg_quality

Material and product quality. Part of the
[production system suite](../../README.md).

**Version** 0.1.0 · standard library and `mfg_contracts` only

## Incoming material

- `inspect_material`: accept, hold or reject a received material lot against
  its specification, using the supplier's certificate, our measurements and
  their agreement.
- `supplier_scorecard`: per supplier, lot outcomes and the average gap
  between certificate and our measurement per parameter.
- `zero_acceptance_sample_size`: units to inspect for a defect-rate and
  confidence target.

## Outgoing product and complaints

- `release_lot`: a product lot ships only if final measurements are in
  specification, no critical alarm hit its runs, and none ran on a held tool.
- `Genealogy`: from stored records, what touched a lot (runs, tools, recipe
  versions, adjustments and their changes, alarms, material lots, suppliers),
  and which lots used a material lot or ran on a tool in a time window.
- `investigate`: for a complaint, what the complained lots share, and for
  each shared material lot the full list of lots to contain.

See the [incoming](../../playbooks/incoming-material.md) and
[outgoing](../../playbooks/outgoing-quality-and-complaints.md) playbooks.

## Limits

No sampling-plan tables beyond zero-acceptance, no 8D workflow tracking, no
supplier corrective-action records yet.
