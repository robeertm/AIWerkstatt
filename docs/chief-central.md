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
* **The head is one line**: the title with the Chief's state below it (thinking, quiet, asleep), on wide screens the
  number of messages that still wait for a reply, and for admins a button with the mode (gear and *Observer* or
  *Leading*) that opens the **settings sheet** (mode with its explanation, model, effort, members may write). Members
  see the mode as a small plaque. The explanation of the page shows only while the chat is empty. The idle *check for
  updates* line is not drawn on the Chief's page (a found, scheduled, running or failed update still shows), and the
  top bar is opaque there, so the conversation never blurs through it. On a phone (375×667, 320×568) the first screen
  is head, chat and composer: the view opens at the newest message and stays there while the panel, images and task
  lines load; nothing scrolls behind the settings sheet.
* **Setup card** (admins, until the choice is made): one sentence and two buttons, *Let it lead* (recommended, with
  the daily budget in the sentence) or *Proposals only*. *Rules and budget* opens the rules and the budget choice (5,
  10, 20, 50 or 100 direct actions a day); *Later* hides the card in this browser for a week. The choice is one request
  (`PUT /api/firm/chief/mode` with `mode`, `daily_actions`, `setup: true`) behind the same fresh confirmation as every
  mode switch.
* **Pictures** in a message show as a preview; a broken or pixel-sized image becomes a file tile with its name.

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
| Answer a slot's question | `aiw followup <task> "<answer>"` | as a follow-up |

* **Tier class.** `--class trivial|light|standard|hard|critical` picks model and effort from the tier policy of the
  project's provider (the admin's rules on the quota page, else the built-in ladder of auto mode). An explicit
  `--model/--effort` wins. The chat keeps class, model, effort and the reason.
* **Which message.** `--for` names the chat message(s) an action is for. Without it, an action on an existing task
  (follow-up, priority, stop) belongs to the messages that task was made for; a new task belongs to the messages of the
  wake the Chief handles right now (the newest filed wake, only when it carried a person's message, at most six hours old).
  An action out of an event-only wake (a finished task, a question of a slot) is never pinned on an older message. A proposal keeps
  the message numbers; the link appears once a person approves it.
* **Quota brake.** While the quota controller allows no run on the account a task or follow-up would use, leading mode
  files it as a proposal with that reason instead (it does not use the budget). Priority changes and stops are not held.
* **Never.** Release, publish, plan approval, settings, users, providers, secrets and updates stay out of reach in
  every mode, not even as a proposal.

## Questions of a slot

Every task the Chief files carries a short footer: finish it, say how you checked it, and when a decision is needed, do not
guess but end the reply with one line `QUESTION TO THE CHIEF: <question>`. When a reply ends like that, the engine reports
`task.question` instead of `task.done` (project, task, the question cut to 200 characters). It wakes the Chief at once (no
debounce; a busy Chief gets it in its next wake), the wake line reads `- question of task N (project P): "…"` and the wake
tells the Chief to answer with `aiw followup <task> "<answer>"` (or ask a person first with `aiw ask`). The chat shows the
task as *Asks the Chief* until the answer arrives; accepting it waits until then. The slot continues with the answer in the
same task.

## End-to-end chain

`python3 scripts/chief_chain_probe.py [--out DIR]` walks the whole chain on a fresh instance without a key, without a Docker
daemon and without a real model: the web app runs for real (routes over HTTP, the Chief token, executor, queue,
orchestrator, engine), only the container start is a local process running the real session driver with the demo provider
as the stand-in model. Links: the only build slot is busy with other work; two messages wake the Chief at once; the Chief
starts on its own seat; it files one task per request with a tier class and answers each message naming its task; the tasks
run on the slot; one slot asks, the Chief answers with a follow-up; the results come back as events; the Chief reads and
accepts them; the chat shows every task under its message with tier, state and acceptance. It prints the protocol as JSON
(`protocol.json` and `protocol.md` with `--out`); exit 0 = every link holds. The test `tests/test_chief_chain.py` runs it.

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
without node, pack the build next to the script (`tar -C frontend/dist -czf dist.tgz .`) and hand over the helper
modules it imports (`chat_rundgang.py`, `errors_rundgang.py`, `update_rundgang.py`, `layout_check.py`). Widths 320,
375 (WebKit, 568 and 667 px high), 390 and 1512 (Chromium), light and dark; it measures that the newest message is on
the first screen above the composer, the head height, the compact setup card, the settings sheet on the screen with
nothing scrolling behind it, the opaque top bar, the image preview and its file-tile fallback.
