# Site service: sign-in, API and operator screen

**Status:** built on 2026-12-02 on branch `site-service`; the Docker image is
not yet built (no Docker on the development machine). Deviations are listed
at the end. Owner's choices on
2026-12-02: generic OpenID Connect sign-in, server-rendered pages, one plant
server in Docker.

## Why

The suite is a set of libraries. To run a line, people need to sign in,
see what the line is doing, and act (approve a change, release a hold) from
a browser, and other systems need an API. Today the site runtime trusts
whatever user ID its caller passes, and nothing calls `Site.tick` or
`Site.process_next` on a schedule. This plan wraps the runtime in one
service that signs people in, serialises every action, runs the automatic
loop, and serves an API and an operator screen.

## Outcome

- People sign in through the site's single sign-on and act only within the
  roles their suite account grants. The service never sees a password.
- One process owns the site folder; every action and the automatic loop go
  through it in turn.
- A versioned JSON API and a browser screen for holds, alarms, tickets,
  changes, recipes, tools and accounts.
- A Docker image and compose file that run it on one plant server, with the
  simulated line as the default equipment until a real adapter exists.

## Design

### New project `service/` (package `mfg_service`)

Python 3.11 or newer (for `tomllib`). Dependencies: FastAPI, Uvicorn,
Jinja2, Authlib (OIDC), httpx, itsdangerous (signed session cookies),
python-multipart. htmx is vendored as a static file, so the screen works on
a plant network with no internet. Like the runtime, it may import every
project; nothing may import it (`tests/test_module_boundaries.py`).

### Configuration (`site.toml`)

- Site folder; master-data file (tool and facility `ToolDef` records as
  JSON lines); equipment (`sim` with a seed, for now).
- Automatic loop: tick interval; which (tool, recipe) pairs to dispatch
  automatically, and how often.
- Sign-in: OIDC issuer URL, client ID, which token claim becomes the user ID
  (default `preferred_username`), allowed redirect URL. The client secret and
  the session-signing key come from environment variables, never the file.
- `auth.mode = "dev"` for local testing: pick a user from a list. The service
  refuses to start in dev mode unless bound to `127.0.0.1`.

### Sign-in and identity

- Browser: OIDC authorization-code flow with PKCE (Authlib). After sign-in,
  the chosen claim is the user ID and must match an active suite account;
  otherwise the page says so and records an `AccessDenied`. Roles come only
  from suite accounts (`user_access` changes), never from the identity
  provider's groups, so one change log governs who may do what.
- Session: signed, `HttpOnly`, `Secure`, `SameSite=Lax` cookie, 8-hour
  lifetime; sign-out clears it. Every form carries a CSRF token.
- API clients (for example an MES): `Authorization: Bearer <access token>`
  from the same provider, verified against its published keys (issuer,
  audience, expiry); the same claim maps to a suite account.
- The runtime's `Authenticator` protocol (`mfg_access`) is implemented here.

### Serialising the runtime

- One `Site` per process, behind a single lock; every request and every
  scheduler step takes it. Uvicorn runs one worker.
- An exclusive lock file in the site folder stops a second process (or a
  second container) from writing the same logs.
- The scheduler (a background task) calls `tick()` and `check_facility()`
  every interval and `process_next()` for each auto-dispatch pair.
  `ToolOnHold` is expected and only logged; any other error is logged,
  raised as a `runtime` alarm, and the loop carries on.

### Runtime change needed first: controllers survive restarts

Today a controller is lost on restart until someone re-attaches it, so a
restarted service would silently stop controlling. Add a
`ControllerSetting` record (tool, recipe, controller settings as JSON,
attached by, when, active) to `mfg_contracts`. `Site.attach_controller`
stores one; `Site.detach_controller` stores an inactive copy; on start the
runtime re-attaches every active one and rebuilds its estimate from
collected runs.

### API (`/api/v1`)

| Method | Path | Runtime call |
|---|---|---|
| GET | `/me`, `/status`, `/holds`, `/alarms`, `/tickets`, `/changes`, `/runs`, `/recipes/{id}`, `/charts/{id}`, `/accounts` | reads |
| POST | `/changes`; `/changes/{id}/approve`, `/reject`, `/apply`, `/roll-back` | `propose_change`, `approve_change`, ... |
| POST | `/recipes/{id}/drafts`, `/release`, `/rollback`, `/retire`, `/adjustment-limits` | recipe actions |
| POST | `/control-limits`, `/fdc/{tool}/{recipe}/fit`, `/controllers` | limits, models, controllers |
| POST | `/holds/{id}/release`, `/accounts/{change_id}` | holds, accounts |
| GET | `/healthz` (no sign-in) | process up, scheduler alive, last tick time |

