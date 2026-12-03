# Plans in the app

> Entry P1 of the company plan ([firm-blueprint.md](firm-blueprint.md), section 4.5, decision AD-8). Behind the master
> switch `AIWERKSTATT_FIRM` and the area switch `AIWERKSTATT_FIRM_PLANS` (default on while the master switch is on). With
> the master switch off nothing here runs: the routes answer 404, the `firm-plans` job is skipped, no plan table is created.

## What it is

The `projectplan/2` engine of `scripts/chain/projectplan.py` (see [chain.md](chain.md)) runs inside the app. It is the same
code: `backend/firm/plans.py` loads it as a library (from `scripts/chain` in the repository, from `chainlib/` in the image)
and puts two things under it: the database instead of files, and an internal task function instead of a chain token. The
command line tool and its tests are unchanged, both ways of working side by side keep the same plan format.

A plan is **never run without a human approval**. A draft is data only; a file in the drafts folder, a Chief token and the
command line can only create drafts.

## The view (`#/plans`, entry P2)

Admins find the area "Plans" in the navigation (behind the master switch and `AIWERKSTATT_FIRM_PLANS`; members and guests get a
short note and no data, because the routes are admin-only).

* **List** (`#/plans`): one card per plan with its state (draft, active, paused, withdrawn), who drafted it, hours in total
  and still ahead, a progress bar (entries done, options not counted) and the plan priority. Above the cards the **reserve**:
  hours the switched-on slots stay busy with the approved plans against the warning horizon; below it the line turns into a
  warning. Filter chips per state with counts. Running plans come first, then by priority.
* **Detail** (`#/plans/<name>`): facts (hours, dry run, priority, who approved and when, short hash), actions, the entry table,
  the time line and the comparison.
  * *Actions (admin).* Approve (draft or withdrawn plan) asks for your own PIN and sends the hash of the text on screen: a plan
    rewritten in between is refused (409). Pause and resume, withdraw (optional reason), delete (draft or withdrawn plan only), plan
    priority 1 to 9. With the sign-in security area on, the fresh-confirmation dialog of [sign-in-security.md](sign-in-security.md)
    comes on top. Held options have a "Switch on" button.
  * *Entry table.* ID, title, tier (model family and effort, never the full model id), hours, dependencies and state. Below
    700 px the table is one card per entry.
  * *Time line.* One bar per entry from the **simulation of the engine** (`simulate()` of the plan script: dependencies, one entry
    per track at a time, `n` parallel slots; options stay out). The slot choice asks the schedule route again, so "what if there
    were four slots" is answered by the engine, not by the browser. If the measured pace differs from 1, the real-time estimate
    is shown next to it.
  * *Draft against approved.* The text of a plan is stored when it is approved (`plan_approved`). While a draft or a withdrawn
    plan is open, the view lists entries added, removed and changed (title, tier, hours, dependencies, option, release, ...) and
    changes of the plan itself. Rewritten instructions show only as a line count, the text never leaves the server here.
* **Who drafted it**: `drafted_kind` is `chief` (a Chief token), `folder` (drafts folder), `cli` or `human`; a label only,
  approval never depends on it.

## Life of a plan

```
draft ──approve (admin + PIN + hash)──▶ approved ──withdraw──▶ withdrawn ──approve again──▶ approved
  ▲                                       │  ▲
  └── save again (new hash)               ▼  │ resume
                                        paused
```

