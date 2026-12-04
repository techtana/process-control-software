# Outgoing quality and complaints

## Releasing a lot to ship

On the service's **Quality** page, look the lot up and choose **Decide
release**; it judges the lot against the specification limits of the
approved SPC charts. Without such charts, decide through the API with the
specifications (`POST /api/v1/quality/lots/{lot}/release`). Every decision is
recorded, with who made it.

`release_lot(...)` decides from the records:

- **Reject** if a final measurement is out of specification.
- **Hold** if a required final measurement is missing, a critical alarm was
  raised on any of the lot's runs, or a run happened while its tool was on
  hold.
- **Accept** otherwise.

The product quality engineer reviews every hold and records the outcome as a
new disposition with reasons. A held lot that is shipped after review keeps
both dispositions, so the decision is traceable.

Before shipment, the final quality walk: sample the shipment against the
customer's outgoing inspection plan, check labels and documents, and confirm
the lot list matches the dispositions.

## A complaint or return

1. **Record** it on the **Quality** page with the lot IDs the customer
   gives. The complaint's page is the first-pass investigation below.
2. **First pass, same day.** `investigate(complaint, Genealogy(site records))`
   lists, for the complained lots, what they share: material lots, suppliers,
   recipe versions and tools. A factor shared by every lot is a lead, not a
   cause.
3. **Contain.** For each shared material lot the report lists every other
   product lot that used it. Quality decides whether to hold those in stock and
   warn the customer about shipped ones.
4. **Investigate** with the customer's failure data, using the 8D structure:
   team, problem description, containment, root cause, corrective action,
   verification, prevention, closure.
5. **Correct** in the right place:
   - product design — through engineering change control;
   - process — a recipe or limit change through change management;
   - supplier — a supplier corrective action;
   - software or procedure — a change to this suite or these playbooks.
6. **Verify** the fix on later lots and close the complaint with the evidence.

Lots the genealogy cannot find (`missing_lots`) mean the customer's lot IDs
do not match ours, or records are missing. Resolve that first.
