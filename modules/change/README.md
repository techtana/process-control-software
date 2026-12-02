# mfg_change

Change management for the [production system suite](../../README.md). Every
change to the line is proposed, decided, applied and recorded here.

**Version** 0.1.0 · needs `mfg_contracts` · Python 3.10 or newer · a library,
with no service or user interface yet

## What it does

- Keeps every change request and every state it has been in. Nothing is
  edited or removed.
- Enforces the order of steps: proposed, then approved or rejected, then
  applied, then (if needed) rolled back.
- Stops a person deciding their own change, unless the site turns that rule
  off.
- Requires a reason for every rejection and rollback.
- Lets a system such as process control make changes without a person
  reviewing each one, but only under a standing approval that a person
  approved, and records each of those changes individually.

## Use

```python
from mfg_change import ChangeLog
from mfg_contracts import JsonlLog

changes = ChangeLog(JsonlLog("data/changes.jsonl"))

c = changes.propose(target_kind="recipe", target_id="ETCH-A@2",
                    summary="Raise power to 320 W", proposed_by="engineer-1")
c = changes.approve(c.change_id, by="approver-1", note="DOE supports it")
# hand `c` to the module that carries the change out, then:
changes.mark_applied(c.change_id)
```

## Automatic changes

A system needs a standing approval before it can record automatic changes.
The standing approval is itself a change request, with `target_kind`
`"standing_approval"` and `target_id` from `standing_target(kind, source)`.
It is in force from the moment it is marked applied until it is rolled back.

```python
from mfg_change import STANDING_KIND, standing_target

s = changes.propose(target_kind=STANDING_KIND,
                    target_id=standing_target("adjustment", "control"),
                    summary="Let process control adjust ETCH-A within limits",
                    proposed_by="engineer-1")
changes.approve(s.change_id, by="approver-1")
changes.mark_applied(s.change_id)

auto = changes.propose_automatic(target_kind="adjustment", target_id="ADJ-000123",
                                 summary="Feedback adjustment", source="control")
```

`auto` is created already approved and names the standing approval in its
`decision_note`. Rolling the standing approval back stops further automatic
changes at once.

## Limits

- Names such as `engineer-1` are taken as given. There is no sign-in and no
  list of who may approve what; that needs the users-and-roles foundation.
- Marking a change rolled back records the fact. Undoing the change on the
  line is a separate change request, carried out by the module that owns the
  target.
- One writing process per log file.

## Tests

```bash
pytest
```
