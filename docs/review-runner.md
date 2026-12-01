# Review runner and build/review flow (build/review split)

Agents that build should never wait for test suites: tests cost no tokens, only machine time. The build/review split
separates the two. A builder hands over *branch + commit + check commands* and is free at once; an **AI-free review
runner** executes the checks; a reviewer then decides **green** (merge, release) or **rework** (back to the builder).

This page covers both parts:

- part 1 (0.49.0): the **review runner**, a service inside the web app that runs the check commands of a handed-over commit
  in throwaway containers, with limits per target, a green cache per commit and clear job states; and the **finding format**,
  how a reviewer records the decision (file, line, photo, expected, measured, severity);
- part 2 (0.50.0): **reviewer slots** in the worker pool, the builder's **hand-off file**, the **reviewer agent** that starts by
  itself when the runner has finished, **rework back to the same builder session** with priority, **escalation** after the round
  limit, and the **flow API** plus a flow card for dashboards ([Part 2](#part-2-reviewer-slots-rework-and-the-flow)).

Everything is **off by default**. Nothing changes for an install that does not switch it on.

## Flow

```
plan (queue) ─► builder (task) ── hand-off file: commit + check commands ──► review runner (no AI, containers)
                    ▲                                                           │  prepare: extract exactly this commit
                    │                                                           │  step 1, step 2, ... (one container each)
                    │                                                           ▼
                    │                                       reviewer agent (own slot class) ──► finding
                    │                                                                            │
                    └──── rework: urgent follow-up in the SAME builder session ◄── rework ───────┤
                          (round limit reached: escalated, a human decides)                      │
                                                                       release (deploy) ◄── green ┘ ─► live
```

## Switch: off, probe, on

| Mode | Hand-off | Runner |
|---|---|---|
| `off` (default) | refused (409) | finishes jobs that are still open, starts nothing new from new hand-offs |
| `probe` | accepted while fewer than `probe_max` jobs are open (default 2) | runs them |
| `on` | always accepted | runs them |

- Default from `AIWERKSTATT_REVIEW_MODE` (`off` when unset or invalid).
- An admin switches it in the running app: `POST /api/review/runner/mode` with `{"mode": "probe", "probe_max": 2,
  "reason": "..."}` (signed-in admins only, never a token). The setting is stored in `data/review-runner.json` (a broken
  file means the environment default); every change is one JSON line in `data/review/mode.jsonl` (who, when, from, to).
- Emergency stop: while the file `data/review/OFF` exists, the runner starts no new step; running steps finish.

## Hand-off

`POST /api/review/jobs` (signed-in admin or coordinator token):

```json
{"thread_id": 42,
 "commit": "<full commit hash, git rev-parse HEAD>",
 "branch": "feature/queue",
 "checks": ["python3 -m unittest discover -s backend/tests",
            {"cmd": "cd frontend && npm ci && npm run build", "target": "online"}],
 "hint": "the queue view changed", "release": "train"}
```

- The source is the project's workspace (the workspace of the task's project must be a git repository that contains the
  commit). Only **tracked files of exactly this commit** are checked; untracked files such as `.env` never reach a check.
- 1 to 20 check commands, each up to 2000 characters, run with `sh -c` in the order given. All steps run, also after a red
  one, so the reviewer sees the full picture. Steps share the job's source folder: a later step sees what an earlier one built.
- One job per task and commit: the same commit again (also concurrently) returns the existing job (HTTP 200) while it is open
  or green. A new commit, or the same commit after rework or cancel, is the next **round** (`j<task>-r<round>`). An older open
  job of the same task is cancelled as superseded, so the runner never spends time on a stale commit.
- Answer: `201` with the new job, `200` with the existing one, `400` for a bad request, `404` for an unknown task, `409` when the
  runner is off or the probe limit is reached.

Other routes (same access): `GET /api/review/runner` (status: mode, targets with limit and busy count, running steps, counts per
phase, cache size), `GET /api/review/jobs[?open=1][&thread_id=n]`, `GET /api/review/jobs/<job>` (steps with the end of each log),
`GET /api/review/jobs/<job>/steps/<n>/log` (last 64 KB as text; step 0 is the prepare step), `POST /api/review/jobs/<job>/cancel`
(`{"reason": "..."}`), `POST /api/review/jobs/<job>/finding` (below). Writes of a coordinator token count against its hourly write limit.

## How a job runs

Everything runs in containers that the web app starts through the Docker socket proxy, like agent runs:

1. **Prepare.** A fresh named volume `aiwerkstatt-review-<job>` is created. A short container mounts the workspaces volume
   **read-only** and the job volume, and runs `git archive <commit>` into the job volume. It has no network. git never runs
   inside the web container, so repository configuration written by an agent (filters, hooks) can never execute next to the
   provider credentials. An unknown commit makes every step red with the reason "source not available".
2. **Steps.** Each step is its own container on the job volume only (never the workspaces volume): uid 10001, all capabilities
   dropped, `no-new-privileges`, the run's PID and memory limits, **no provider credentials, no Docker access**, network only if
   its target allows it. Environment: `CI=1`, `HOME=/tmp`, `AIWERKSTATT_REVIEW_JOB`, `AIWERKSTATT_REVIEW_STEP`,
   `AIWERKSTATT_REVIEW_COMMIT`. Output goes to `data/review/logs/<job>/step-<n>.log` (capped at 5 MB).
3. **Emergency stop per step.** No output for 45 minutes (`AIWERKSTATT_REVIEW_SILENCE_MIN`) or longer than 6 hours
   (`AIWERKSTATT_REVIEW_MAX_HOURS`): the container is killed and the step is red with the reason. The prepare step is capped at
   15 minutes. These catch hangs and outliers; they are not deadlines for normal work.
4. **End.** When all steps ran, the job waits for review; containers and the job volume are removed.

After a restart of the web app, steps that were running are not trusted: they wait again and the source is prepared anew.

### Targets and limits

Each step names a **target**; the runner starts a step only while fewer steps (including prepare steps) of that target run
than its limit. There is no total limit across targets. Defaults:

| Target | Limit | Network |
|---|---|---|
| `local` (default) | 1 | none (unit tests, linters, builds with vendored dependencies) |
| `online` | 1 | bridge (checks that must fetch dependencies) |

`AIWERKSTATT_REVIEW_TARGETS` replaces them as a whole (JSON object, 1-16 targets): name (`a-z`, digits, `_`, `-`), `limit` 1-16,
`network` `none|bridge`, optional `cpus` (0.1-64), `memory` (e.g. `3g`) and `image`. An invalid value keeps the defaults and is
shown as `targets_error` in the status. Rework rounds (round 2 and later) start before first rounds; otherwise first handed over,
first run.

### Images

Steps run in the agent-runner image by default (Node.js, Python, git: the toolchain the builder had), or in
`AIWERKSTATT_REVIEW_IMAGE`, or in the image of the step's target. The prepare step always uses the default image and needs `git`,
`sh` and `tar`. The job volume is mounted on `AIWERKSTATT_REVIEW_WORKDIR` (default `/workspace`): a fresh named volume takes
over owner and mode of that folder in the image, so the image must have it writable for uid 10001 (the runner image has).
`AIWERKSTATT_REVIEW_LABELS` (`key=value,...`) adds labels to every review container, e.g. for a host's cleanup tooling; every
review container and volume carries `aiwerkstatt.review=<job>`.

### Green cache

A green step is remembered per (project, commit, command, target, target image) for 7 days (`AIWERKSTATT_REVIEW_CACHE_DAYS`,
0 = off) in `data/review/green-cache.json`. A later job with the same commit and command takes it over without a container
(`from_cache: true`); a job whose steps all come from the cache needs no prepare step at all. Red is never cached.

## Job phases

| Phase | Meaning |
|---|---|
| `waiting_runner` | handed over, the runner has not started it |
| `running` | prepare or a step is running (or waits for a free place of its target) |
| `waiting_review` | all steps ran (`run.green` says whether all are green) |
| `in_review` | a reviewer agent took it |
| `green` | the reviewer decided green |
| `rework` | the reviewer decided rework |
| `escalated` | rework, and the round limit is reached: a human decides |
| `cancelled` | cancelled or superseded by a newer round |

A green finding is refused while the new commits of the job contain a secret-like value (`review_secret_scan`, same rules as the leak scan); rework is always accepted.

Files below `data/review/jobs/`: `<job>.json` (hand-off, written once), `<job>.run.json` (runner state), `<job>.finding.json`
(decision).

## Finding format

`POST /api/review/jobs/<job>/finding`, accepted once the runner finished (`waiting_review` or `in_review`, otherwise 409):

```json
{"decision": "rework",
 "summary": "The queue buttons are cut off on phones.",
 "layout": "LAYOUT: checked 390/1512 light/dark, findings 1",
 "findings": [{"file": "frontend/src/Pool.tsx", "line": 212, "photo": "shots/queue-390.png",
               "expected": "all four buttons fully visible at 390 px",
               "measured": "right edge of the last button at 402 px",
               "severity": "high"}]}
```

- `decision`: `green` or `rework`. Rework needs at least one finding.
- Per finding: `expected` is required; `file`, `line` (a number, 1 or more), `photo` (path or URL of a screenshot) and `measured`
  are optional; `severity` is `critical`, `high`, `medium` (default) or `low`. At most 50 findings; long texts are cut.
- **Green although a step is not green** needs `override_reason` (at least 15 characters), for example a flaky test that passed on
  a rerun. The runner measures; the reviewer decides, and says why.
- **Layout duty:** a finding about anything visible carries the `layout` line printed by
  [`scripts/layout_check.py`](layout-check.md). **Green while that line reports open findings** (`findings n`, n > 0) needs
  `override_reason` as well; rework is always accepted.
- The stored finding carries `by`, `time`, `job` and `commit`. `review_jobs.rework_text()` renders it as plain text for the builder.
- A finding recorded through the API drives the flow exactly like one from a reviewer agent (rework goes back to the builder,
  green may deploy, see part 2).

## Differences to the private original

| Private original | Here |
|---|---|
| host service as root, commands run as a system user with `nice` | containers through the socket proxy, unprivileged, no credentials |
| check in the builder's work tree or a detached git worktree on the host | `git archive` of the commit into a fresh volume, in a sandboxed prepare container |
| fixed places (second machine, this machine, release gate) with their limits | named targets with limits and network policy, configurable |
| switch file written by the app, plus places per department | `off/probe/on` switch with probe limit; reviewer slots as a part of the worker pool |
| builder hands over with a host command that pushes the branch | builder writes `.aiwerkstatt/handoff.json` into its workspace; no push, the runner reads the commit from the workspace |
| reviewer merges onto main and releases through the release train | reviewer fast-forwards the main branch in the workspace; green deploys when the hand-off says `release: deploy`; publishing stays an admin action |
| rework as a note to the build order, escalation to the coordinator | rework as an urgent follow-up in the builder's thread (its session resumes), escalation as a task event, flow view and optional notify command |
| department board for the private map (departments, quota) | flow API `review-flow/1` and a flow card (stages, slots, rounds) |

## Part 2: reviewer slots, rework and the flow

### Settings

Part 2 acts while the switch is `probe` or `on` (jobs that are still open finish also after `off`). Defaults come from the
environment; an admin changes them in the running app with the same route as the switch, `mode` may then be left out:

```
POST /api/review/runner/mode   {"review_slots": 2, "rounds_max": 3, "reviewer": "agent", "reason": "..."}
```

| Setting | Environment | Default | Meaning |
|---|---|---|---|
| `review_slots` | `AIWERKSTATT_REVIEW_SLOTS` | 1 | slots of the worker pool reserved for reviewer agents (0-8; builders always keep at least one slot) |
| `rounds_max` | `AIWERKSTATT_REVIEW_ROUNDS_MAX` | 3 | review rounds of one task, counted from its last escalation (a person who releases another round by follow-up starts a new account); rework in the last round escalates instead, and an escalation is retried until its notification went out (1-10) |
| `reviewer` | `AIWERKSTATT_REVIEWER` | `agent` | `agent` starts a reviewer agent; `manual` leaves the finding to a person or a coordinator token (API) |
| `reviewer_model`, `reviewer_effort` | `AIWERKSTATT_REVIEWER_MODEL`, `..._EFFORT` | project setting | model and effort of reviewer tasks (checked against the project's provider) |
| — | `AIWERKSTATT_REVIEW_NOTIFY` | unset | command (JSON list) run in the web container on escalation; the text goes through stdin |

Every change is a line in `data/review/mode.jsonl` (who, when, which values changed). The flow card has a switch for the reviewer
slots.

### Slots: builders and reviewers

The worker pool (`AIWERKSTATT_MAX_PARALLEL_RUNS`, the active-slot switch) is split while the switch is on: the last
`review_slots` active slots take **reviewer tasks only**, the others take everything else. Builders never use a reviewer slot,
and a waiting reviewer never stands behind waiting builders (no overtaking inside each class, FIFO and queue priority as before).
With `review_slots` 0, an unlimited pool, a single slot or the switch off, there is one shared pool as before. A reviewer task is
recognised by the reviewer index (`data/review/reviewers.json`), so a retried reviewer order keeps its class. `GET /api/pool`
adds `review_slots`, `busy_review`, `role` per run and per queue row.

### Hand-off by the builder

While the switch is on, the first message of every new builder task explains the hand-off. When the change is done the builder
commits and writes `.aiwerkstatt/handoff.json` in the workspace root (it should list `.aiwerkstatt/` in `.gitignore`):

```json
{"commit": "<git rev-parse HEAD>", "branch": "feature/dark-mode",
 "checks": ["python3 -m unittest discover -s tests", {"cmd": "npm ci && npm run build", "target": "online"}],
 "hint": "settings page has a new switch", "release": "deploy"}
```

When the builder's reply arrives, the web app reads the file (no symlinks, at most 64 KB, removed after reading) and hands it over
exactly like `POST /api/review/jobs` (by `builder`). The builder's run ends as usual, so its slot is free at once; its session stays
parked in the thread. The reply is **not deployed** then: the review decides. A broken file or a refused hand-off (for example the
switch is off) is shown as a line in the task and the reply is delivered the usual way, including the deploy. Without a file
nothing changes (short way, e.g. a one-line fix).

### The reviewer agent

When the runner has finished a job and `reviewer` is `agent`, the flow starts a reviewer task in the same project:
"🔍 Review · <task title> · round n". Its brief holds the commit, branch, hint, release wish, every step with its result (the last
lines of red steps), the task text it judges against, the layout duty for visible changes and the finding format. The reviewer reads
the change (`git show`, `git diff`) without changing the shared workspace and writes `.aiwerkstatt/review-finding.json` (the finding
format above, plus `"job"`). On green it fast-forwards the main branch to exactly that commit (`git fetch . <commit>:main`, no
checkout; never force; not a fast-forward = rework instead).

When the reviewer replies, the web app records the finding (`by: reviewer:<task>`). A reviewer that ends without a valid finding gets
one reminder in the same session; after that, or when its task ends without a reply, the job stays `in_review` for a manual finding
through the API, with a line in the builder's task and the notify command. A reviewer's reply never deploys by itself.

### After the finding

Each decision is acted on once (the marker is written before the action: at most once, never twice):

- **Rework, round below the limit:** a follow-up in the **builder's own thread** with the findings
  ("🔁 Rework from the review (round n of N) ..."). It resumes the builder's parked session (`session_id`) and stands as **urgent** in
  the queue, before normal work. The builder fixes, commits and writes a new hand-off file: the next round (`j<task>-r<n+1>`).
- **Rework in the last round:** the job is `escalated`. No further rework is sent; the builder's task gets the findings as a line,
  the flow shows it as escalated, and `AIWERKSTATT_REVIEW_NOTIFY` (if set) receives the text. A human decides.
- **Green:** a line in the builder's task; with `"release": "deploy"` (or `live`) the project is deployed as after a normal reply
  (unless a restricted task holds the project) and the result is stored in the job (`deployed`). Publishing to GitHub stays an
  admin action.

### Flow API for dashboards

`GET /api/review/flow` (signed-in admin or coordinator token), format `review-flow/1`; fields are only ever added:

```
{format, time, mode, settings{review_slots, rounds_max, reviewer, probe_max},
 slots{max, active, review_slots, build_slots, busy_build, busy_review},
 stages: ["plan","build","review","rework","release","live"],
 counts{plan, build, review, rework, release, live, escalated},
 items: [{thread_id, title, project, stage, since, job, round, rounds_max, job_phase, commit, branch, release,
          checks_green, findings, reviewer_thread, working, waiting,
          steps: [{stage, from, to, job?, result?}]}],
 jobs{<job phase>: n}, review_lead_median_s}
```

- One item per **builder task**; reviewer tasks are not items, they appear as `reviewer_thread` of the task they review.
- `stage`: `plan` (waiting in the queue), `build` (its agent runs), `review` (job open: runner or reviewer), `rework` (rework sent;
  also while the builder fixes it), `release` (green, not deployed), `live` (deployed after green), `escalated`.
- `steps` is the timeline in Unix seconds: build, review, rework, review, ..., release, live (`to: null` = still running).
- Green and escalated items stay 24 hours after their last change; `review_lead_median_s` is the median time from the first
  hand-off to green over the last 7 days.

The admin home view shows the same data as the **Build → review flow** card: one count per stage (one row on wide screens, 3 x 2
on phones), an alert line for escalated tasks, the latest eight tasks with stage, round and state (a tap opens the task), and the
reviewer slot switch. Reviewer slots are marked in the "Agents at work" strip.

Tests: `backend/tests/test_review_runner.py` (hand-off, phases, targets, cache, emergency stop, restart, finding format, API,
container settings) and `backend/tests/test_review_flow.py` (slot classes, settings, exchange files, reviewer start, rework to the same
session with priority, escalation, deploy after green, flow view, API).
