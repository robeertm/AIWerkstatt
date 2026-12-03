# Issue watch (core)

> Building block I1 of the company features ([firm-blueprint.md](firm-blueprint.md), section 4.6, decision AD-9). Part of
> the company core ([firm-core.md](firm-core.md)): off unless `AIWERKSTATT_FIRM=on`, plus its own area switch
> `AIWERKSTATT_FIRM_ISSUES` (default on while the master switch is on). With the master switch off every route answers 404,
> the worker job does nothing and the interface shows nothing.
> The view is described in [firm-issues-view.md](firm-issues-view.md) (I3).
> Still to come: sandboxed analysis, filing the urgent task and the final reply with proof (I2).

The issue watch keeps an eye on the issues and pull requests of **your own** repositories on a forge and turns them into
cases. It never answers on its own: by default every post needs a click by an admin.

## What it does

| Part | Rule |
| --- | --- |
| Polling | Issues (pull requests come with them) and issue comments of every watched repo, every 10 minutes by default. Each list call sends the last `ETag` as `If-None-Match`; an unchanged repo answers 304, which does not count against the forge's rate limit and still counts as a confirmed poll. |
| Rate limit | The rate-limit headers are read on every answer. Below 50 remaining calls, or when the forge answers 403/429 with "wait", the repo pauses until the forge's reset time. Nothing is called while paused. |
| Cursor | The `since` cursor moves only after a whole listing went through. An outage in the middle of a round loses nothing: what was read is kept (everything is idempotent) and the rest is read at the next round. |
| Cases | One case per `repo#number`, kind `issue` or `pr`, with stage, forge state, reporter, "odd" reasons and answer deadline. |
| Reporters | Identified by the forge's **numeric user id**. A renamed account keeps its trust; another account that takes over an old login gets none. `trusted` and `alone` are off by default; only an admin sets them, and `alone` needs `trusted`. |
| Ledger | Every contribution is one row: issue or pull request opened, edited (body changed), closed, reopened, comment, comment edited. Each row has a unique source key, so reading something twice never counts twice. The watch's own comments are answers, not contributions. |
| Reconcile | Once a day per repo the full listing is read again and fills anything a poll missed (self-healing). The number of added rows is announced as `issue.ledger.healed`. |
| Duplicate guard | At most **one open task per `repo#number`** (partial unique index in the database). A second attempt becomes a follow-up note on the open task. When the task's thread ends, a new task may start. |
| Stages | `analysis` → `task` → `build` → `release` → `reply` → `close` (→ `done`), forward only. Filing the task moves a case from `analysis` to `task`. |
| Approval level | Per stage: `draft` (default: a human clicks every post) or `trusted_alone` (a reporter with `trusted` **and** `alone` may get the post without a click). A case marked odd never runs alone. |
| Deadlines | First answer: 24 hours for trusted reporters, none for others unless you set a window. Once three quarters of the window are gone the case is escalated once (`issue.deadline.escalated`); when it is overdue, one event (`issue.deadline.overdue`). Both are bundled per round. Issues opened by members of the repo have no deadline. |
| Odd cases | Credentials, money, legal matters, security reports, prompt injection, an odd tone, and every pull request (it carries code) mark the case `human_required` for good. A later comment can make a case odd; nothing makes it ordinary again. |
| Untrusted text | Issue text is data. `fence()` wraps it for any prompt between two markers that carry a fresh random value; the text cannot close the block, and any copy of the markers inside the text is removed. |

## Posting

The only ways anything reaches the forge:

1. an admin approves a draft (`POST /api/firm/issues/drafts/<id>/decide` with `{"approve": true}`), or
2. an automatic writer (the Chief, later) creates a draft and `may_act_alone` allows it for this case and stage.

Every post is washed first (credentials removed, see `firm/wash.py`) and ends with a short footer saying it was prepared
with AI assistance. A failed post keeps the draft as `failed` and can be approved again.

## Forge token

The forge token is **write-only**: `PUT /api/firm/issues/forges/<host>/token` stores it, no route returns it, the overview
shows a short fingerprint. It is only ever sent as the `Authorization` header of an HTTPS request, never in an address, a
command line or a log. Give it the smallest scope that works: issues read and write and pull requests read on the watched
repos (contents read is enough for later analysis). A classic token that announces broader scopes (for example `repo` or
`workflow`) is reported as `token_warning` on the repo. Without a token the watch reads public repos anonymously (low rate
limit) and cannot post.

