# Operations manual: running the site service

This manual sets up the site service on one plant server with Docker, signs
people in through your identity provider, and covers backups, upgrades and
health checks. For installing the libraries for development, see the
[installation manual](installation.md).

## What you need

- A server inside the plant network with Docker and Docker Compose.
- A reverse proxy for HTTPS (the plant's existing one is fine).
- An identity provider that speaks OpenID Connect: Microsoft Entra ID,
  Google Workspace, Okta, Keycloak and most corporate single sign-on do.
- Two people to be the first administrators. Three is better.

## 1. Register the service with your identity provider

Create an application ("client") of type *web application* with:

- **Redirect URI:** `https://<service address>/auth/callback`
- **Sign-out redirect:** `https://<service address>/`
- **Grant type:** authorization code. PKCE is used automatically.

Write down the **issuer URL**, the **client ID** and the **client secret**.
Decide which token claim holds the user ID you will give suite accounts
(`preferred_username` by default; `email` or `upn` are common). For API
clients such as an MES, also define an API audience and let those clients get
access tokens for it.

## 2. Configure

In the repository's `service/` folder:

```bash
cp site.example.toml site.toml
cp .env.example .env
```

- In `site.toml`, set `auth.issuer`, `auth.client_id`, `auth.redirect_url`,
  `auth.user_claim` and, if needed, `auth.api_audience`. Leave
  `site.folder = "/data/site"` for Docker.
- In `.env`, set `MFG_SESSION_SECRET` (48 random characters:
  `python -c "import secrets; print(secrets.token_urlsafe(48))"`) and
  `MFG_OIDC_CLIENT_SECRET`. Keep `.env` out of version control; it already is.

## 3. Build and create the first administrators

```bash
docker compose build
docker compose run --rm site mfg-service check-config --config /config/site.toml
docker compose run --rm site mfg-service bootstrap --config /config/site.toml --admin admin-1="First Admin" --admin admin-2="Second Admin"
```

The administrator IDs must equal the value of the user claim each person gets
from the identity provider.

## 4. Start

```bash
docker compose up -d
```

Point the reverse proxy at `127.0.0.1:8000`. Open the service address and
sign in as an administrator.

## 5. Add people

Each account is a `user_access` change request (see the
[playbooks](../../playbooks/README.md#account-changes)):

1. Administrator A proposes it on the **Changes** page: kind `user_access`,
   target = the person's user ID.
2. Administrator B approves it.
3. Either applies it on the **Accounts** page, choosing the roles.

A person who signs in without an account sees "No access", and the attempt
is recorded.

## Health and monitoring

- `GET /healthz` returns 200 while the loop is running and has collected
  recently, 503 otherwise. Docker uses it for the container health check.
- The overview's "data problems" tile counts records waiting for something
  they refer to and failing subscribers.
- `GET /api/v1/status` includes the loop's last tick, dispatch count, lots
  skipped because a tool was on hold, and the last error.

## Backups

Everything is in the `site-data` volume (`/data/site`): one JSON-lines log
per module, and the trace files. Back it up daily. The logs are append-only,
so a copy taken while the service runs is consistent up to its last complete
line. To restore, stop the service, replace the volume's contents, and start.

Never edit the log files by hand: they are the audit trail, and a damaged line
stops the service from starting (it names the line).

## Upgrading

```bash
git pull
docker compose build
docker compose up -d
```

Read `CHANGELOG.md` first. The service stops cleanly, collecting what the
equipment already reported, and re-attaches controllers when it starts.

## Only one copy at a time

The service locks the site folder. A second container on the same volume
refuses to start with "already open in another process". Do not scale the
service beyond one replica.
