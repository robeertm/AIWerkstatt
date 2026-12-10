# Chief runtime

Plan entry C1 of the company part (see [firm-blueprint.md](firm-blueprint.md), section 4.4 and decision AD-4). Everything
here runs only while `AIWERKSTATT_FIRM=on` and the area switch `AIWERKSTATT_FIRM_CHIEF` is not `off`. With the master
switch off the app behaves exactly as before: the routes answer 404, the worker job is skipped, no table is touched.

## What the Chief is

The Chief is an ordinary agent in a **system project** `_chief` with **one thread**. There is no permanent process and
nothing polls the model. The company worker collects events, bundles them and files the bundle as a follow-up into the
Chief thread. The orchestrator then starts a normal agent run, which resumes the thread's saved session, handles the
batch and ends on its own idle timeout. The project is hidden in the gallery (an id starting with `_` never appears in the
project list; a user slug cannot start with `_`), is created on the first wake, and uses the provider, model and effort
from `AIWERKSTATT_CHIEF_PROVIDER` / `_MODEL` / `_EFFORT` (default: the provider of the newest own project, else
`claude`, with its default model). Without the setting the Chief only ever takes a provider that is **connected**: when
the preferred one is not, it takes the first connected real provider, and the demo provider when that is all there is
(a fresh install with only the demo, no project yet, runs the Chief on the demo). A Chief that already exists on a provider
nobody connected is moved to a connected one on its next wake (one audit line `chief.provider_moved`). If no connected
provider is left (the provider was pinned by the setting, or chosen in the project settings), the wake waits instead of
looping on "Not logged in", and the chat shows a notice with a **Connect a provider** button (admins) or a hint to ask an
admin (members) instead of "Thinking…" for ever. Later changes go through the normal project settings route
(`POST /api/projects/_chief/settings`, admins); the chat has a model chip for admins ([chief-chat.md](chief-chat.md)). Its first message is complete: no web-app preamble, build block, vault or context pack is added.

The Chief has no tool that changes the company except the `aiw` command (below), and `aiw` only reaches the routes of the
positive list in this document.

## The wake cycle

| Step | What happens |
| --- | --- |
| collect | The worker reads new events from the bus with **its own cursor** and copies the ones that wake the Chief into `chief_pending`. Cursor and copy share one transaction and `event_id` is the primary key, so every event reaches the Chief **exactly once**, also after a crash or with two workers. The first round only sets the cursor to the newest event (no flood of history). |
| bundle | A batch is due after **2 minutes of quiet** (debounce), at the latest **10 minutes** after its first event, and **at once** for a human message or answer. While the Chief thread still works on the last batch, events keep collecting (one wake later instead of many); a human message goes through anyway, as urgent. While the Chief's provider account is **braked** by the quota controller (budget spent), the batch waits too. |
| wake | The batch moves into `chief_wakes` / `chief_wake_events` in one transaction, then **one** follow-up with structured lines is filed into the Chief thread (human messages first, at most 40 lines, the rest named as "more events"). The text carries the marker `[wake N]`; before filing, the thread is searched for it, so a crash between filing and bookkeeping never files the same batch twice. A wake that was bundled but not filed is filed first in the next round. |
| first wake | If the thread does not exist yet, the first wake starts it with the seed (below) plus the batch. |

Events that wake the Chief: `task.*`, `review.*`, `release.train.*`, `issue.*`, `update_watch.*`, `quota.*`,
`plans.runway`, `plans.filed`, `stall.*`, `night_report.*`, `book.deadlines`, `lesson.*`, and the two human kinds
`chief.message` and `chief.answer`. Who reports what, the de-duplication, the daily handover and lesson proposals are in
[chief-events.md](chief-events.md). The Chief's own events (`chief.acted`, `chief.proposal`, ...) never wake it (no loop). `AIWERKSTATT_CHIEF_EVENTS`
replaces the list (comma separated prefixes; the human kinds are always added). With the mode `off` the Chief sees nothing:
pending events are dropped, not handed in later.

## Own seat

The Chief is the coordinator, not a worker. Its run has **its own seat outside the build and review pool**, like the
coordinator of the private control plane that sits outside its build places:

