# Operations manual: running the site service

This manual sets up the site service on one plant server with Docker, signs
people in through your identity provider, and covers backups, upgrades and
health checks. For installing the libraries for development, see the
[installation manual](installation.md).

For using the screens day to day, see the [operator guide](operator-guide.md).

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

## Facility sensor feed

Facility readings reach the service through `POST /api/v1/facility/readings`,
sent by a system account with the `facility_feed` role, normally with a bearer
token from your identity provider (set `auth.api_audience`). Create the
account like any other (step 5), with that single role. The facility assets
and their limits go in the master-data file (`site.master_data`), as `ToolDef`
records whose `tool_type` starts with `facility:`. Readings are judged and
not stored; the alarms they raise are.

## Connecting OPC UA stations

For each assembly or robot station, write a mapping file (see
`adapters/opcua/README.md`) naming the station's endpoint, namespace and the
nodes for its cycle counter, serial number, result, setpoints and measured
values. Then in `site.toml`:

```toml
[equipment]
kind = "opcua"
stations = ["stations/screw-01.toml"]

[[loop.dispatch]]
tool = "SCREW-01"
recipe = "SCREW-A"
every_seconds = 5        # how often the released recipe and holds are pushed
```

`loop.tick_seconds` must be shorter than the station's cycle time, or cycles
are missed. A station that cannot be reached raises one alarm and shows under
`equipment_down` in `GET /api/v1/status`.

## The simulated assembly line

To try the suite without equipment, the service can run a simulated
four-station phone line (assembly, screws, functional test, rework) with
boards from a supplier:

```toml
[equipment]
kind = "assembly"
seed = 0
scenario = "demo"          # faults to find; "quiet" for none
feed_account = "ems-feed"  # sends the supplier's board data

[[loop.dispatch]]
tool = "ASSY-01"
recipe = "ASSY-A"
every_seconds = 60
# and the same for SCR-01/SCR-A, FCT-01/FCT-A, RWK-01/RWK-A
```

Before it runs:

1. Create a system account `ems-feed` (or the name you set) with the
   `line_feed` role. Until it exists, no boards arrive and nothing is
   collected from the stations: the log shows `supplier feed` errors and
   `GET /healthz` counts them under `errors`.
2. Release the recipes `ASSY-A` (`press_force`), `SCR-A` (`torque_set`),
   `FCT-A` and `RWK-A`. A station runs nothing until its recipe is released
   and dispatched.

Each arriving shipment is written to the log (`board shipment SHP-00001
arrived ...`) with its certificate value and the ten-board incoming sample.
A quality engineer enters them under incoming material
(`POST /api/v1/quality/material-lots` and its `inspect` step); in the `demo`
scenario the third shipment's certificate is off.

`mfg-service check-config` refuses unknown line options, wrong values and
unknown scenarios. If the service stops, the line stands still: on start it carries
on from the stored counts. A stop of more than an hour is skipped rather
than made up with cycles. Units in progress at the stop are not resumed;
close their open defects by hand. A work order they belonged to gets no
release measurement.

## Test-station and line feed

Test stations and line systems that can export results send them to
`POST /api/v1/line/records` as a list of shared records in their JSON form
(`{"record": "TestResult", ...}`): units, runs (with `unit_ids`), component
links (`Assembly`), test results and defects. Use a system account with the
`line_feed` role and a bearer token. The response counts accepted,
duplicate (already stored, safe to resend), held (waiting for a unit or run
not yet sent) and refused records with reasons.

## Health and monitoring

- `GET /healthz` returns 200 while the loop is running and has collected
  recently, 503 otherwise. Docker uses it for the container health check.
- The overview's "data problems" tile counts records waiting for something
  they refer to and failing subscribers.
- `GET /api/v1/status` includes the loop's last tick, dispatch count, lots
  skipped because a tool was on hold, and the last error.

## Backups

Everything is in the `site-data` volume (`/data/site`): the database
`site.db` and the `traces` folder. Back up daily, while the service runs:

```bash
docker compose exec site mfg-service backup --config /config/site.toml --to /data/backup/site.db
```

The copy is consistent even while the service writes. Copy the `traces`
folder too (any file copy works; trace files are written once and never
changed). To restore, stop the service, put `site.db` and `traces` back, and
start.

Never edit the database by hand: it is the audit trail.

### Sites created before 2026-12-03

Those keep one JSON-lines file per module, and the service refuses to open
them until they are migrated (once, with the service stopped):

```bash
docker compose run --rm site mfg-service migrate-storage --config /config/site.toml
```

The old files are kept, renamed to `*.jsonl.migrated`.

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
