# Setup wizard, switch page and demo company (entry E1)

Blueprint section 4.11. Everything here is for **admins** and works **while the company is off**, because it is what switches the
company on. An instance that never used it behaves exactly as before: `GET /api/me` carries no `setup` entry, no wizard opens,
no settings link is drawn and no new request is made.

## The choice in the app and the environment

`AIWERKSTATT_FIRM` and `AIWERKSTATT_FIRM_<AREA>` stay the **default of the installation**. A choice made in the app is stored in
`<data>/firm/switches.json` (beside the database, so the `web` container and the `firm` worker read the same file) and **wins
over the environment**. Without that file the environment decides, as before. The file is re-read when it changes; a missing or
broken file is no choice.

Five areas are **never changed from the app** (they carry the audit trail, the washing and the sign-in checks): `events`,
`register`, `audit`, `secrets`, `security`. The page lists them as protections, always on.

The wizard state (`pending`, `skipped`, `done`, the chosen mode, the demo marker, the emergency stop and a journal of the last
30 changes) is `<data>/firm/setup.json`. While the company is off nothing here opens the database.

## Modes

| Mode | What it does |
| --- | --- |
| **off** | The app stays as it was: projects and tasks only. |
| **simple** | The company is on; the Chief observes and proposes, people click. The watchers (issue watch, update watch, release trains, notifications) stay off until switched on. |
| **full** | Every function is on. Still nothing acts without a click. |

## Safe defaults (blueprint 4.11)

| Area | Default | Decided by |
| --- | --- | --- |
| Chief | observer | `firm.chief.DEFAULT_MODE` |
| Issue watch | every stage `draft` (a post needs a click) | `issue_watch.policy()` |
| Update watch | `observe` | first mode of `update_watch.MODES` |
| Regulator | `observe` (also written per account when the wizard finishes, unless an admin set one) | `quota_controller.MODE_DEFAULT` |
| Night report | no notifier (`channel: none`) | `notify.DEFAULTS` |

`setup.defaults_check()` reads each value from the code that decides it and the switch page shows the result; a test fails when
one of them changes. The wizard never overwrites a mode an admin chose (for example a Chief already set to leading).

## Wizard

Opens by itself once for an admin while the company is on and the state is `pending`; can be skipped at every step and opened
again from the settings page. Steps: welcome (second factor of the signed-in admin), providers (the existing dialog), mode,
budgets per account (API keys only; every account is `observe`), optional extras (full mode: a repository with a write-only
token for the issue watch, a webhook address for the notifier), summary (with the demo choice). Nothing is switched before the
last button; the request is checked completely first, so a refused request changes nothing. Existing provider keys become
accounts (`accounts.migrate_legacy`); existing projects need nothing. The old welcome tour is replaced by one that follows
the navigation while the company is on.

## Switch page

`#/settings` (a link in the header for admins): the master switch with the emergency stop, every function with plain words, the
source of its value (set here, set by the installation, default, protection), the safe defaults and the demo company. The
**emergency stop** switches the master switch off at once, needs no confirmation (it must work in a second and only ever
switches off), deletes nothing and is remembered with who and when; the page shows a banner until the company is switched on
again. With sign-in security on, finishing the wizard and every switch change ask for a fresh confirmation (purpose
`settings`). Sign-in security outlives a master switch turned off in the app (emergency stop or switch page): CSRF checks,
fresh confirmations, sign-in limits and the second factor stay on, so stopping the company is never a way around them. Only a
master switch that was never set in the app (environment or default off) gives the old sign-in back.

## Demo company

A few decisions, requests (in three states), knowledge notes and one chat conversation, in English or German by the language
of the page. No key, no model run. The ids are stored in `setup.json`; removing the demo deletes exactly those, nothing else.

## Routes

`GET /api/setup`, `POST /api/setup/apply`, `POST /api/setup/skip`, `GET /api/setup/switches`,
`PUT /api/setup/switches/<area|master>`, `POST /api/setup/emergency-stop`, `POST|DELETE /api/setup/demo`. All admin only (a
service token never reaches them); each has a line in `firm/access.py`.

## Tests

`cd backend && python3 -m unittest tests.test_setup_wizard` (stored choice, modes, safe defaults, emergency stop, demo, routes,
role table), `cd frontend && node --test tests/*.test.mjs` (`setup.test.mjs`, language checker) and the walk-through
`scripts/setup_rundgang.py` (first start on an empty data folder in English and German, then the instance with the company off).

The walk-through needs Flask for the backend: the review image of the NAS has none, so run it with `nas_rundgang.py --lokal` (Pi, load
below 15) or pass `--python` for an interpreter that has Flask and requests. It leaves the probes that expect a refusal (the company
is off: `/api/firm` answers 404) out of the page-error check.