- a Chief wake starts at once, also while every build slot is busy, while the slots are switched down (also to 0) and while
  the account of a build is at its limit; it never queues behind the builds it filed;
- a live Chief run is not counted as a busy build slot, so the work it files can start next to it;
- in the queue a Chief wake goes first;
- the pool snapshot (`/api/pool`) lists the Chief apart (`chief: {busy, thread_id}`), not under `runs` or `busy`;
- the kill switch `OFF-chief` and a waiting update still hold it (the order waits, never lost); a braked Chief account
  holds the wake in the worker (see "The wake cycle").

## Coordinator rules

A Chief run on an agent CLI gets the coordinator rules (`CHIEF_RULES` in `agent-runner/providers/claude_code.py`) instead of
the builder rules: it never builds, edits, tests or reviews itself and has no subagents; it splits a request into a few
precise tasks with `aiw task`, answers every human message with `aiw reply`, ends its turn instead of waiting, and handles
results, questions of the slots and review findings in a later wake (`aiw show`, `aiw followup`, `aiw accept`). The run gets
exactly its tool list (no Agent tool is added), the tools `Agent`, `Edit`, `Write`, `NotebookEdit`, `WebFetch` and
`WebSearch` are denied by name, and the permission mode is `default` (a tool outside the list is refused). The session driver
reads `AIW_CHIEF=1` and passes it to the adapter. The native tool loop has its own system prompt with the same rules.

## Nightly compaction

After `AIWERKSTATT_CHIEF_COMPACT_HOUR` (local time, default 4) the next idle moment of the Chief thread clears its session
id and files a **seed**. The next run starts a fresh session instead of dragging yesterday's context along. The seed
holds:

- who the Chief is and how a wake works;
- mode and limits (direct actions per day, how many are left, the NEVER list);
- the command list;
- the rules document `notes/chief-rules.md`;
- the newest handover document and `INDEX.md` from the [knowledge store](knowledge-store.md) (each cut to 6000 characters);
- open questions, pending proposals and requests that wait for a person.

Compaction happens once per local day and only when the thread is idle and has a session.

## Modes

| Mode | What the Chief's writes do |
| --- | --- |
| `off` | Nothing: the Chief sees no events, writes are refused, messages are refused. |
| `observer` (default) | Every write (task, follow-up, priority change) becomes a **proposal** that a person approves. |
| `leading` | Tasks, follow-ups and priority changes run directly **while the daily action budget lasts**; after that they become proposals. |

Only an admin switches the mode, signed in, with a **fresh confirmation** (purpose `chief.mode`). A change is written to
the audit chain and emitted as `chief.mode`.

### The NEVER list

No mode can do these, and they do not even exist as proposals; the token profile has no route for any of them:
`release`, `publish`, `plan.approve`, `settings`, `users`, `providers`, `secrets`, `update`. An action outside
`task`, `followup`, `priority` is refused (403 for the NEVER names, 400 otherwise). A task is never filed into the
Chief's own project.

### Daily action budget

`AIWERKSTATT_CHIEF_DAILY_ACTIONS` (default 20, 0 = none) is the number of direct actions per local day in leading mode.
Every executed action is counted in `chief_actions`. Over budget, the action is recorded as `over_budget` and becomes a
proposal with the reason "daily action budget used up".

## Proposals, questions, messages

- **Proposals** (`chief_proposals`): action, payload, reason and state `pending`, `done`, `failed` or `rejected`. At most 50
  wait at once. An admin approves (the action runs now, attributed to that admin) or rejects; the Chief gets the result
  as an event. A NEVER action can never pass the decision, even if it got into the table. `aiw propose` always makes a
  proposal, in every mode.
- **Questions** (`chief_questions`): the Chief asks a person (text, up to 6 options, at most 20 open). An admin answers
  (with options: one of them); the answer is an event that wakes the Chief at once.
- **Messages**: an admin writes to the Chief; this is an event that wakes it at once (refused while the mode is `off`).
  The Chief answers each message with its own `aiw reply <number>` (see [chief-chat.md](chief-chat.md)).
- Decisions and requests for the [decision register and request book](firm-book.md) are always proposals in the book, in
  every mode; an admin decides there.

## Kill switch

