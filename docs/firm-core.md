# Company core: event bus, service register, audit chain, `firm` worker, master switch

> First building block of the company features ([firm-blueprint.md](firm-blueprint.md), entry K1; decisions AD-2,
> AD-3, AD-11; sections 6 and 7). **Everything is off by default.** With `AIWERKSTATT_FIRM=off` the app behaves exactly
> as before: the new routes answer 404, nothing writes the new tables, the `firm` container only refreshes a heartbeat file.

## Switches

| Variable | Values | Default | Effect |
| --- | --- | --- | --- |
| `AIWERKSTATT_FIRM` | `off`, `on` | `off` | master switch for every company feature |
| `AIWERKSTATT_FIRM_EVENTS` | `on`, `off` | `on` | event bus (only while the master switch is on) |
| `AIWERKSTATT_FIRM_REGISTER` | `on`, `off` | `on` | service register |
| `AIWERKSTATT_FIRM_AUDIT` | `on`, `off` | `on` | audit chain |
| `AIWERKSTATT_FIRM_ACCOUNTS` | `on`, `off` | `on` | provider accounts and token metering ([provider accounts](provider-accounts.md)) |
| `AIWERKSTATT_FIRM_UPDATE_WATCH` | `on`, `off` | `on` | update watch of opted-in containers ([update watch](update-watch.md)) |
| `AIWERKSTATT_FIRM_TRAINS` | `on`, `off` | `on` | release train per repo ([release train](release-train.md)) |
| `AIWERKSTATT_FIRM_BOOK` | `on`, `off` | `on` | decision register and request book ([firm-book.md](firm-book.md)) |
| `AIWERKSTATT_FIRM_QUOTA` | `on`, `off` | `on` | one quota controller per provider account ([quota per account](quota-accounts.md)) |
| `AIWERKSTATT_FIRM_TIERS` | `on`, `off` | `on` | tier policy: task class to model and effort per provider ([quota per account](quota-accounts.md)) |
| `AIWERKSTATT_FIRM_PLANS` | `on`, `off` | `on` | plans in the app ([firm-plans.md](firm-plans.md)) |
| `AIWERKSTATT_FIRM_NOTIFY` | `on`, `off` | `on` | notifier with levels A to D, quiet hours and a webhook, push or mail channel ([notifications](notify.md)) |
| `AIWERKSTATT_FIRM_REPORTS` | `on`, `off` | `on` | night report from every registered section ([notifications](notify.md)) |
| `AIWERKSTATT_FIRM_ISSUES` | `on`, `off` | `on` | issue watch of the operator's own repos ([issue watch](issue-watch.md)) |
| `AIWERKSTATT_FIRM_FLOW` | `on`, `off` | `on` | flow and capacity views ([firm-flow.md](firm-flow.md)) |
| `AIWERKSTATT_FIRM_SECRETS` | `on`, `off` | `on` | secret washing of chat, live feed, knowledge and events; write-only credential mask ([secret-mask.md](secret-mask.md)) |
| `AIWERKSTATT_FIRM_KNOWLEDGE` | `on`, `off` | `on` | knowledge store: markdown files as the source, index with search, links and revisions, file watcher job `firm-knowledge` ([knowledge-store.md](knowledge-store.md)) |
| `AIWERKSTATT_FIRM_CHIEF` | `on`, `off` | `on` | Chief agent: system project that wakes per event batch, nightly compaction, modes off/observer/leading, job `chief` ([chief-runtime.md](chief-runtime.md)) |
| `AIWERKSTATT_FIRM_SECURITY` | `on`, `off` | `on` | sign-in security: guest role, second factor, fresh confirmation, CSRF, rate limits ([sign-in-security.md](sign-in-security.md)) |
| `AIWERKSTATT_FIRM_TICK` | seconds | `30` | pause between two rounds of the `firm` worker |
| `AIWERKSTATT_BACKGROUND` | `on`, `off` | `on` | `off` = `import app` starts no background thread (for tests) |

Set them in `.env`; both `web` and `firm` read the same values. An area switch alone never turns anything on.
`GET /api/me` carries `firm: {on, env, features}` for the user interface; `features` lists every area with its key,
English title, translation key (`firm.feature.<key>`), variable name and state, and is empty while the master switch is off.

## Package `backend/firm/`

Standard library only (the worker imports it without Flask or Docker).

| Module | Purpose |
| --- | --- |
| `switches.py` | master switch, area switches, feature list |
| `store.py` | SQLite access for two processes: WAL, 15 s busy timeout, `BEGIN IMMEDIATE` for cross-process writes, lazy idempotent migration |
| `events.py` | `emit(kind, payload)`, `claim(consumer)`, `ack(consumer, ids)`, read-only `since(after_id)`, `prune(days=30)` |
| `register.py` | `announce`, `beat`, `entries`, kill switch files `OFF-<name>` (CLI `python -m firm.register list|off|on`) |
| `audit.py` | `append(actor, action, target, detail)`, `verify()` (CLI `python -m firm.audit verify`, exit 0 intact / 1 broken) |
| `accounts.py` | provider accounts, token ledger, budget windows, price table ([provider accounts](provider-accounts.md)) |
| `release_train.py`, `forge.py`, `mirror.py` | repo register, gate, release trains, forge and git adapters ([release train](release-train.md)) |
| `tiers.py` | tier policy: task class to model and effort per provider ([quota per account](quota-accounts.md)) |
| `plans.py` | plans in the app: the `projectplan/2` engine on the database ([firm-plans.md](firm-plans.md)) |
| `notify.py`, `night_report.py`, `report_sources.py`, `wash.py` | notifier, night report with its section register, built-in sections, washing of outgoing text ([notifications](notify.md)) |
| `issue_watch.py` | issue watch: cases, reporters by numeric id, ledger, duplicate guard, stages, deadlines ([issue watch](issue-watch.md)); forge calls in `forge.py` |
| `worker.py` | the `firm` worker (`python -m firm.worker`, `--once`, `--health`) |

