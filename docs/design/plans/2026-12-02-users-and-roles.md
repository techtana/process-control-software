# Users and roles

**Status:** done 2026-12-02, merged with the production-system suite in
PR #4. One change from the plan: facility readings were first left without an
account, then given a `facility_feed` system account on 2026-12-03 (PR #7).

## Context

The suite records who proposed, approved, applied and released everything,
but takes those names as given. Only two rules are checked today: a proposer
cannot approve their own change (`mfg_change.ChangeLog._decide`), and a system
name cannot release a hold (`mfg_runtime.holds.SYSTEM_SOURCES`). Anyone can
approve a recipe release or set SPC limits under any name. Before any real
approval means anything, the suite needs accounts, roles and permission
checks. The equipment interface stays undecided; this work does not depend
on it.

Outcome: every action a person takes through the site runtime names an
account; the runtime refuses it unless that account is active and holds the
permission for that exact action and change kind; every refusal is recorded;
and role changes are themselves approved changes.

## Approach

### 1. Shared records (`contracts/`, `mfg_contracts` 0.3.0)

Add to a new `contracts/src/mfg_contracts/access.py`:

- `UserAccount`: `user_id`, `display_name`, `roles` (tuple), `active`,
  `changed_at`, `change_id`. Each change of roles or status is a new copy
  (append-only, like `Hold`). No passwords or personal data beyond a display
  name.
- `AccessDenied`: `actor`, `action`, `target`, `reason`, `at`. Every refusal
  is kept for audit.

Register both in `RECORD_TYPES`; add round-trip tests in
`contracts/tests/test_records_ops.py` style.

### 2. New module `modules/access/` (`mfg_access`), standard library only

- `ROLES` and a default `Policy` mapping roles to permissions, taken from the
  roles table in `playbooks/README.md`. Permission strings:
  `propose:<target_kind>`, `approve:<target_kind>`, `apply:<target_kind>`,
  plus `release_hold`, `draft_recipe`, `attach_controller`,
  `ingest_facility`, `manage_users`. Example: process engineer → propose
  recipe, adjustment_limits, control_limits; draft_recipe. Change approver →
  approve recipe, adjustment_limits, control_limits, fdc_model. Equipment
  engineer → propose fdc_model, release_hold. Process control engineer →
  propose standing_approval, attach_controller. Admin → manage_users only (no
  process rights).
- `AccessControl(store, policy, clock)`: rebuilds accounts from the log;
  `check(actor, permission, target="")` raises `AccessError` and appends
  `AccessDenied`; `user(user_id)`, `users()`.
- Account changes go through change management: `target_kind`
  `"user_access"`, `target_id` = user ID. `apply_account_change(account,
  change)` requires an approved, unused change, and refuses a change whose
  approver is the user being changed (no granting yourself roles).
- `bootstrap(admin_id)`: only when no accounts exist, creates the first admin
  under a recorded bootstrap entry, so a new site can start.
- Authentication is out of scope for this library: the caller (the future
  service, behind the site's single sign-on) passes an already-authenticated
  user ID. A `Authenticator` protocol documents that contract; no password
  storage.

### 3. Enforcement in the runtime (`runtime/src/mfg_runtime/site.py`)

- `Site.__init__` builds `AccessControl` on `access.jsonl` (optional
  `policy=` argument for site-specific roles).
- New people-facing methods so changes no longer bypass the runtime:
  `propose_change(actor, kind, target, summary)`,
  `approve_change(actor, change_id, note)`, `reject_change(...)`,
  `draft_recipe(actor, ...)`. Each checks `propose:` / `approve:` for the
  change's `target_kind`, then calls the existing `ChangeLog` /
  `RecipeManager` methods.
- Existing actions gain a required `actor` first argument and an `apply:`
  check: `release_recipe`, `rollback_recipe`, `retire_recipe`,
  `set_adjustment_limits`, `set_control_limits`, `fit_fdc`,
  `attach_controller`, `release_hold` (replaces `by=`), `ingest_facility`.
  Reuse `Site._change` for the change lookup.
- System principals (`control`, `spc`, `fdc`, `facility`, `runtime`) stay
  outside the account list; `SYSTEM_SOURCES` already stops them releasing
  holds, and an account ID may not reuse a system name.
- Modules (`mfg_change`, `mfg_recipe`, ...) stay role-agnostic, so they remain
  replaceable; only the runtime enforces.

### 4. Tests

- `modules/access/tests/test_access.py`: policy checks, deny records, account
  history rebuilt from file, bootstrap only once, no self-granting, inactive
  users refused, system names refused as account IDs.
- `runtime/tests/test_site.py`: update helpers (`approved`, `commission`) to
  act through accounts; add a test where an engineer without approve rights is
  refused and an `AccessDenied` is recorded, and one where a deactivated
  approver can no longer act.
- `tests/test_module_boundaries.py`: add `modules/access` → `mfg_access`.

### 5. Docs

`modules/access/README.md`; runtime README (actor argument); root README
(remove "no sign-in" limitation, keep "authentication is the service's job");
`playbooks/README.md` roles table gains the permission column and an
"account changes" section; CHANGELOG; DECISIONS (identity asserted by caller,
policy in code with site override, admins hold no process rights);
scope plan "Before a real line" item 2 marked done; `requirements-dev.txt`.

## Verification

1. `pytest` in the repository root: all existing tests pass after the
   runtime test updates, plus the new access tests.
2. `pytest` inside `modules/access` and `runtime` on their own.
3. Clean install in a throwaway virtual environment with
   `pip install -r requirements-dev.txt`, then the full suite.
4. Read the `AccessDenied` records produced by the new runtime test to confirm
   each refusal names actor, action, target and reason.

## Outcome (2026-12-04)

Built as planned, with two findings: bootstrap needs at least two
administrators (with one, no account could ever be added, because nobody
approves their own proposal), and the `ingest_facility` permission was
dropped, then replaced by the `facility_feed` role in PR #7.
