# Updates view

> Entry U3 of the company plan ([firm-blueprint.md](firm-blueprint.md), section 4.8). Behind the master switch
> `AIWERKSTATT_FIRM` and the area switch `AIWERKSTATT_FIRM_UPDATE_WATCH` (default on while the master switch is on). With the
> master switch off the page does not exist (the address shows the gallery) and the routes answer 404. The engine behind it
> is described in [update-watch.md](update-watch.md).

## The page (`#/updates`)

Admins only; members and guests see a short note and no data (the routes are admin-only, a coordinator token may read).

- **Emergency stop bar:** says whether the update watch runs. The button stops or resumes it (service `update-watch` of
  the register) and asks for the admin's own PIN, like the other emergency stops.
- **AIWerkstatt itself:** its version and whether a newer one exists. "Open the updater" opens the one-click updater dialog
  of the banner (a window event, so it works from every page). The stack is never touched by the watch.
- **Cards, one per watched container:** state, mode, installed tag, what is available (a new build of the same tag, or a
  newer tag that is only reported), mature from, last run and a one-line before/after. Filters: all, update waiting,
  trouble, observing, applying. Order: ready first, then trouble, running, maturing, the rest by name.

## Detail (`#/updates/<id>`)

Facts, actions, and the run panel: the before/after table of the chosen run (health, HTTP probe, restarts, errors per minute;
a value that got worse carries a mark, using the same rule that makes the engine roll back), the reasons for a rollback and the
protocol (events of that run). Every text of a run passes the washing net before it is shown; a credential in a registry error
reads `[redacted:<rule>]`.

## Actions (admin, each with a fresh confirmation)

| Action | Route | Rule |
| --- | --- | --- |
| Apply now | `POST /api/firm/update-watch/items/<id>/apply-now` `{digest}` | Needs a newer build that is not blocked (rolled back), skipped or held, and a container that docker compose can recreate. Skips maturity time, window and mode. Bound to the digest the person saw: if the tag moves before the worker starts, the request is dropped. Lapses after two hours. Refused while the emergency stop is on. |
| Hold | `POST .../hold` `{hold, days}` | `days` 1 to 90, none = until released. Keeps automatic updates back, withdraws a pending apply-now. |
| Skip this version | `POST .../skip` `{skip}` | Skips the build that is waiting (or the reported newer tag). A newer build is not skipped. `skip:false` takes it back. |
| Mode | `PATCH .../items/<id>` `{mode}` | `observe` or `apply` (existing route). |
| Check now | `POST .../check` `{item}` | Existing route. |

The web app only writes the request into the tables (columns `held`, `held_until`, `skipped_digest`, `skipped_tag`,
`apply_now_*` of `watch_items`, added by the migration). The firm worker starts the update in its next round, through the same
fixed executor and the same before/after check and rollback as an automatic update. All actions write audit lines
(`update_watch.apply_now`, `.hold`, `.skip`). `GET /api/firm/update-watch/runs/<id>` returns the washed protocol (admin, coordinator token).

## Tests

- `cd backend && python3 -m unittest tests.test_update_watch tests.test_access_matrix` (class `Actions` for the rules, `Api` for the routes)
- `cd frontend && node --test tests/*.test.mjs` (`updates.test.mjs`, catalog checks)
- `python3 scripts/updates_rundgang.py --out OUT` after `npm run build`: fixture walk-through (list, filter, detail, apply-now dialog,
  hold, skip, rolled-back run, emergency stop, German, empty, member), measured with `scripts/layout_check.py`.
