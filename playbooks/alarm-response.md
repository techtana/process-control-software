# Alarm response

| Source | Severity | What the software does | Who responds | Within |
|---|---|---|---|---|
| SPC `beyond_3s`, `out_of_spec` | critical | Holds the tool | Process engineer | 1 hour |
| SPC run rules | warning | Records | Process engineer | Same shift |
| Anomaly (fdc), 2+ runs in a row | critical | Holds the tool, opens a priority 1 ticket | Equipment engineer | 1 hour |
| Anomaly, one run | warning | Opens or keeps a priority 2 ticket | Equipment engineer | Same shift |
| Anomaly "not judged" | info | Records | Equipment engineer | Next working day: refit |
| Anomaly baseline (25 % of recent runs not judged) | warning | Opens a priority 2 ticket | Equipment engineer | Same week: refit from recent healthy runs |
| Control "adjustment refused" | warning | Tool keeps its last adjustment | Process control engineer | Same shift |
| Facility out of range or silent | critical | Opens a priority 1 ticket. Never holds a tool | Facility engineer | Per site safety procedure |
| Facility near limit or rate | warning | Opens a priority 2 ticket | Facility engineer | Same shift |
| Runtime "collection refused a record" | warning | Records | Automation owner | Same shift |
| Runtime "equipment unreachable" | warning | Records once; retries every tick | Automation owner | Same shift |

## Steps for a critical alarm with a hold

1. **Contain.** Leave the hold in place. Ask quality to list the lots run since
   the last good result (`Genealogy.lots_run_on`) and decide whether to hold
   them too.
2. **Diagnose.** For SPC: check the measurement first (re-measure if the
   metrology tool is in doubt), then the run's setpoints and adjustments. For
   anomaly: the alarm names the sensors that contribute most; check them on
   the tool.
3. **Fix.** Repairs go through the ticket. Recipe or limit changes go through
   change management.
4. **Release.** A person releases the hold with a note saying what was found
   and done (**enforced**: systems cannot release holds, a note is required).
5. **Verify.** Watch the next lots. If the alarm repeats, hold again and
   escalate.

## False alarms

Record them on the ticket. More than one false alarm a week on one chart or
model means its limits or baseline need review, through a change request —
never by switching rules off informally.
