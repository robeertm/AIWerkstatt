# Issue watch

> Building blocks I1 (core) and I2 (flow) of the company features ([firm-blueprint.md](firm-blueprint.md), section 4.6, decision AD-9). Part of
> the company core ([firm-core.md](firm-core.md)): off unless `AIWERKSTATT_FIRM=on`, plus its own area switch
> `AIWERKSTATT_FIRM_ISSUES` (default on while the master switch is on). With the master switch off every route answers 404,
> the worker job does nothing and the interface shows nothing.
> The view is described in [firm-issues-view.md](firm-issues-view.md) (I3).
> The flow (I2) is described in [Flow (I2)](#flow-i2): sandboxed analysis, urgent task, final reply only with a proof in
> a published release, exactly one AI footer, close last.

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
2. the watch itself creates a draft (interim answer after an analysis, final reply after a proof, close after the final
   reply), the reporter has `trusted` and `alone`, the stage allows `trusted_alone`, the case is not odd **and** the flow
   rules below allow the post.

The Chief only drafts (route `POST /api/firm/chief/issues/<id>/draft`, `aiw issue draft`); its drafts always wait for a
click, whatever the policy says.

Every post is washed first (credentials removed, see `firm/wash.py`) and ends with **exactly one** footer saying it was
prepared with AI assistance. The wording depends on the way: approved by a person ("reviewed by a maintainer before
posting") or posted alone ("posted automatically on behalf of the maintainers"). Any footer already in the text (typed,
pasted or proposed by a model) is removed before the one footer is added. A failed post keeps the draft as `failed` and
can be approved again.

## Flow (I2)

| Step | Rule |
| --- | --- |
| Analysis | Runs as its own runner in the hidden system project `_issues`, one at a time. The runner gets a **read-only snapshot** of the repo (made outside the sandbox from a shallow mirror, root-owned files with mode 0444, no links, no files over 2 MB, no history), the issue text and comments as fenced data, and nothing else: no volumes, no forge token, no app token, all capabilities dropped, network only towards the provider API (`AIWERKSTATT_ISSUE_ANALYSIS_NETWORK`). The agent may only read (`Read`, `Grep`, `Glob`; edits, shell, web and sub-agents are refused). Only adapters that can enforce this run it: providers that cannot (they would run with write rights) are refused. Its output is copied out of the container and only the files of its own thread are taken over. |
| Result | One JSON block: classification (`bug`, `feature`, `question`, `docs`, `duplicate`, `invalid`, `support`, `other`), summary, task proposal, reply proposal, open question, fix file and fix text. Every field is washed and cut; a fix path with `..` or an absolute path is dropped. The result is a **proposal**: it never acts on its own. An open question raises `issue.analysis.question` (level B). |
| When | `AIWERKSTATT_ISSUE_ANALYSIS`: `trusted` (default; new cases of trusted reporters are analysed by themselves), `all` or `manual` (only by the button / `POST …/analyse`). Odd cases are only analysed on request. |
| Task | An admin files the task proposal (`{"from_analysis": true}`), or the watch files it alone when the reporter runs alone and the `task` stage allows it. The task text is a fixed instruction with the analysis as a fenced data block, never the raw issue text. Every issue task is **urgent** in the queue; the duplicate guard of I1 applies. |
| Interim answer | The analysis' reply proposal becomes an interim draft (posted alone only under the rules above). Interim answers are allowed at any time. |
| Proof | The final reply needs a proof: a **published** release (not a draft, not a pre-release) of the repo whose archive (the release train's archive asset, else the source archive of the tag) contains the fix text in the fix file. The archive is unpacked with the release train's safe unpacking. Fix file and text come from the analysis or an admin (`PUT …/fix`). The watch checks new tags by itself (at most every 15 minutes per case); an admin can check a version at once (`POST …/proof`). Instead of a release a **person** may record "no released change needed" with a reason of at least ten characters (never the watch, never the Chief). A passed proof moves the case to `reply` and prepares the final reply as a draft. |
| Final reply | Refused (409) without an accepted proof, also when approved by hand. When it is posted the case gets `final_at`. |
| Close | Refused until the final reply was posted; then the watch prepares exactly one close draft per case (posted alone only under the rules above). |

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
| `AIWERKSTATT_ISSUE_ANALYSIS` | `trusted` | which new cases are analysed by themselves: `trusted`, `all`, `manual` |
| `AIWERKSTATT_ISSUE_ANALYSIS_NETWORK` | `bridge` | docker network of the analysis runner; point it at a network that only reaches the provider API |
| `AIWERKSTATT_ISSUE_ANALYSIS_PROVIDER` | newest project's provider if it can run read-only, else `claude` | provider of the analysis (only read-only capable ones run; others are refused) |
| `AIWERKSTATT_ISSUE_ANALYSIS_MODEL` / `_EFFORT` | provider default | model and effort of the analysis |

Kill switch: the file `<data>/firm/OFF-issue-watch` stops the worker job (see [firm-core.md](firm-core.md)).

## API

All routes answer 404 while the switches are off.

| Route | Who | Purpose |
| --- | --- | --- |
| `GET /api/firm/issues` | admin, coordinator token, Chief token | overview, repos (no ETags), token fingerprints, policy, `footer`, `now`, cases (with `reporter_trusted`, `reporter_alone`) (`repo`, `state`, `stage`, `open=1`, `limit`, `offset`) |
| `GET /api/firm/issues/cases/<id>` | admin, coordinator token, Chief token | one case with reporter, tasks, drafts (with `kind` interim/final/close and `way`), ledger, `may_act_alone` per stage, `analysis` (newest), `proofs`, `proof` (accepted), `analysis_mode`, `footers` |
| `GET /api/firm/issues/reporters` | admin, coordinator token | reporters (`trusted=1`), each with its ledger counts and `open_cases` |
| `GET /api/firm/issues/ledger` | admin, coordinator token | ledger rows (`forge`, `user_id`, `repo`) |
| `PUT /api/firm/issues/repos/<id>` | admin | watch a repo: `{"remote": "owner/name", "forge_url": "https://…", "project": "<app project>", "poll_s": 600, "enabled": true}`; `<id>` is the remote in lower case with `/` as `-` |
| `DELETE /api/firm/issues/repos/<id>` | admin | stop watching |
| `PUT` / `DELETE /api/firm/issues/forges/<host>/token` | admin | store or remove the forge token (write-only) |
| `PUT /api/firm/issues/reporters/<host>/<numeric id>` | admin | `{"trusted": bool, "alone": bool, "note": "…"}` |
| `PUT /api/firm/issues/policy` | admin | `{"reply": "trusted_alone", …}` |
| `POST /api/firm/issues/cases/<id>/stage` | admin | `{"stage": "build"}` (forward only, else 409) |
| `POST /api/firm/issues/cases/<id>/task` | admin | `{"title": "…", "text": "…"}` or `{"from_analysis": true}`: files the one (urgent) task of this issue in the repo's project, or adds the text as a follow-up note (`duplicate: true`) |
| `POST /api/firm/issues/cases/<id>/analyse` | admin | start the sandboxed analysis now (202; 409 while one runs or when the issue is closed) |
| `PUT /api/firm/issues/cases/<id>/fix` | admin | `{"path": "src/x.py", "pattern": "one literal line"}`: what a release with the fix contains |
| `POST /api/firm/issues/cases/<id>/proof` | admin | `{"version": "1.4.2"}` or `{"tag": "v1.4.2"}` (+ optional `path`, `pattern`): check the published release; `{"no_fix": true, "reason": "…"}`: no released change needed. Answers `{proof, draft, case}` |
| `POST /api/firm/chief/issues/<id>/draft` | Chief token only | `{"stage": "…", "body": "…", "action": "comment" or "close"}`: a draft that always waits for a click |
| `POST /api/firm/issues/cases/<id>/drafts` | admin | `{"stage": "reply", "body": "…", "action": "comment" or "close"}` |
| `POST /api/firm/issues/drafts/<id>/decide` | admin, fresh confirmation `issue.post` | `{"approve": true}` posts, `false` rejects |
| `POST /api/firm/issues/repos/<id>/poll` | admin | read now; `{"reconcile": true}` re-reads the whole listing |

No token profile reaches a write route. The task text is what the admin wrote, never the raw issue text.

## Events

`issue.case.new`, `issue.case.odd`, `issue.case.stage`, `issue.task.filed`, `issue.task.followup`, `issue.draft.posted`,
`issue.draft.failed`, `issue.deadline.escalated`, `issue.deadline.overdue`, `issue.rate_limited`, `issue.ledger.healed`,
`issue.analysis.started` (D), `issue.analysis.done` (C), `issue.analysis.question` (B), `issue.analysis.failed` (B),
`issue.proof.found` (C), `issue.proof.missing` (C), `issue.final.posted` (C). The Chief is woken by `issue.*` events and may
draft an answer; it never posts.
The notifier sends an overdue answer at once (level A), an escalation, an odd case or a failed post bundled (B), the rest
into the report only (C). The night report has a section "Issues" (overdue answers first, then cases that need a person and
drafts that wait for a click).

## Data

Tables in the app's database (`firm/store.py`): `issue_repos`, `issue_cases`, `reporters`, `reporter_ledger`,
`issue_tasks` (+ `issue_task_notes`), `issue_drafts` (+ `kind`, `way`, `proof_id`), `issue_policy`, `issue_analyses`
(at most one open analysis per case), `issue_proofs` (every check, passed or not); `issue_cases` gained `fix_path`,
`fix_pattern`, `proof_id`, `final_at`, `proof_seen_tag`, `proof_checked_at`. Snapshots and mirrors live under
`<data>/firm/issue-analysis/`. The identity of the token's own account is kept in
`firm_kv`.

## Tests

`cd backend && python3 -m unittest tests.test_issue_watch_core` runs against a stand-in forge on 127.0.0.1: ETag and 304,
rate-limit pause and resume, outage in the middle of a listing, reconcile, page cap, token only as a header, numeric id,
odd cases and approval levels, the fence, the duplicate guard (also six parallel attempts), drafts, deadlines and the routes.

`cd backend && python3 -m unittest tests.test_issue_watch_flow` covers the flow: exactly one footer per way (also when
the text already carries one), a final reply without a proof refused (also by hand), a release that is a draft, a
pre-release, without the file or without the text refused, "no fix needed" only from a person, close only after the final
reply, posting alone only with the reporter's switch and the stage policy, the analysis runner without volumes, forge
token or app token and with read-only tools and a root-owned read-only snapshot, read-only refused by adapters that cannot
enforce it, the urgent task, the Chief's drafts that never post, and everything off with the switch.