| Step | Who | Effect |
| --- | --- | --- |
| **Draft** | admin, Chief token, drafts folder, `python -m firm.plans import <file>` | Validated like the CLI (`validate_plan`), stored with its SHA-256 (hash of the canonical text), author and time. Saving again replaces a draft and changes the hash. An approved plan is never replaced (withdraw it first or take another name). At most 100 drafts, 512 KB each. |
| **Approve** | admin session only | Needs `confirm` = the admin's own PIN (checked now, five wrong tries lock it for ten minutes) and `sha256` = the hash of the draft that was looked at. A draft rewritten in between answers 409. Freezes hash, who and when in the table and the audit chain. Without the confirmation: 403. No token can approve. |
| **Pause / resume** | admin | A paused plan files nothing new; running entries go on. |
| **Withdraw** | admin | The approval is taken back: running entries go on, nothing new starts. The plan stays visible as `withdrawn` and can be approved again (same text, new confirmation). |
| **Plan priority** | admin | 1 (first) to 9, default 5; the worker walks the plans in this order. |
| **Option** | admin | Entries marked `optional` stay held until switched on (`plan-entries/option`). |
| **Done / retry** | admin | Hand controls on one entry (`<plan>:<project>/<ID>`): mark finished, or allow a stopped, stuck or failed entry again. |
| **Waves** | in the plan | An entry may depend on `<plan>:<project>/<ID>` of another plan. It waits until that entry is finished; the view lists every plan a plan waits for (`waves`: plan, known, state) so a dependency on a plan that does not exist (yet) is visible. |

Every step writes a line into the audit chain (`plans.draft`, `plans.approve`, `plans.withdraw`, `plans.pause`,
`plans.resume`, `plans.priority`, `plans.option|done|retry`, `plans.horizon`) and an event (`plans.*`) on the event bus.

## The worker

The `firm` worker runs the job `firm-plans` every minute (register entry `firm-plans`, kill switch file
`data/firm/OFF-firm-plans`). One round: import new drafts from `data/firm/plans/drafts/*.json` (result per file in
`<file>.result`; an unchanged file is not read again, so an edit in the app stays), read finished entries, file every ready
entry, measure, warn. Filing goes through `engine.create_thread` with origin `plan:firm`; plan tasks run like coordinator
tasks (no review gate, because an admin approved the plan). The task title carries the prefix `Project plan · `.

Before every round the approved text is compared with the hash frozen at the approval; a text that does not match is
skipped (log entry `plan_hash_mismatch`), so only exactly what was approved can run.

What holds an entry back is only a real dependency, pause, withdrawal, the previous entry of the same track, the release
way of the repository and the kill switches (same rules as the CLI, see chain.md). The state of the engine lives in the
tables `plan_entry_state` (one row per entry) and `plan_meta` (filing log, pace measurements, runway warning, idle minutes,
settings). The web process and the worker share one lock file (`data/firm/projectplans/lock`), so two processes never
change the state at once; a second round finds the filed entries and files nothing twice.

## Runway and pace

* **Pace per model.** The pace factor of a model family (haiku, sonnet, opus) is the median of real slot time against plan
  hours over the newest eight finished entries. The real start comes from `started` of the task (first real run start,
  not the queue entry). Fewer than three measurements: the family inherits "all", else 1.0. Quick proofs (under five
  minutes), hangs and entries without a real start are no measurements.
* **Horizon.** The runway is the remaining plan hours of all approved, not paused plans times the pace factor, divided by
  the worker slots that are switched on (`AIWERKSTATT_MAX_PARALLEL_RUNS` and the pool switch). It warns once below the
  **horizon** (setting `horizon_h`, 1 to 240 hours, default **24**) and is armed again only above 1.5 times the horizon.
  A **running entry counts only with the time it still needs** (its pace-corrected hours minus what it already ran, never
  below zero). The warning is the event `plans.runway`; the scripts keep their fixed 6 hours and the optional
  notification command unless a horizon is passed.

## API

All routes answer **404 while the master switch or `AIWERKSTATT_FIRM_PLANS` is off**, before any sign-in check.

