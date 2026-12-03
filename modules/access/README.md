# mfg_access

Accounts, roles and permission checks for the
[production system suite](../../README.md).

**Version** 0.1.0 · standard library and `mfg_contracts` only

## What it does

- Keeps every version of every account (`UserAccount`): display name, roles,
  active or not, and the change request that made it. Nothing is deleted.
- Maps roles to permissions (`Policy`; the default follows the roles table in
  the [playbooks](../../playbooks/README.md)). Permissions are
  `propose:<kind>`, `approve:<kind>`, `apply:<kind>` for each change-request
  kind, plus `draft_recipe`, `release_hold` and `attach_controller`.
- `check(actor, permission, target)` returns the account or raises
  `AccessError`, recording an `AccessDenied` for audit.
- Account changes are change requests of kind `user_access`. Nobody can
  decide or apply a change to their own account. Administrators hold no
  process rights.
- `bootstrap({...})` creates the first administrators of a new site. It needs
  at least two, because nobody approves their own proposal.

## What it does not do

**Authentication.** It stores no passwords and never sees credentials. The
service in front of the runtime signs people in (for example through the
site's single sign-on) and passes their user ID; see `Authenticator`. Until
that service exists, any caller of the library can claim any user ID, so the
library must only be reachable by that service.

## Limits

- One role set per site; no per-tool or per-area scoping yet (for example,
  "approver for etch recipes only").
- With exactly two administrators, a change to one of their own accounts can
  only be decided by the other, and only if the other did not propose it.
  Keep three administrators.