Errors: `AccessError` → 403; rule errors (`SiteError`, `RecipeError`,
`ChangeError`, `SpcError`, `AccessError` from account changes) → 409 with the
module's message; unknown IDs → 404. The OpenAPI description is published at
`/api/v1/docs` for signed-in users.

### Operator screen (server-rendered, htmx)

- **Overview:** status counts; active holds with a release form; recent
  critical and warning alarms; ticket backlog by priority; pending changes.
  Refreshes every 10 s.
- **Changes:** pending and recent; propose form; approve or reject with a
  note.
- **Recipes:** versions and status; draft, release, roll back by change ID.
- **Tool:** recent runs and adjustments; SPC chart as a small server-drawn
  SVG; anomaly model status; controller status and whether it is at a limit.
- **Accounts:** for administrators.

Buttons appear only if the user holds the permission (`site.access.has`);
the runtime still checks every action.

### Command line

`mfg-service run --config site.toml`; `mfg-service bootstrap --admin ID=Name
--admin ID=Name` (first administrators, before anyone can sign in);
`mfg-service check-config`.

### Docker

`service/Dockerfile` (Python slim image, non-root user, the suite installed
from the repository), `service/docker-compose.yml` with the site folder on a
named volume, an `.env.example` listing the secrets, and a health check on
`/healthz`. TLS is terminated by the plant's reverse proxy; the compose file
shows where it goes.

## Order of work

1. Runtime: `ControllerSetting` record, persisted attach/detach, re-attach on
   start; site lock file.
2. `mfg_service`: configuration, dev and OIDC sign-in, bearer tokens,
   sessions and CSRF, the lock around `Site`, error mapping, `/healthz`.
3. API endpoints.
4. Scheduler.
5. Screens.
6. CLI, Dockerfile, compose, example configuration.
7. Docs: an operations manual (install, register the app with your identity
   provider, configure, bootstrap, back up the site folder, upgrade);
   playbook updates; README, changelog, decisions.

## Verification

- Unit and API tests with FastAPI's test client: every endpoint as an
  allowed user and as a refused one (403 and an `AccessDenied` recorded);
  CSRF refusal; session expiry.
- OIDC tests against a fake identity provider inside the test (test signing
  key, discovery and key documents served through an httpx mock transport):
  good token, wrong issuer, wrong audience, expired, unknown or deactivated
  account.
- Scheduler test on the simulated line: the loop runs lots, a fault holds the
  tool, the loop logs `ToolOnHold` and keeps collecting, and a release through
  the API resumes dispatch.
- Restart test: stop and start the app on the same site folder; controllers
  re-attach and every count matches.
- A second process on the same site folder is refused by the lock.
- Manual: run locally in dev mode and click through the screen in the
  built-in browser (propose, approve, release, hold, release hold).
- Docker: `docker build`, `docker compose up`, `/healthz` returns OK. Docker is
  not installed on the development machine used so far, so this step needs a
  machine with Docker.

## As built (deviations from the plan)

- **Sign-in is written directly on httpx2 and joserfc, not Authlib.** The
  installed Authlib's HTTP integration and Starlette's test client both warn
  that `httpx` is deprecated in favour of `httpx2`; the flow is short and is
  fully tested against a fake identity provider.
- **No htmx.** The overview refreshes with 20 lines of plain JavaScript, so
  there is no third-party script to vendor.
- **Secrets can also come from files** (`MFG_..._FILE`), the Docker secrets
  pattern.
- **Found and fixed while building:**
  - the online controller made a wild first move before it had any
    measurement (y0 jumped to 22.8 on the simulated tool); it now holds the
    recipe until its first measured run;
  - records the equipment had reported but the loop had not collected were
    lost on shutdown; shutdown now collects them first;
  - an anomaly baseline not yet fitted restarted from zero after a restart;
    it is now rebuilt from stored traces;
  - a restarted simulator reused run IDs; it now skips ahead past recorded
    runs.

## Not in this plan

Real equipment adapter; multi-writer storage; per-area role scoping;
high availability. Each stays on the scope plan's list.
