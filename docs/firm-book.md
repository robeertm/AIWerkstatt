# Decision register and request book

> Building block D1 of the company features ([firm-blueprint.md](firm-blueprint.md), section 4.1 and 6). Part of the
> company core ([firm-core.md](firm-core.md)): off unless `AIWERKSTATT_FIRM=on`, plus its own area switch
> `AIWERKSTATT_FIRM_BOOK` (default on while the master switch is on). With the master switch off the routes answer 404,
> nothing is written and the interface shows nothing.

Two lists that keep what was decided and what was asked for, so nobody has to ask twice and nothing is lost:

* **Decisions**: what was decided and why (topic, reference, state, text, source, author).
* **Requests**: what a person asked for, from the first wording to the accepted result.

The rule that gives the book its value: **a request counts as done only after it was published and accepted, and the
acceptance carries a proof.** Without the proof the answer is 409.

## Decisions

One entry per `key` (a short reference such as `my-repo#12`, 1-120 characters: letters, digits and `_ . : # @ / -`).
Writing the same key again replaces the entry and counts `revision`; every change is an audit line.

States: `approved`, `running`, `declined`, `done`, `info`. Allowed steps (anything else is 409):

| From | To |
| --- | --- |
| `approved` | `running`, `done`, `declined`, `info` |
| `running` | `approved`, `done`, `declined`, `info` |
| `declined` | `approved`, `info` |
| `done` | `info` |
| `info` | `approved`, `running`, `declined`, `done` |

The same state again (new text) is always allowed. Limits: topic 120, text 4000, source 80 characters.

## Requests

Fields: quote (what was asked, up to 2000 characters), project, state, links to tasks and plans (`refs`), what is
awaited (`waiting_for`), acceptance proof, release, source, author and the times of the last change and of the current
state. The number is shown as `R-<n>`.

| From | To |
| --- | --- |
| `open` | `planned`, `in_progress`, `waiting_for_human`, `dropped` |
| `planned` | `open`, `in_progress`, `waiting_for_human`, `dropped` |
| `in_progress` | `planned`, `waiting_for_human`, `published`, `dropped` |
| `waiting_for_human` | `open`, `planned`, `in_progress`, `dropped` |
| `published` | `accepted`, `in_progress`, `dropped` |
| `dropped` | `open` |
| `accepted` | nothing, it is final |

* `accepted` needs the state `published` **and** a non-empty proof (what was published and how it was checked). Missing
  proof, wrong state or a request that is accepted already: **409**, nothing changes.
* `waiting_for_human` needs a short statement of what is awaited (400 without it).
* The same state again is allowed and only adds links.
* Moving on clears the statement of what was awaited and the reminder clock.
* There is **one write path** for the state: `POST /api/firm/requests/<id>/status`.

## Deadline watch

Job `firm-book-deadlines` of the `firm` worker (every 15 minutes, area `book`, listed in the service register, kill
switch file `OFF-firm-book-deadlines`). A request is overdue when it

| Situation | Overdue after |
| --- | --- |
| waits for a person (`waiting_for_human`) | 24 hours |
| is still `open` (nobody picked it up) | 24 hours |
| is `published` but not accepted | 72 hours |
| is `planned` or `in_progress` without any change | 7 days |

Each round collects every overdue request that was **not mentioned within the reminder pause** (24 hours,
`AIWERKSTATT_FIRM_BOOK_REMIND_H`) and emits **one** bundled event `book.deadlines` (`count`, up to 50 `items` with id,
project, state, reason, `since` and the start of the quote, `more`). No event per request and no steady stream: the same
request returns only after the pause. If the event could not be delivered (event bus off or failing), nothing is marked
as mentioned. Any state change starts a new clock. Closed requests (`accepted`, `dropped`) are never mentioned.

## Roles

| Who | Can |
| --- | --- |
| admin (signed in) | read everything, write decisions and requests, move states, decide proposals |
| coordinator token | read decisions, requests and proposals; **propose** changes; nothing else |
| member, other token profiles, anonymous | 403 / 401 |

A later chief token gets the same read and propose routes as the coordinator token.

**Proposals** (`book_proposals`): a coordinator suggests a decision, a new request or a state change. Nothing happens
until an admin approves; approving applies it through the same functions as a direct write, as the admin, with the
source `proposal:P-<n>` and all rules (a proposal to accept without proof is applied only with a proof, otherwise it stays
pending and the approval answers 409). At most 50 proposals can be pending. Writes of a coordinator token are rate
limited per token like its other writes.

## API

All routes answer 404 while the master switch or the `book` area is off, before any sign-in check.

| Route | Who | Purpose |
| --- | --- | --- |
| `GET /api/firm/decisions?state=&topic=&q=&limit=&offset=` | admin, coordinator | list with `total`, `topics`, `states`; each entry carries its allowed `next` states |
| `GET /api/firm/decisions/<id>` | admin, coordinator | one decision |
| `POST /api/firm/decisions` | admin | `{topic, key, state?, text, source?}`; 201 new, 200 replaced, 409 forbidden step |
| `GET /api/firm/requests?state=&project=&q=&open=1&limit=&offset=` | admin, coordinator | list with `total`, `counts` per state, `projects`; `q` also finds `R-12` |
| `GET /api/firm/requests/<id>` | admin, coordinator | one request |
| `POST /api/firm/requests` | admin | `{quote, project?, refs?, source?}` creates an `open` request |
| `POST /api/firm/requests/<id>/status` | admin | `{state, proof?, waiting_for?, refs?, release?}`; 409 for a forbidden step or acceptance without proof |
| `GET /api/firm/proposals?state=pending` | admin, coordinator | proposals |
| `POST /api/firm/proposals` | coordinator token | `{kind: decision|request|request_status, payload}` |
| `POST /api/firm/proposals/<id>/decide` | admin | `{approve: true|false}` |

Answers: 400 invalid input (text says what), 404 unknown id, 409 the state does not allow it. Search treats `%` and `_`
as plain characters. Every write is an audit line (`book.decision.set`, `book.request.create`, `book.request.state`,
`book.proposal.*`) and an event (`book.decision.set`, `book.request.created`, `book.request.state`,
`book.proposal.created`) for the future chief.

## Interface

`#/company/decisions` and `#/company/requests` (admins only, only while the master switch and the `book` area are on; the
*Company* page of the navigation links to both until its own overview exists). Filters for state, project or topic and a
search box; open requests only; every request shows the actions for its allowed next states; accepting asks for the proof,
waiting asks what is awaited; proposals waiting for a decision are listed on top with Approve and Reject. All texts come from
the language catalogs (`book.*` in `frontend/src/i18n/en.json` and `de.json`), the state names, prompts and summaries too.

## Tests

`cd backend && python3 -m unittest tests.test_decisions_requests` covers transitions of both lists, acceptance without proof
(409 for missing, blank and wrong state), the final state, links, validation, filter and search, proposals (nothing changes
before approval, rules apply on approval, pending cap), the deadline watch (one bundled event for many requests, no repeat
inside the pause, new clock after a change, cap, event bus off), the worker job, roles for every route, and switch off
(404, no database created). `cd frontend && node --test tests/*.test.mjs` covers the routes and rules of the views (and, through the language checker,
the catalog entries);
`scripts/book_rundgang.py` photographs and measures all scenes (390 and 1512, light and dark, English and German).
