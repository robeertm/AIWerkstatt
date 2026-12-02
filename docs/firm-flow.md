# Flow and capacity (`#/company/flow`, `#/company/capacity`)

> Entry F2 of the company blueprint ([firm-blueprint.md](firm-blueprint.md), section 4.1). Behind the master switch
> `AIWERKSTATT_FIRM` and the area switch `AIWERKSTATT_FIRM_FLOW` (default on while the master switch is on). With the master
> switch off the routes answer 404 and the pages fall back to the project gallery; the app behaves as before.

Both pages are reached from the company page (`#/company`) and share one small tab bar (Company, Flow, Capacity).

## Flow

Every request of the [request book](firm-book.md) (not the dropped ones; an accepted one stays for a week) on its way through
seven stations: **request, plan, build, review, release, live, accepted**. A card shows the wording, the project, a row of
seven dots (done, now, stuck, not yet), one sentence where it stands, and, when it is stuck, a red sentence with the reason in
plain words. The chip names **who is on it**:

| Chip | Meaning |
| --- | --- |
| With a person | a human has to act (a question, a decision, the acceptance, a draft plan to approve) |
| With the Chief | the Chief agent picks it up (nothing linked yet) |
| In a slot | a worker slot is on it (builder or reviewer), or it waits in the queue for one |
| With a watcher | a background service moves it on (approved plan worker, release train) |

Where a request stands comes from its book state plus what it links to: the review flow of its tasks (`/api/review/flow`:
plan, build, rework, review, release, live, escalated), the newest status of the tasks and the state of the linked plans.

**Stuck reasons.** `waiting_for_human` (with the statement of what is awaited), `nobody_picked_up` (open longer than 24 h),
`stalled` (planned or in progress without any change for 7 days), `review_escalated` (the review ran out of rounds),
`task_failed` (every linked task failed and nothing runs), `plan_unapproved` (linked plans are drafts), `plan_paused` (paused
or withdrawn), `acceptance_overdue` (published, not accepted for 72 h). The time limits are the ones of the deadline watch of
the book, read from the same constants, so the page and the reminders never disagree about "overdue". A request that waits in
the queue for a slot is **not** red: it says "Waiting for a free slot".

Cards link to the tasks (`#/thread/<id>`), the plan list and the releases. The list can be filtered (all, stuck, per party);
stuck requests come first, the longest stuck on top, accepted ones last. It refreshes every 10 seconds while the tab is visible.

## Capacity

* **Departments** Build and Review: busy of total, one tile per running task (project, model, running time and the **remaining
  time** the pool estimates), free slots as dashed tiles. A tile opens the task.
* **Department switch** (admins only, own PIN again with every switch, five wrong entries lock it for five minutes, an audit
  line `capacity.department.on|off`): *Build off* sets the active slots of the pool to 0 (nothing new starts, running work
  finishes), *Build on* returns to the number before; *Review off* sets the review runner to `off`, *on* returns to its
  previous mode. The value before the switch is kept in `<data>/firm/capacity.json`. A pool without a fixed number of slots has
  nothing to switch (409 `unlimited`).
* **Queue** with the existing priority buttons (`POST /api/queue/<id>/priority`, buttons of 44 px, admin only); members and
  coordinator tokens see the same list read-only. When slots are switched down a sentence says why orders wait.
* **Provider accounts** (admins, while the quota area is on): state of the quota controller per account (used, target now, gap,
  build slots, controller mode) with a link to the full settings page `#/company/quota`.

## API

| Route | Who | Answer |
| --- | --- | --- |
| `GET /api/firm/flow` | admin, member, coordinator token (read) | `firm-flow/1`: `stations`, `items` (id, ref `R-<n>`, quote, project, state, current station, `stations[]`, `who`, `blocked {reason, since, hours}`, `waiting`, `links`), `counts`, `book` |
| `GET /api/firm/capacity` | same | `firm-capacity/1`: `departments`, `pool` (queue rows plus `project_name`), `accounts` (admin only, else `null`), `can_control` |
| `POST /api/firm/capacity/departments/<build\|review>/off` and `/on` | admin session, body `{"pin": "<own PIN>"}` | `{ok, department}`; 403 wrong PIN, 429 locked, 404 unknown department, 409 unlimited pool |

All answer 404 while the master switch or the area switch is off, before any sign-in check. Anonymous callers get 401, a member
403 on the writes, other token profiles never reach them. Fields are only ever added. A role without content (guest) gets the
skeleton with `content: false`.

## Code

`backend/firm/flow.py` and `backend/firm/capacity.py` (pure functions, no Flask), routes in `backend/app.py`,
`frontend/src/flow.ts` (routes, filters, catalog keys), `frontend/src/views/FirmFlow.tsx`, `FirmCapacity.tsx`, `FlowTabs.tsx`,
styles `flow*` / `cap*` in `styles.css`, catalog keys `reqflow.*` and `capacity.*`.

## Tests and walk-through

- `cd backend && python3 -m unittest tests.test_firm_flow tests.test_access_matrix` - stations and who for every situation,
  stuck reasons and their time limits, order and counts, guest, garbage input; capacity split, remaining time, accounts only for
  admins; API roles, both switches, department switch (PIN, lock, restore of the earlier value, audit, unknown department,
  unlimited pool). The access matrix reads the new routes from the URL map.
- `cd frontend && node --test tests/*.test.mjs` - language checker plus `flow.test.mjs` (routes, filters, every station, party
  and reason has a word in en and de).
- `python3 scripts/flow_rundgang.py --out OUT` (after `npm run build`; on the NAS through `nas_rundgang.py`) - fixture
  walk-through at 390 (WebKit) and 1512 (Chromium), light and dark: flow with stuck, queued, published and accepted requests,
  filter, German, capacity as admin, PIN dialog, all slots off, member view; stations in one row, cards of a row end on one
  line, no raw text, no sideways scroll, `layout_check` without findings.
