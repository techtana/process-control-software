# mfg_service

The site service for the [production system suite](../README.md): single
sign-on, a JSON API and an operator screen around the site runtime.

**Version** 0.1.0 · Python 3.11 or newer · one process per site folder

## What it does

- **Signs people in** through your identity provider with OpenID Connect
  (authorization code flow with PKCE). The provider proves who someone is;
  what they may do comes only from their suite account and its approved
  roles. The service never sees a password.
- **Accepts API clients** (an MES, scripts, a facility sensor feed) with
  bearer access tokens from the same provider, if `auth.api_audience` is set.
- **Quality and maintenance API**: tickets, the facility feed, material
  receipt and inspection, lot release, lot trace, complaints, supplier
  scores, under `/api/v1/tickets`, `/api/v1/facility` and `/api/v1/quality`.
- **Owns the site.** One `Site` per process, behind one lock: requests and the
  automatic loop take turns. The site folder is locked against a second
  process.
- **Runs the loop**: collects from equipment and checks facility sensors every
  `tick_seconds`, and runs the next lot on each `[[loop.dispatch]]` tool. A
  tool on hold is skipped. On shutdown it collects what equipment has already
  reported before releasing the folder.
- **API** at `/api/v1` (interactive description at `/api/v1/docs` once
  signed in); `/healthz` for monitoring, without sign-in.
- **Operator screen**: overview (holds, alarms, tickets, pending changes,
  refreshed every 10 s), changes (propose, approve, reject), recipes
  (release, roll back), tickets (open, start, close), quality (lot trace and
  release decision, complaints with a first-pass investigation, supplier
  scorecard), tools (controller, SPC chart, anomaly model, runs) and
  accounts. Buttons appear only for people allowed to use them; the runtime
  checks every action anyway. Engineering set-up (drafting recipes, limits,
  anomaly fits, controllers) is done through the API.

## Run it

See the [operations manual](../docs/manuals/operations.md). In short:

```bash
mfg-service check-config --config site.toml
mfg-service bootstrap --config site.toml --admin admin-1="First Admin" --admin admin-2="Second Admin"
mfg-service run --config site.toml
mfg-service backup --config site.toml --to /backups/site-2026-12-03.db   # safe while running
mfg-service migrate-storage --config site.toml    # once, for a site created before 2026-12-03
```

Or with Docker, from this folder: `docker compose up -d` (see
`docker-compose.yml` and `site.example.toml`).

## Security notes

- Secrets come from `MFG_SESSION_SECRET` and `MFG_OIDC_CLIENT_SECRET`, or the
  files named by `..._FILE`. Never in `site.toml`.
- Session cookies are signed, `HttpOnly`, `SameSite=Lax`, `Secure` by
  default, and last `session_hours`. Browser requests that change anything
  must carry the session's CSRF token.
- Developer sign-in (`auth.mode = "dev"`, pick any account from a list) only
  starts when the service is bound to `127.0.0.1`.
- Every refused action and refused sign-in is recorded as `AccessDenied`.
- Terminate TLS at the plant's reverse proxy; the service trusts
  `X-Forwarded-*` headers only from `--trusted-proxy`.

## Limits

- Single process: no high availability. If the server stops, the line keeps
  whatever adjustment it last received; nothing is dispatched until it is back.
- Equipment is the simulated line until a real adapter exists.
- No per-area roles, no screen forms for engineering set-up, no push updates
  (the overview polls).
