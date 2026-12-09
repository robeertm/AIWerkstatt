# Events to the Chief, daily handover, lesson proposals

Plan entry C4 of the company part (see [firm-blueprint.md](firm-blueprint.md), section 4.4, and
[chief-runtime.md](chief-runtime.md) for the wake cycle). Everything here runs only while `AIWERKSTATT_FIRM=on` and the area
switch `AIWERKSTATT_FIRM_CHIEF` is not `off`. With the switch off nothing is reported, written or woken: the sources call the
reporter, the reporter answers "nothing", and the app behaves as before.

## One function for every source

`firm.chief_events.report(kind, payload, key=None)` is how anything tells the Chief something. It

1. checks the switches and the kind (lower case, digits, `_ . -`);
2. looks the **key** up in its window table: the same key inside the window (default **30 minutes**) is **one** event; the
   repeats are counted, not lost. The window starts at the first event and does not slide, so a storm of the same event
   gives one event per window;
3. puts the event on the company bus (`firm_events`); the Chief worker collects it from there with its own cursor, exactly
   once (see chief-runtime.md). Credentials in a payload are washed on the bus like everywhere else.

It **never raises**: a broken reporter must not stop a task, a review or a regulator. A source needs no import of the Chief;
a later source (release train, issue watch, update watch, night report) calls `report` in a `try` block, or just
`events.emit`, and is on the bus. The default key is the kind plus the identity of the thing it is about (first present of
`key`, `thread`, `task`, `job`, `account`, `plan`, `train`, `repo`, `project`, `reason`); a source can pass its own `key`.

### Who reports what

| Kind | When | Source |
| --- | --- | --- |
| `task.done` | a task ends with its reply | engine (ingest) |
| `task.question` | a task's reply ends with `QUESTION TO THE CHIEF:` (the question, cut); wakes the Chief at once | engine (ingest) |
| `task.failed` | a run reports failure (short reason) | engine (ingest) |
| `task.gave_up` | the self-healing retry stops for good | engine (`_give_up`) |
| `task.rework` | the review sends a task back to its builder | review flow |
| `task.escalated` | the round limit is reached, a person decides | review flow |
| `review.result` | every finding (decision green or rework, round, short commit) | review flow |
| `stall.hung` | the stall guard ended a hung run (count, limit) | engine (`requeue_hung`) |
| `quota.regulator` | the quota controller changed its state (for example emergency brake) | quota controller |
| `quota.account` | a provider account changed its state (for example budget spent) | quota accounts |
| `night_report.ready` | the night report was built | night report |
| `plans.runway`, `plans.filed` | runway warning, entries filed | plans (already on the bus) |
| `release.train.*`, `issue.*`, `update_watch.*`, `book.deadlines` | their own events | already on the bus |
| `lesson.candidate` | see below | the reporter itself |

Payloads are short: ids, project slug, state words, no free text from people (a failure reason is cut to 200 characters).
The Chief's own project (`_chief`, any system project starting with `_`) never reports about itself, so there is no loop;
`chief.*` events never wake it either.

## The daily handover

At `AIWERKSTATT_CHIEF_HANDOVER_TIME` (local time, default `22:30`) the worker files **one wake per local day** with the
reason `handover`. The day is marked in the same transaction that creates the wake, so a crash or a second worker never
makes two. The wake waits while the Chief thread is busy or its account is braked (it is asked later the same day, not
never), and is not made in mode `off` or with the kill switch. Events that are still waiting ride along in the same wake.
If the worker was down over the whole evening, the missed day is not caught up after midnight.

The wake text says what to write: **State** (what happened today, where things stand), **Open** (unanswered questions,
waiting proposals, tasks not finished or not published), **Next steps** (what to do first tomorrow). The Chief answers with

```
aiw handover --state "…" --open "…" --next "…"
```

which calls `POST /api/firm/chief/handover` (Chief token only). The server stores `handover/<local day>.md` in the
[knowledge store](knowledge-store.md) (kind `handover`); the caller cannot choose the name, and writing again the same day
replaces the document (history stays in the revisions). Each part is required, a credential refuses the save, the route
answers 403 while the mode is `off` or the store is switched off, 503 with the kill switch. The newest handover is part of the
seed of the nightly compaction, so tomorrow's fresh session starts from it. `aiw status` and the status route show the
handover time, today's date, the day of the last handover wake and whether today's document exists.

## Lessons: a proposal, never a write

The reporter adds a `lesson.candidate` event when something may be worth learning:

- every `task.escalated` (once per key and local day);
- the **third occurrence** of the same key on one local day, even when the repeats were de-duplicated.

The wake text then tells the Chief it may propose a lesson. It does so with

```
aiw lesson "<name>" --rule R --why W --how H
```

which is `POST /api/firm/chief/propose` with the action `lesson`. A lesson exists **only as a proposal**, in every mode:
`act` does not know the action (400, also in `leading`), the NEVER list is unchanged, and nothing is written to `lessons/` until
an admin approves the proposal (the same decision route as every proposal). On approval the lesson is stored as a
document of kind `lesson` (rule, why, how to apply, written by the approving admin). A missing part is refused at once, and so
is a credential. A rejected proposal changes nothing.

## Settings

| Variable | Default | Meaning |
| --- | --- | --- |
| `AIWERKSTATT_CHIEF_HANDOVER_TIME` | `22:30` | local time (`HH:MM`) of the handover wake; a bad value falls back to the default |
| `AIWERKSTATT_CHIEF_DEDUP_S` | `1800` | de-duplication window in seconds (0 turns it off, at most 86400) |

## Data

One table, created idempotently: `chief_event_seen` (key, kind, first and last time, counts, the day of the last
lesson hint). Rows untouched for seven days are removed with the daily handover wake. The handover day is a key-value entry
(`chief_handover_day`).

## Demo provider

With the demo provider the Chief steers like a real one (see [chief-runtime.md](chief-runtime.md#the-demo-provider)) and writes a plain handover on the handover wake (project count, mode, open questions and
proposals, "look at the queue first"), so a fresh install can watch the whole day without an API key.

## Tests

`backend/tests/test_chief_events.py` (dedup and window, hint rules, every source on the bus, handover once per day, busy
and braked, the document, lessons only as proposals, the command line), `test_chief_token.py` (route and positive list),
`test_review_flow.py` (review sources).
