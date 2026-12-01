# Company view: org chart (`#/company`, `GET /api/firm`)

> Entry F1 of the company blueprint ([firm-blueprint.md](firm-blueprint.md), section 4.1). Behind the master switch
> `AIWERKSTATT_FIRM` ([firm-core.md](firm-core.md)); with the switch off the route answers 404 and the page falls back
> to the project gallery, the app behaves as before.

## The page

- **Desktop** (from 720 px): a tree. The **Chief** card on top, below it the departments **Build** and **Review** side by
  side (cards of one row end on the same line), below them the **Watchers**: one card per background service, two per row
  (a lonely last card spans the row).
- **Phone**: the same cards stacked in one column.
- **Chief card**: *Not set up* until the Chief exists (a later entry); then mode, model, last run, open questions.
- **Department card**: busy count (`2 of 4 busy`) and one tile per worker slot. A busy tile shows the task title,
  the project name, the model and how long it runs; a free slot is a dashed tile. The slot split follows the pool
  settings (reviewer slots reserved or shared; a pool without a limit draws only busy tiles).
- **Side sheet**: a click on a busy tile opens the live feed of that task (the same feed as the task page, with its full
  screen view and vital signs) and a link to the task. Escape or *Close* shuts it. The feed stays readable after the task has
  ended ("no longer running").
- **Watchers**: name and purpose in plain words, state (*Running fine*, *Working*, *Waiting*, *Overdue*, *Error*,
  *Stopped*), last and next run, the one-line error text. Built-in services have names and purposes in both languages
  (`company.svc.<service>.title|purpose`); a service that announces itself later keeps its own text. The update watch card shows its "<n> watched" state as a sentence in the page language. A test pins that every service the worker announces (and every fixture service of the walk-through) has both texts.
- **Emergency stop** (admins): switches the kill switch file of one service (`OFF-<name>`, see firm-core) and back.
  It asks for the admin's **own PIN again** with every switch (fresh confirmation); five wrong entries in five minutes lock
  the confirmation for the rest of the window (429). Both directions write an audit line (`service.off`, `service.on`).
  The signed single-use confirmation of the security entry replaces the PIN later.

The page polls every 5 seconds. No raw identifiers are shown: services without a title are named after their slug in
words (`firm-worker` becomes *Firm worker*), a task without a title is *Untitled task*, projects show their name.

## API

| Route | Who | Answer |
| --- | --- | --- |
| `GET /api/firm` | admin, member, coordinator token (read) | `firm-view/1` snapshot, see below |
| `POST /api/firm/services/<name>/off` | admin session, body `{"pin": "<own PIN>"}` | `{ok, changed, service}`; 403 wrong PIN (`confirm_failed`), 429 locked (`confirm_locked`), 404 unknown service |
| `POST /api/firm/services/<name>/on` | admin session, same body | same |

All answer 404 while the master switch is off (the services routes also while the register area is off), before any
sign-in check. Anonymous 401; a member 403 on the writes; token profiles other than the coordinator never reach it, and
the coordinator reads only `GET /api/firm`. A user with any other role (a guest later) gets the skeleton with
`content: false` and no departments or services.

```json
{
  "format": "firm-view/1", "content": true, "can_control": true,
  "chief": {"state": "not_set_up", "mode": null, "model": null, "last_run": null, "open_questions": 0},
  "departments": [{"id": "build", "reports_to": "chief", "total": 4, "busy": 2, "idle": 2, "more": 0,
                   "tiles": [{"state": "busy", "thread_id": 11, "title": "...", "project": "...", "model": "...", "started_at": "..."},
                             {"state": "idle"}]}],
  "services": [{"name": "firm-worker", "title": "...", "purpose": "...", "state": "ok", "last_run": "...", "next_run": "...",
                "stale": false, "off": false, "detail": "", "reports_to": "chief"}],
  "pool": {"max": 5, "active": 5, "waiting": 2}
}
```

Fields are only ever added. `total` / `idle` are `null` for a pool without a limit. At most 24 tiles per department are
sent (`more` counts the rest).

## Code

`backend/firm/view.py` (pure functions, no Flask), routes in `backend/app.py`, `frontend/src/views/Company.tsx`, styles
`org*` / `sheet*` in `styles.css`, catalog keys `company.*`.

## Tests and walk-through

- `cd backend && python3 -m unittest tests.test_firm_view tests.test_access_matrix` — slot split (reserved, shared,
  unlimited, switched down, capped), plain names, guest, API roles and switch, kill switch (PIN, lock, audit, unknown
  names); the matrix reads every `/api/firm*` route from the URL map and checks it against switch off, anonymous, member,
  every token profile and the explicit allow list.
- `cd frontend && node --test tests/*.test.mjs` — language checker plus `company.test.mjs` (every service the worker
  announces has a name and purpose in en and de).
- `python3 scripts/company_rundgang.py --out OUT` (after `npm run build`; on the NAS through `nas_rundgang.py`) — fixture
  walk-through at 390 (WebKit) and 1512 (Chromium), light and dark: chart, sheet with a running demo task, PIN dialog,
  German, member, guest, unlimited pool; row edges and tiles flush, tap targets, raw text, `layout_check` without findings.
