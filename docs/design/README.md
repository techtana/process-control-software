# Design record

This folder holds what was planned and decided for the project, with dates and
reasons. The decision log is [DECISIONS.md](DECISIONS.md).

| Date | Plan | Status |
|---|---|---|
| 2026-06-27 | Original requirements: [`design-requirements-specification.md`](../../design-requirements-specification.md) | Done in PR #1 (the estimator split later reversed §13.1) |
| 2026-09-23 | 0.2.0 re-architecture: see [CHANGELOG](../../CHANGELOG.md) 0.2.0 | Done; PR #1 merged 2026-10-12 |
| 2026-10-24 | [Project closure and 0.3.0 fixes](plans/2026-10-24-project-closure-and-0.3.0.md) | Done; PR #2 |
| 2026-10-24 | [Future work](plans/2026-10-24-future-work.md) | Proposed |
| 2026-10-25 | [Code review and review fixes](plans/2026-10-25-code-review-and-fixes.md) | Done 2026-10-26 (one fix dropped) |
| 2026-12-01 | [Expanding the scope to the production system](plans/2026-12-01-production-system-scope.md) | Direction accepted 2026-12-01; steps 0 and 1 done 2026-12-01, steps 2 to 7 done 2026-12-02 (simulation only). Map: [reference design](../reference-design.md) |
| 2026-12-02 | [Users and roles](plans/2026-12-02-users-and-roles.md) | Done 2026-12-02 (PR #4) |
| 2026-12-02 | [Site service: sign-in, API and operator screen](plans/2026-12-02-site-service.md) | Built 2026-12-02, PR #5 (Docker image not yet built) |
| 2026-12-03 | [Consumer-device assembly: what changes](plans/2026-12-03-consumer-device-assembly.md) | Step 1 done 2026-12-03; step 2 (OPC UA adapter) done 2026-12-04; step 3 (CFX) dropped; step 4 done 2026-12-05; steps 5 and 6 proposed |
| 2026-12-05 | [Simulated assembly line](plans/2026-12-05-simulated-assembly-line.md) | Done 2026-12-05 (PR #15) |

The revised specification that 0.2.0 was built against is not in the
repository.

Work done without a separate plan file is recorded in
[DECISIONS.md](DECISIONS.md) with its PR: SQLite storage (PR #6), operations
workflows (PR #7), control toolkit fixes (PR #8), anomaly baseline refresh
(PR #9).
