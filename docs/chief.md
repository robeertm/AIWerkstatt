# The Chief

The Chief is the company's single entry point: you write one sentence in the chat and it becomes distributed work on the
build slots, with a short note of what it checked. It is an ordinary agent in a hidden system project with one thread. Nothing
polls the model: the `firm` worker bundles events and files them as a follow-up, the agent run handles the batch and ends on
its own idle timeout.

## Modes

| Mode | What the Chief's writes do |
| --- | --- |
| `off` | The Chief sees no events; writes and messages are refused. |
| `observer` (default) | Every write (task, follow-up, priority change) becomes a **proposal** a person approves. |
| `leading` | Tasks, follow-ups and priority changes run directly while the **daily action budget** lasts (5, 10, 20, 50 or 100); after that they become proposals. |

Only an admin changes the mode, signed in and with a fresh confirmation. A quota brake on the Chief's provider account turns
work-starting actions into proposals as well. A kill-switch file stops the Chief completely.

## What it can never do

`release`, `publish`, `plan.approve`, `settings`, `users`, `providers`, `secrets`, `update`. The list is checked when the Chief
acts, when it proposes and again when a person approves.

## Events it reacts to

Task and review results, release train steps, issue and update watch cases, quota changes, plan runway, stalls, the night
report, decision deadlines and lessons. Its own events never wake it. See [chief-events.md](chief-events.md); the wake cycle,
nightly compaction and the command list are in [chief-runtime.md](chief-runtime.md).

## Token profile

The Chief is cheap by design: no permanent process, events bundled after two minutes of quiet (at once for a human message),
a fresh session after the nightly compaction that starts from a seed (rules, mode and budget, newest handover, open questions),
a capped context pack, and a model and effort you choose (model chip in the chat). It runs on any provider; it needs no agent
CLI, as an API-based adapter works as well ([chief-runtime.md](chief-runtime.md)).

## Where to look

* Chat, task lines under each message, "At work now" panel: [chief-chat.md](chief-chat.md), [chief-central.md](chief-central.md).
* Rules the Chief follows (editable document in the knowledge folder): [knowledge.md](knowledge.md).
* Security of the Chief token and the never list: [security.md](security.md).