| Route | Who | Answer |
| --- | --- | --- |
| `GET /api/firm/plans` | admin, coordinator token, Chief token | status of the engine (`projectplan-status/1`) plus per plan `sha256`, `state`, `drafted_by`, `approved_by`, `approved_at`, `waves`, and `settings` |
| `GET /api/firm/plans/<name>` | same | `{name, state, sha256, drafted_by, ..., plan}` (the plan text) |
| `GET /api/firm/plans/<name>/schedule?slots=1..16` | same | the dry schedule: `{slots, slots_on, end_h, sum_h, pace_factor, entries: [{key, project, id, track, title, hours, optional, model, effort, priority, depends_on, start_h, end_h}], unscheduled}`; options and entries that never start have `start_h` null; 400 for a slot count that is not a number, 404 for an unknown plan |
| `GET /api/firm/plans/<name>/diff` | same | `{name, state, sha256, has_base, base_sha256, base_approved_by, base_approved_at, diff}`; `diff` = `{same, plan: [{field, old, new}], added, removed, changed: [{key, fields}], hours: {old, new}}`, `null` while the plan was never approved; never contains instruction text |
| `POST /api/firm/plans-validate` | admin, Chief token | `{plan}` checked, nothing stored: `{ok, errors, tasks, sum_h, dry_run_h, sha256}` |
| `POST /api/firm/plans` | admin, Chief token | `{plan}` (object or JSON text) stored as a draft: `{name, sha256, state}` |
| `DELETE /api/firm/plans/<name>` | admin | deletes a draft or withdrawn plan (not an approved one) |
| `POST /api/firm/plans/<name>/approve` | admin session | `{confirm, sha256}`; 403 without or with a wrong PIN, 400 without the hash, 409 for a changed draft, 429 after five wrong PINs |
| `POST /api/firm/plans/<name>/withdraw` | admin session | `{reason}` |
| `POST /api/firm/plans/<name>/pause`, `/resume` | admin session | |
| `POST /api/firm/plans/<name>/priority` | admin session | `{value}` 1-9 |
| `POST /api/firm/plan-entries/<option\|done\|retry>` | admin session | `{target: "<plan>:<project>/<ID>", reason}` |
| `GET/POST /api/firm/plans-settings` | admin session | `{horizon_h}` |

Members get 403, anonymous callers 401, and every other token profile 401. Errors of a plan answer 400 with the reason.

## Token profile `chief`

`python3 service_token.py create <name> --profile chief` makes a token for the Chief agent. It may read projects, tasks,
plans, the service register and the event feed, and it may **write plan drafts** (own hourly limit
`AIWERKSTATT_CHIEF_RATE`, default 30). It can never approve, pause, withdraw, change a priority, an option or a setting,
create or comment on tasks, publish or release; every such route answers 401 for it. More rights of the Chief (tasks,
follow-ups, proposals) come with the Chief entries of the blueprint.

## Settings and files

| Name | Meaning |
| --- | --- |
| `AIWERKSTATT_FIRM_PLANS` | area switch (default on) |
| `AIWERKSTATT_CHAIN_PLAN_EXCLUDED` | comma separated project ids no plan may touch (also for drafts) |
| `AIWERKSTATT_MAX_PARALLEL_RUNS` | worker slots for the runway (the `firm` container gets the same value as `web`) |
| `AIWERKSTATT_CHIEF_RATE` | hourly draft limit of a Chief token |
| `data/firm/plans/drafts/*.json` | drafts to import (never approved by a file) |
| `data/firm/OFF-firm-plans` | kill switch of the job; `data/firm/KILL` and `data/firm/projectplans/OFF` hold every filing |

## Tests

`cd backend && python3 -m unittest tests.test_plans_service` (engine = the script module, drafts, approval with frozen hash
and the 403/409/429 cases, withdraw and re-approval, filing order, state across two engine objects, pause, options, hand
controls, priority, waves, kill switch, pace per model from the real start, horizon and one-shot warning, running entry with
its rest, the worker job and its switches, one run with the real internal task function, every role and token profile
on every route). The engine itself stays covered by `python3 -m unittest discover -s scripts/chain`. The view adds the class `View` (author kind, the kept base, the comparison of a
redrafted plan, instructions only as a line count, the schedule per slot count) and the routes `schedule` and `diff` in `Api_`
(every role and token profile). Frontend rules: `node --test frontend/tests/plans.test.mjs`; walk-through
`python3 scripts/plans_rundgang.py --out OUT` (fixture, no backend; layout measured by `scripts/layout_check.py`).
