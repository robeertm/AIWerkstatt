# Night report and notifier (company core, entry N1)

Behind `AIWERKSTATT_FIRM` and the area switches `AIWERKSTATT_FIRM_NOTIFY` and `AIWERKSTATT_FIRM_REPORTS` (both default on
while the master switch is on). With the master switch off nothing here runs, every route answers 404 and the former command
hooks behave exactly as before. Admin settings live in `#/reports/notifier`, the reports in `#/reports`.

## Notifier

`firm/notify.py` decides when and how a message leaves. A sender hands it a message with a level:

| Level | Meaning |
| --- | --- |
| **A** | immediately; held during quiet hours (sent when they end) unless *Level A breaks quiet hours* is on |
| **B** | bundled: one message per bundle interval (default 3 hours), only outside quiet hours |
| **C** | only in the next report, never delivered on its own |
| **D** | only counted per day and source; the report shows the number |

More than three held A messages go out as one message. With the channel `none` nothing leaves; A, B and C stay visible in
the report.

**Channels (adapters):**

- `webhook`: JSON POST `{title, text, content, level, source, time, app}` to the stored address.
- `push`: plain-text POST to the stored topic address (title in the `Title` header, level A with high priority); fits the
  common push services that take a topic address.
- `smtp`: mail through a host you name (STARTTLS, TLS or plain), sender, up to five recipients, optional login.
- `none`.

Redirects are never followed, timeouts are 10 s (mail 20 s). A failed delivery is retried with back-off (1, 5, 15, 60 min,
4 h) and after six attempts marked failed; the last error text is shown in the settings.

**Credentials are write-only.** The webhook address, the topic address and the mail password are entered once in the entry
mask (`PUT /api/firm/notify/secret/<name>`), stored in the encrypted secret store, and from then on only shown as "saved".
They are never returned by any route, never written to the audit chain (only "set" or "removed") and are removed from error
texts. Quiet hours, time zone, bundle interval, report time, language of outgoing messages (en, de) and the base address for
links are plain settings.

**Washing.** Every outgoing text and every report text passes `firm/wash.py` first: control characters out, length capped,
anything that looks like a credential (token prefixes, bearer headers, `password=...`, private key blocks, long hex or mixed
strings, credentials or `token=` inside an address) replaced by `[removed]`. The patterns are broad on purpose.

**Events become messages.** The worker job `firm-notify` (every 30 s) reads new internal events with its own cursor (it
never claims events another reader needs; the first round starts at the newest event, so switching on never replays history)
and maps each kind to a level: red or stuck release trains and rollbacks are A, published releases and bundled overdue
requests are B, gate green, tag and candidates are C, everything else D; kinds ending in `.failed` or `.error` are A.
Individual kinds can be overridden in the settings (`levels`).

**Old hooks.** `AIWERKSTATT_PLAN_NOTIFY` and `AIWERKSTATT_REVIEW_NOTIFY` (a JSON list, the text on stdin) keep working. Both
go through `notify.deliver`: with the notifier on and a channel set the text goes through it as level A (washed, queued,
retried); otherwise the command runs exactly as before.

## Night report

`firm/night_report.py` builds one report per local day once its time has passed (default 05:30; a time missed because the
worker was down is caught up the same day). The window runs from the end of the previous report (at most 7 days).

**Section register.** A source announces itself with `night_report.register_section(key, title, order, fn)`.
`fn(ctx)` returns `None` (nothing to say) or `{"summary": msg, "items": [msg + level]}`. A source that is missing, switched off
or raises leaves its section out silently; the report depends on no source. Within a section items are ordered overdue,
attention, info. A message is `{code, params, text}`: the English `text` is the fallback, the app translates by `code`.

Built-in sections (`firm/report_sources.py`, order 10 to 90): tasks, releases, updates, quota, heals and stalls (service
register), open questions (requests waiting for a person), decisions due (overdue requests), other notices (level C messages
and the level D counters). Later entries (issue watch, Chief questions, plans) register their own section; overdue items of
the issue watch will list first like every overdue item.

**Storage.** One row per day in `night_reports` (sections as JSON, tick state in `report_checks`) and a markdown knowledge
document `<data>/knowledge/notes/reports/<date>.md` with front matter (`name`, `description`, `metadata.type: note`) and
every item as `- [ ] text <!-- id:... -->`; ticking in the app rewrites the document with `[x]`. At most 120 reports are kept.

After building, the report is announced once at level A (summary with counts and, with a base address set, the link), so a
report built at 05:30 inside quiet hours arrives when they end. Building by hand (`POST /api/firm/reports/run`) replaces
today's report, keeps the ticks and sends nothing.

## Routes

| Route | Who |
| --- | --- |
| `GET /api/firm/reports`, `GET /api/firm/reports/<date>` | admin, coordinator token (read only); members see nothing |
| `POST /api/firm/reports/run`, `POST /api/firm/reports/<date>/items/<id>` (`{checked}`) | admin |
| `GET|PUT /api/firm/notify`, `PUT|DELETE /api/firm/notify/secret/<name>`, `POST /api/firm/notify/test` | admin |

## Tests

`cd backend && python3 -m unittest tests.test_night_report tests.test_notify`; the frontend logic in
`frontend/tests/reports.test.mjs`; walk-through `scripts/reports_rundgang.py` (390 px and 1512 px, light and dark).