### Event bus (table `firm_events`)

- `emit` stores one event (kind: lower-case slug up to 64 characters; payload: JSON object up to 64 KB) and returns its
  id. Switched off, it returns `None` and does not even open the database.
- `claim(consumer, limit, lease_s=60)` hands out open events, oldest first, under the database write lock. Two readers,
  also in two processes, never receive the same event.
- `ack(consumer, ids)` closes events for good. Only the reader holding the claim can acknowledge; a second ack changes
  nothing; an acknowledged event is never handed out again.
- A claim that is not acknowledged before its lease ends (the reader crashed) goes to the next reader. So delivery is
  exactly once for every acknowledged event; only an unconfirmed event is delivered again, after its lease.
- Retention: events older than 30 days are deleted (acknowledged or not); the worker runs it every hour.

### Service register (table `service_register`)

Each background service announces itself: `name` (slug), `title`, `purpose`, `switch` (the area it depends on), period;
every run reports `state` (`idle`, `ok`, `running`, `error`, `off`), `last_run`, `next_run` and a one-line `detail`.
`entries()` adds `off` (kill switch file present), `switch_on` and `stale` (next run overdue by more than one period,
at least a minute). The company view (entry F1) shows this list.

**Kill switch:** while `<data>/firm/OFF-<name>` exists the service skips its work and reports `off`. It works without the
app (create the file on the data volume) and survives restarts; `python -m firm.register off|on <name>` writes an audit line.

### Audit chain (table `audit_log`)

Each line stores `hash = sha256(prev_hash, id, ts, actor, action, target, detail)`; the first line links to 64 zeros.
Database triggers refuse `UPDATE` and `DELETE`. The newest id and hash are also written to `<data>/firm/audit-head.json`
inside the same write transaction, so removing the newest lines is detected too. `verify()` reports the first broken
line and the reason (changed line, missing line, broken link, removed tail, missing anchor).

**Limit:** whoever can write both the database file and the anchor file can rewrite the whole chain consistently. The
chain reveals accidental or partial manipulation and anything done through SQL alone; keep an external copy of
`audit-head.json` for stronger evidence.

Recorded so far: worker start and stop, kill switch changes, and the sign-in security steps (sign-ins, factors, roles, used confirmations; see sign-in-security.md). Later entries (settings, Chief proposals) add their
own actions.

## The `firm` container

Same image as `web`, own entry point, defined in `docker-compose.yml`:

- shares only the `data` volume with `web` (SQLite in WAL mode, short write locks of the other process are waited for);
- no port, no other volume, never the Docker socket; Docker only through the socket proxy (`DOCKER_HOST`), used by the
  update watch alone and only while its area is on ([update watch](update-watch.md));
- health check `python -m firm.worker --health` (heartbeat file `<data>/firm/worker.alive` younger than three ticks);
- jobs today: `firm-worker` (heartbeat in the register, every tick), `firm-events-retention` (every hour), `update-watch`
  (every minute, [update watch](update-watch.md)), `firm-book-deadlines` (every 15 minutes, [firm-book.md](firm-book.md)) and
  `firm-plans` (project plans, every minute, [firm-plans.md](firm-plans.md)) and `issue-watch` (every minute, each repo at
  its poll period, [issue watch](issue-watch.md)) and `chief` (every tick, [chief-runtime.md](chief-runtime.md)). Each job
  is skipped while its area switch is off or its kill switch file exists; a failing job is reported as `error` with the
  first line of the message and never stops the worker;
- SIGTERM stops it cleanly (`docker compose stop firm`).

The launchers start it with the rest (`docker compose up -d --build`); the one-click update rebuilds and recreates it
together with `web` (see [updater.md](updater.md)).

## API

All routes answer **404 while the master switch or their area switch is off**, before any sign-in check.

| Route | Who | Answer |
| --- | --- | --- |
| `GET /api/firm/register` | admin, coordinator token (read) | `{services: [...], features: [...]}` |
| `GET /api/firm/events?since=<id>&limit=<1-500>&kind=<kind>` | admin, coordinator token (read) | `{events: [...], next, stats}`; never claims or acknowledges |
| `GET /api/firm/audit/verify` | admin (signed in) | `{ok, count, first_bad, reason, head}` |

Members get 403, anonymous callers and other token profiles 401.

## Tests

`cd backend && python3 -m unittest tests.test_firm_core` — switches, idempotent migration (twice, next to the app
schema, four processes at once), event bus (validation, claim/ack, lease expiry, read-only feed, retention, **two reader
processes on 300 events: each event exactly once**), audit chain (triggers, changed/recomputed/deleted line, removed
tail, missing anchor, CLI), register (slugs, stale, kill switch with audit), worker (off = heartbeat only and no
database, jobs, kill and area switch, failing job, SIGTERM), `import app` without background threads, API (404 while
off, roles, coordinator token read only, GET only), compose service and updater coverage.
