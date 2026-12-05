# Operator guide

This guide is for the people who use the site service's screens every day:
technicians, engineers, quality engineers, approvers and the operations lead.
It says what each screen shows and how to do the everyday tasks. Setting the
service up is in the [operations manual](operations.md).

You only see the buttons your role allows. If a button you expect is
missing, ask an administrator for the role (see
[playbooks: account changes](../../playbooks/README.md#account-changes)).
Anything you are refused is recorded.

## Signing in and out

Open the service's address in a browser and sign in with your usual company
account. If you see **No access**, you signed in correctly but have no
account on this site yet. **Sign out** is at the top right.

## Overview

The first page. It refreshes itself every 10 seconds.

- Four tiles: **tools on hold**, **open tickets**, **changes waiting**, and
  **data problems** (records waiting for something they refer to, or a part
  of the service that failed to receive data). Red or yellow means look now.
- **Holds**: each held tool, who or what held it and why. If you may release
  holds, type **What was found and done** and choose **Release HOLD-…**. A
  note is required.
- **Recent alarms**: warnings and critical alarms, newest first.
- **Ticket backlog** and **Changes waiting for a decision**.
- **Tools**: a link to each tool's page.

## Changes

- **Waiting for a decision**: approvers see **Approve** (with an optional
  note) and **Reject** (a reason is required). You cannot decide a change you
  proposed.
- **Propose a change**: choose the kind, the target and what and why. The
  page lists how targets are written, for example `PROC-A@2` for version 2 of
  recipe PROC-A.
- **Recently decided**: open any change to see its history.

On a change's own page, a standing approval or procedure change has **Put in
force**; an applied change has **Roll back** (a reason is required).

## Recipes

Each recipe's versions, which one is released, its adjustment limits, and
the adjustments in force on each tool. With the right role, **Release a
version** and **Roll back to the previous release** take an approved change
ID.

## Tickets

Open tickets, most urgent first, with how old the oldest is per priority.
**Start** assigns a ticket to you. **Close** needs a resolution; tick **false
alarm / cancel** if there was nothing to fix. **Open a ticket** for a problem
no alarm caught.

## Quality

- **Look up a product lot**: its runs, recipes, materials and suppliers,
  alarms on its runs, and every release decision. Quality engineers see
  **Decide release** when approved charts carry specification limits.
- **Complaints**: record one with the customer's lot IDs; its page shows
  what the lots share and which other lots used the same material.
- **Suppliers**: lots received, accepted, held and rejected, and how far
  certificates sit from our measurements.

## Tools

One page per tool: holds, the controller (runs learned from, what it learns
from: a **measurement** or a **station test value**, last offsets, whether it
is at an approved limit), the SPC charts with their limits, the
anomaly model (and how many recent runs it could not judge), and recent runs
with their results.

Each chart's caption says what it follows: a **measurement**, a **station
test value, first attempts** (one point per unit), or a **share failing, per
N min** (one point per time window, with limits that move with the number of
units in it). A share-failing point appears once its window has ended. If
the caption says some results were **late**, a line system sent them after
their window was charted; ask whoever runs the feed to check its clock or
delay.

## What normal looks like

- No tools on hold, no data problems.
- A few warnings a day are normal; critical alarms are rare.
- The anomaly model judges almost every run. When it warns that a quarter of
  recent runs were not judged, the equipment engineer plans a refit.

## Serial numbers and yield

Looking up a single serial, where a part lot was used, and yield by station
are in the API for now (`GET /api/v1/units/{serial}`,
`GET /api/v1/where-used/{part}`, `GET /api/v1/yield`; open `/api/v1/docs`
after signing in to try them). Screens for these are planned.