## Settings

| Variable | Default | Meaning |
| --- | --- | --- |
| `AIWERKSTATT_FIRM_ISSUES` | `on` | area switch (only while `AIWERKSTATT_FIRM=on`) |
| `AIWERKSTATT_ISSUE_POLL_S` | `600` | poll period per repo in seconds (60 to 86400); a repo can carry its own `poll_s` |
| `AIWERKSTATT_ISSUE_ANSWER_H` | `24` | first-answer window in hours for trusted reporters (0 = none) |
| `AIWERKSTATT_ISSUE_ANSWER_H_OTHERS` | `0` | first-answer window for everyone else (0 = no deadline) |

Kill switch: the file `<data>/firm/OFF-issue-watch` stops the worker job (see [firm-core.md](firm-core.md)).

## API

All routes answer 404 while the switches are off.

| Route | Who | Purpose |
| --- | --- | --- |
| `GET /api/firm/issues` | admin, coordinator token | overview, repos (no ETags), token fingerprints, policy, `footer`, `now`, cases (with `reporter_trusted`, `reporter_alone`) (`repo`, `state`, `stage`, `open=1`, `limit`, `offset`) |
| `GET /api/firm/issues/cases/<id>` | admin, coordinator token | one case with reporter, tasks, drafts, ledger and `may_act_alone` per stage |
| `GET /api/firm/issues/reporters` | admin, coordinator token | reporters (`trusted=1`), each with its ledger counts |
| `GET /api/firm/issues/ledger` | admin, coordinator token | ledger rows (`forge`, `user_id`, `repo`) |
| `PUT /api/firm/issues/repos/<id>` | admin | watch a repo: `{"remote": "owner/name", "forge_url": "https://…", "project": "<app project>", "poll_s": 600, "enabled": true}`; `<id>` is the remote in lower case with `/` as `-` |
| `DELETE /api/firm/issues/repos/<id>` | admin | stop watching |
| `PUT` / `DELETE /api/firm/issues/forges/<host>/token` | admin | store or remove the forge token (write-only) |
| `PUT /api/firm/issues/reporters/<host>/<numeric id>` | admin | `{"trusted": bool, "alone": bool, "note": "…"}` |
| `PUT /api/firm/issues/policy` | admin | `{"reply": "trusted_alone", …}` |
| `POST /api/firm/issues/cases/<id>/stage` | admin | `{"stage": "build"}` (forward only, else 409) |
| `POST /api/firm/issues/cases/<id>/task` | admin | `{"title": "…", "text": "…"}`: files the one task of this issue in the repo's project, or adds the text as a follow-up note (`duplicate: true`) |
| `POST /api/firm/issues/cases/<id>/drafts` | admin | `{"stage": "reply", "body": "…", "action": "comment" or "close"}` |
| `POST /api/firm/issues/drafts/<id>/decide` | admin, fresh confirmation `issue.post` | `{"approve": true}` posts, `false` rejects |
| `POST /api/firm/issues/repos/<id>/poll` | admin | read now; `{"reconcile": true}` re-reads the whole listing |

No token profile reaches a write route. The task text is what the admin wrote, never the raw issue text.

## Events

`issue.case.new`, `issue.case.odd`, `issue.case.stage`, `issue.task.filed`, `issue.task.followup`, `issue.draft.posted`,
`issue.draft.failed`, `issue.deadline.escalated`, `issue.deadline.overdue`, `issue.rate_limited`, `issue.ledger.healed`.
The notifier sends an overdue answer at once (level A), an escalation, an odd case or a failed post bundled (B), the rest
into the report only (C). The night report has a section "Issues" (overdue answers first, then cases that need a person and
drafts that wait for a click).

## Data

Tables in the app's database (`firm/store.py`): `issue_repos`, `issue_cases`, `reporters`, `reporter_ledger`,
`issue_tasks` (+ `issue_task_notes`), `issue_drafts`, `issue_policy`. The identity of the token's own account is kept in
`firm_kv`.

## Tests

`cd backend && python3 -m unittest tests.test_issue_watch_core` runs against a stand-in forge on 127.0.0.1: ETag and 304,
rate-limit pause and resume, outage in the middle of a listing, reconcile, page cap, token only as a header, numeric id,
odd cases and approval levels, the fence, the duplicate guard (also six parallel attempts), drafts, deadlines and the routes.
