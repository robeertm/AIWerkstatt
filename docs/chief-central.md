# The Chief as the one entry point

While the company switch (`AIWERKSTATT_FIRM`) and the Chief area (`AIWERKSTATT_FIRM_CHIEF`) are on, the Chief is the
centre of the app: one sentence in the chat becomes distributed work on the slots without further clicks, and the chat
shows what became of it. Everything else (projects, knowledge, plans, releases, issues, updates) is reached from there.

## What a person sees

* **Home.** The empty address (`#/`) opens the Chief: the conversation, a side panel *At work now* and, for admins, a
  setup card until the mode is chosen. `#/gallery` keeps the projects. Without the company switch, with the Chief area
  off, or for a guest, the home stays the projects as before. The Chief is the first entry of the navigation on every
  width (side bar and bottom bar).
* **Under every message** of a person: one line per task the Chief made of it, with the task number (link to the task),
  the project, the slot it runs on, the tier class, model and effort, and the live state (waiting for a slot, at work,
  in review, done, failed, stopped). An accepted task shows the Chief's note of what it checked.
* **At work now**: the busy slots (number, project, task, build or review, model, minutes), the orders that wait, the
  tasks the Chief distributed lately, and how many questions and proposals wait for a person. Folded on a phone (one
  line, tap to open), open from 1100 px.
* **Setup card** (admins, once): *Let the Chief lead (recommended)* with a daily budget of direct actions (5, 10, 20,
  50 or 100), or *Keep proposals only*. The choice is one request (`PUT /api/firm/chief/mode` with `mode`,
  `daily_actions`, `setup: true`) behind the same fresh confirmation as every mode switch.

Direct task forms per project stay for admins; they are not the main way any more.

## What the Chief can do (`aiw`, or the tools of the API loop)

| Need | Command | Mode rule |
|---|---|---|
| File a task with a tier | `aiw task <project> "<title>" "<text>" --class hard --reason "<why>" --for <message>` | leading: direct within the budget; observer or budget used up: proposal |
| Follow up, answer a question of a slot | `aiw followup <task> "<text>" [--for N]` | as above |
| Change the queue | `aiw priority <task> front` | as above |
| Stop a task | `aiw stop <task> --reason "<why>"` | as above |
| Read a result | `aiw show <task>` (state, review, the newest messages) | read |
| Accept a finished task | `aiw accept <task> "<what was checked>"` | a record, every mode except off |
| See the tier policy | `aiw tiers [<project>]` | read |
| Answer the person | `aiw reply <message> "<text>"` | every mode except off |

* **Tier class.** `--class trivial|light|standard|hard|critical` picks model and effort from the tier policy of the
  project's provider (the admin's rules on the quota page, else the built-in ladder of auto mode). An explicit
  `--model/--effort` wins. The chat keeps class, model, effort and the reason.
* **Which message.** `--for` names the chat message(s) an action is for. Without it, the messages of the wake the Chief
  handles right now are taken (the newest filed wake with a person's message, at most six hours old). A proposal keeps
  the message numbers; the link appears once a person approves it.
* **Quota brake.** While the quota controller allows no run on the account a task or follow-up would use, leading mode
  files it as a proposal with that reason instead (it does not use the budget). Priority changes and stops are not held.
* **Never.** Release, publish, plan approval, settings, users, providers, secrets and updates stay out of reach in
  every mode, not even as a proposal.

## Routes

| Route | Who | What |
|---|---|---|
| `GET /api/firm/chat` | members, admins | the conversation; a person's message carries `work` (rows above); admins get `setup` |
| `GET /api/firm/chat/work` | members, admins | `slots`, `recent`, `waiting`, `mode`, `budget` |
| `PUT /api/firm/chief/mode` | admins, fresh confirmation | `mode`, optional `daily_actions` (0–1000), optional `setup: true` |
| `POST /api/firm/chief/accept` | Chief token | `{thread, note}`; the task must be done |
| `GET /api/firm/chief/tiers` | Chief token | the tier policy, optional `?project=` |

Tables: `chief_links` (message → task, action, tier, model, effort, reason, proposal) and `chief_accepts` (task →
note). The daily budget set in the app (`firm_kv` `chief_daily_actions`) beats `AIWERKSTATT_CHIEF_DAILY_ACTIONS`.

## Recommended setup

The first installation keeps `observer` (nothing runs without a person). The setup card proposes `leading` with a daily
budget of 20; that is the normal way. The safety nets stay: the daily budget (beyond it every action is a proposal),
the never list, the quota brake, the fresh confirmation for every mode switch and for approving a proposal that starts
work, and the kill switch `OFF-chief`.

Walk-through: `python3 scripts/chief_home_rundgang.py --out OUT` (after `cd frontend && npm run build`); on a runner
without node, pack the build next to the script (`tar -C frontend/dist -czf dist.tgz .`).