The file `<data>/firm/OFF-chief` (or `python -m firm.register off chief`):

- the worker job `chief` stops (no collect, no wake);
- every write of the Chief token answers **503** (`{"stopped": true}`);
- the orchestrator starts no Chief run; a waiting order is put back into the queue and kept, never lost.

## The `chief` token profile

| Property | Value |
| --- | --- |
| token | A fresh token named `chief-runtime`, profile `chief`, created by the orchestrator **on every Chief run** (the old one is replaced). |
| delivery | Written as the file `/home/runner/.aiw/token` (directory 0700, file 0600, owned by the runner user) into the container with a Docker archive upload **before it starts**. Never in argv, never in the environment, never on a shared volume. |
| network | The run joins the network `aiwerkstatt-chief`, which reaches the web app but **not the Docker proxy**. Without that network (source checkout) the run falls back to the default bridge and cannot call the API. |
| tools of the run (agent CLI) | `Bash(aiw:*)`, `Bash(aiw *)`, `Read`, `Grep`, `Glob`, `TodoWrite`, `TaskCreate`, `TaskUpdate`: the `aiw` command and reading, nothing that edits files. |
| write limit | Hourly, shared with the other `chief` writes (`AIWERKSTATT_CHIEF_RATE`, default 30). |

### Positive list of routes

The token reaches **only** these routes; everything else answers 401. Signed-in people get 403 on the write routes of this
list (people act directly).

| Route | Method | What |
| --- | --- | --- |
| `/api/projects`, `/api/projects/<id>`, `/api/threads/<id>` | GET | projects, a project, a task |
| `/api/firm/register`, `/api/firm/events` | GET | service register, event feed |
| `/api/firm/plans`, `/plans/<name>`, `/plans/<name>/schedule`, `/plans/<name>/diff` | GET | plans (see [firm-plans.md](firm-plans.md)) |
| `/api/firm/plans-validate` | POST | check a plan draft |
| `/api/firm/plans` | POST | write a plan **draft** (never approve) |
| `/api/firm/decisions`, `/decisions/<id>`, `/requests`, `/requests/<id>`, `/proposals` | GET | decision register, request book, book proposals |
| `/api/firm/chief/status` | GET | mode, budget, last wake, open counts |
| `/api/firm/chief/act` | POST | a write by mode: `{done}` (201) or `{proposal}` (202) |
| `/api/firm/chief/propose` | POST | always a proposal (202) |
| `/api/firm/chief/ask` | POST | ask a question (201) |
| `/api/firm/chief/reply`, `/api/firm/chief/say` | POST | chat: answer one message / a note (201), see [chief-chat.md](chief-chat.md) |
| `/api/firm/chief/book` | POST | `kind` decision or request: always a book proposal (202) |
| `/api/firm/chief/handover` | POST | `{state, open, next}`: today's handover into knowledge (201, see [chief-events.md](chief-events.md)) |
| `/api/firm/chief/knowledge/search` | GET | search the knowledge store |
| `/api/firm/chief/knowledge/doc` | GET | read one document |

## Admin routes

Signed-in admins only (API tokens get 403). All answer 404 while the area is off.

| Route | Method | What |
| --- | --- | --- |
| `/api/firm/chief` | GET | status, pending proposals, open questions, modes, actions, NEVER list |
| `/api/firm/chief/status` | GET | the same status the Chief reads |
| `/api/firm/chief/mode` | PUT | `{mode}`; needs a fresh confirmation (`chief.mode`) |
| `/api/firm/chief/proposals/<id>/decide` | POST | `{approve: true|false}` |
| `/api/firm/chief/questions/<id>/answer` | POST | `{answer}` |
| `/api/firm/chief/message` | POST | `{text}`: wakes the Chief at once |

Access rules for all of them live in `backend/firm/access.py`; the executor that really files a task, a follow-up or a
priority change is handed in by the web app, because only the web process owns the queue. The worker never executes an
action. Executed actions are written to the audit chain.

## The `aiw` command

Standard library only, installed in the agent-runner image as `/usr/local/bin/aiw`. It reads the token from the file named
by `AIW_TOKEN_FILE` and calls `AIW_API` (default `http://web:8095`). In any run that is not a Chief run it refuses.

| Command | What |
| --- | --- |
| `aiw status [--events]` | Chief state, projects, optionally the latest events |
| `aiw task <project> "<title>" "<text>" [--model M] [--effort E] [--reason R]` | file a task (by mode) |
| `aiw followup <thread> "<text>" [--reason R]` | follow-up on a task (by mode) |
| `aiw priority <thread> <urgent\|normal\|front\|up\|down\|end\|position> [--position N]` | change queue priority (by mode) |
| `aiw reply <number> "<text>"` | answer ONE chat message (every human message needs its own reply) |
| `aiw say "<text>"` | a chat note that answers nothing in particular |
| `aiw ask "<question>" [--option A] [--option B] ...` | ask a person |
| `aiw propose <task\|followup\|priority> '<json payload>' [--reason R]` | always a proposal |
| `aiw knowledge search <words...>` / `aiw knowledge show <path>` | read the knowledge store |
| `aiw decision list [--q WORD]` / `aiw decision propose "<topic>" "<text>" [--key KEY]` | read / propose to the decision register |
| `aiw request list [--open]` / `aiw request propose "<quote>" [--project P]` | read / propose to the request book |
| `aiw handover --state "<t>" --open "<t>" --next "<t>"` | write today's handover into knowledge |
| `aiw lesson "<name>" --rule R --why W --how H` | propose a lesson (always a proposal, an admin takes it over) |
| `aiw issue list [--open]` / `aiw issue show <case>` / `aiw issue draft <case> <stage> "<text>" [--close]` | read issue cases and write a reply draft (only with the issue watch on; a draft always waits for an admin's click, the Chief never posts; a final reply still needs a proof, see [issue-watch.md](issue-watch.md#flow-i2)). Not yet a tool of the native loop below. |

Exit codes: **0** done, **2** wrong use (also: no token file), **3** refused or failed (the message says why), **4** the API
is unreachable. Output is JSON; the token is never printed.

## Without an agent CLI

Plan entry C2 (blueprint decision AD-5). The Chief can run without any agent CLI: a **native tool loop** in the runner talks
to the provider's HTTP API directly and gives the model the Chief API as its only tools. Builders keep their agent CLIs.

**How to switch it on.** The Chief uses the account of its project (`PUT /api/firm/projects/_chief/account`, else the
first account of its provider). Set that account to `runtime: "api"` (`PATCH /api/firm/accounts/<id>`, admins), optionally
with `api_form` and `endpoint` (see [provider-accounts.md](provider-accounts.md#how-a-chief-run-uses-the-account)). The next
wake runs on the loop. Back to `runtime: "cli"` and the next wake uses the CLI again; nothing else changes.

| API form | Request | Key header | Default endpoint |
| --- | --- | --- | --- |
| `messages` | `POST <endpoint>/messages` with tool use | `x-api-key` (`ANTHROPIC_API_KEY`) | the provider's public API |
| `chat` | `POST <endpoint>/chat/completions` with function calling (OpenAI-compatible, also local servers) | `Authorization: Bearer` (`OPENAI_API_KEY`) | the provider's public API |
| `responses` | `POST <endpoint>/responses` with function calling, `store: false` | `Authorization: Bearer` (`OPENAI_API_KEY`) | the provider's public API |
| `gemini` | `POST <endpoint>/models/<model>:streamGenerateContent?alt=sse` | `x-goog-api-key` (`GEMINI_API_KEY`) | the provider's public API |

The key comes from the account's credential (or the provider-wide one), arrives in the run's environment from the 0600
secret file like for every run and is sent only in the header above: never in a URL, an argument, the transcript or a log.
A provider error text is cut to one short line and any key value in it is replaced by `[redacted]`. A plan sign-in token is
not an API key: `runtime: "api"` is refused for subscription accounts.

**What the loop does.**

| Topic | Behaviour |
| --- | --- |
| tools | The Chief API only: `company_status`, `project_detail`, `task_detail`, `events_feed`, `plans_list`, `plan_detail`, `file_task`, `follow_up`, `change_priority`, `stop_task`, `accept_task`, `tier_policy`, `reply_message`, `chat_note`, `propose`, `ask_person`, `knowledge_search`, `knowledge_read`, `decisions_list`, `decision_propose`, `requests_list`, `request_propose`, `write_handover`, `propose_lesson`, plus `update_todo_list` for the live plan line. Each one calls the same route as the matching `aiw` command with the same chief token file, so the positive list, the modes, the daily budget and the NEVER list apply unchanged. |
| no shell | There is no shell, no file access and no code execution. An unknown tool name (`bash`, `read_file`, ...) or arguments that are not JSON come back to the model as an error result and nothing runs. Knowledge is reachable only through the API. |
| live view | Answers are streamed from the API; each finished text block appears in the live view, every tool call and its result as their own lines, in the same shapes the CLI produces. |
| usage | Every turn reports input tokens (fresh plus cache writes, cache reads are not counted) and output tokens; the session's usage file names the account, so the account's budget and the quota controller see the Chief's spend. No cost is computed (no built-in prices). |
| transient errors | A broken stream, a network error, HTTP 5xx, 408, 409 or 529 is retried inside the run (`AIW_API_TOOLS_RETRY`, default 2, 5 and 15 seconds). A half-streamed tool call never runs. When the retries are used up, the turn ends as an API error and the session driver's existing rule takes over (wait 120, 300, 900 seconds, then continue in the same session). |
| throttle vs. usage limit | HTTP 429 with a `Retry-After` of at most 60 seconds (`AIW_API_TOOLS_SHORT_WAIT`) is a throttle: the loop waits and asks again. A 429 without a short wait, or one that names a quota, billing or exhausted resource, is a real usage limit: the run pauses like a CLI run on a limit (resume time from `Retry-After` when given). |
| other errors | 401 and 403 are API errors (retried later by the driver). Any other refusal (400, 404, ...) ends the turn plainly; the refused message is not carried into the next wake. A "context too long" refusal compacts once and asks again. |
| compaction | `/compact` and the driver's automatic compaction (80 % of the window) ask the model for a short summary that replaces the conversation; inside a long turn the loop compacts by itself at 85 % (`AIW_API_TOOLS_COMPACT_PCT`). If the summary fails, only the newest exchange is kept. |
| resume | The conversation is stored after every step as `aiw-api/<session id>.json` (0600) in the thread's persistent agent home, so the next wake resumes it and the nightly compaction starts fresh, exactly like the CLI's session. A lost transcript starts a fresh session. |
| one turn | At most `AIW_API_TOOLS_MAX_STEPS` (default 30) model requests per turn; then the turn ends with a note and the state is kept. |

**Local models.** Use `api_form: "chat"` and an endpoint such as `http://host.docker.internal:11434/v1`; a Chief run on the
loop can reach the operator's machine under `host.docker.internal` (also on Linux). Make the account `kind: "local"` and its
key is never sent. A small model needs a small window: `AIWERKSTATT_CHIEF_API_CONTEXT` (tokens) and
`AIWERKSTATT_CHIEF_API_MAX_STEPS` in `.env` reach the loop.

Effort settings are not sent on the loop (the forms differ too much); the model is the project's model, else a default per
form.

## The rules document

`notes/chief-rules.md` in the knowledge store. It is **created with safe defaults once** (before the first wake) and **never
overwritten**; edit it in the knowledge view like any note. The Chief reads it at every fresh session. Without the
knowledge store, the built-in defaults are used. The defaults say, in short:

1. Check the decision register before asking a person.
2. Answer every human message with its own `aiw reply <number>`.
3. Done means published and checked, not "a branch exists".
4. Never write a credential anywhere, never ask for one.
5. Never release, publish, approve plans, change settings, users, providers or secrets, or install updates; propose a task instead.
6. Pick model and effort per task from the tier policy; prefer few precise tasks and follow-ups over many small tasks.
7. Write a short daily handover into knowledge before the last turn of the day.

## Environment variables

| Variable | Default | Meaning |
| --- | --- | --- |
| `AIWERKSTATT_FIRM_CHIEF` | `on` | area switch (master switch `AIWERKSTATT_FIRM` still decides) |
| `AIWERKSTATT_CHIEF_DEBOUNCE_S` | `120` | quiet time before a batch is due (0 to 3600) |
| `AIWERKSTATT_CHIEF_MAX_WAIT_S` | `600` | longest wait after the first event of a batch (never below the debounce) |
| `AIWERKSTATT_CHIEF_COMPACT_HOUR` | `4` | local hour after which the nightly compaction may run (0 to 23) |
| `AIWERKSTATT_CHIEF_DAILY_ACTIONS` | `20` | direct actions per local day in leading mode (0 to 1000) |
| `AIWERKSTATT_CHIEF_HANDOVER_TIME` | `22:30` | local time (`HH:MM`) of the daily handover wake |
| `AIWERKSTATT_CHIEF_DEDUP_S` | `1800` | window in which the same event key is reported once (0 to 86400) |
| `AIWERKSTATT_CHIEF_EVENTS` | empty | comma separated event kind prefixes that wake the Chief (empty = the default list) |
| `AIWERKSTATT_CHIEF_PROVIDER` | empty (provider of the newest own project, else `claude`) | provider of the Chief project when it is created |
| `AIWERKSTATT_CHIEF_MODEL` | empty (provider default) | model of the Chief project when it is created |
| `AIWERKSTATT_CHIEF_EFFORT` | empty | effort of the Chief project when it is created |
| `AIWERKSTATT_CHIEF_NETWORK` | `aiwerkstatt-chief` | network a Chief run joins |
| `AIWERKSTATT_CHIEF_API` | `http://web:8095` | address a Chief run calls |
| `AIWERKSTATT_CHIEF_RATE` | `30` | hourly write limit of the chief token |
| `AIWERKSTATT_CHIEF_API_CONTEXT` | empty (per form) | context window in tokens of a Chief run on the native tool loop |
| `AIWERKSTATT_CHIEF_API_MAX_STEPS` | empty (30) | model requests per turn on the native tool loop |

`docker-compose.yml` defines the network `chief` (name `aiwerkstatt-chief`) and attaches `web` to it; the Chief's runs
join only this network.

## Data

All in the company database, created idempotently:

| Table | Content |
| --- | --- |
| `chief_pending` | events waiting for the next wake (key: event id) |
| `chief_wakes` | one row per wake: time, reason (`quiet`, `max_wait`, `human`), event count, mode, state `pending` or `filed`, thread and task |
| `chief_wake_events` | the events of each wake |
| `chief_proposals` | proposals with action, payload, reason, state, who decided, result |
| `chief_questions` | questions with options, state and answer |
| `chief_actions` | direct actions and over-budget attempts per local day (the budget count) |
| `chief_event_seen` | the de-duplication window of the event reporter, one row per key (entry C4) |

The cursor, the mode, the thread id and the last compaction day live in the company key-value table.

## The demo provider

With the demo provider (no key, no model) the Chief run sets `AIW_CHIEF=1` and **really steers**, so a fresh install sees the
whole chain without a key: it reads the company with `aiw status`, files **one task per person's message** (class `light`,
for the project the message names, else the newest one) and answers the message naming the task; it answers a question of a
slot with a follow-up; for a finished task it reads the result with `aiw show` and accepts it. In observer mode the same
writes become proposals (the server decides). Without any project it says so in the reply. On the daily handover wake it
writes a plain handover. If `aiw` cannot read the company, the answer says so. The demo builder asks the Chief once when its
task contains the words "ask the chief" (to show and test the way back).

## With the switch off

With `AIWERKSTATT_FIRM_CHIEF=off` (or the master switch off) nothing changes for the workshop: all `chief` routes answer
404, the worker job is skipped and touches no Chief table, no Chief project or token is created, and the company-view
card says "not set up". Existing data stays and is used again when the area is switched back on.

## Company view

The Chief card of the [company view](firm-view.md) shows the mode, the model, the time of the last wake and the number of
open questions plus pending proposals (state `asleep`, `awake` or `off`).

## What comes later

| Entry | What |
| --- | --- |
| C3 | chat view with question and proposal cards: built, see [chief-chat.md](chief-chat.md) |
| C4 | done: more wake events, the daily handover, lesson proposals: [chief-events.md](chief-events.md) |
| Central | done: the Chief as the one entry point (home, tasks per message, slots panel, stop/show/accept/tiers, tier class, setup card): [chief-central.md](chief-central.md) |
