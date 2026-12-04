# Chat with the Chief

Plan entry C3 of the company part (see [firm-blueprint.md](firm-blueprint.md), section 4.4). It builds on the
[Chief runtime](chief-runtime.md) and runs only while `AIWERKSTATT_FIRM=on` and the area switch `AIWERKSTATT_FIRM_CHIEF`
is not `off` (there is no switch of its own). With the master switch off the app behaves exactly as before: every chat
route answers 404, no table is touched, the navigation has no chat entry.

The page is `#/chat`; it is also the home of the app (empty address) and shows under every message the tasks the Chief made of it, see [chief-central.md](chief-central.md). The [company view](firm-view.md) shows an **Open chat** button on its Chief card. Phone first:
the entry field sits at the bottom above the bottom bar, and above the on-screen keyboard (the page watches the
`visualViewport`).

## State of every message

Each message from a person is stored in `chat_messages` and has one of three states:

| State | Meaning |
| --- | --- |
| `sent` | stored; the event `chief.message` is out and wakes the Chief at once |
| `seen` | the wake batch that carried it was filed into the Chief thread |
| `answered` | the Chief wrote a reply that names this message in `reply_to` |

**Every message needs its own reply, so no message is left without an answer.** A message that is not `answered` is marked
("Waiting for a reply") and counted in the header. A reply names exactly one message: `aiw reply <number> "<text>"`. Two
messages need two replies; there is no call that settles several at once. The wake text tells the Chief the chat number
(not the event number) and says so. `aiw say "<text>"` is a note that answers nothing (never a substitute for a reply).

## Cards

* **Question** (`aiw ask`, [chief-runtime.md](chief-runtime.md)): the card shows the text and one button per option; a
  question without options has an entry field. The answer goes back as the event `chief.answer`. Members may answer
  while writing is allowed for them.
* **Proposal** (observer mode, or leading mode over budget): the card shows the action (new task, follow-up, queue
  priority), a one-line summary and the reason. **Approve** / **Reject** are for admins. A proposal that starts agent work
  (`task`, `followup`) is **critical**: approving it uses the route `POST /api/firm/chat/proposals/<id>/approve`, which
  asks for a fresh confirmation (purpose `chief.proposal`) while sign-in security is on. With sign-in security on, the
  older route `POST /api/firm/chief/proposals/<id>/decide` refuses to approve a critical proposal (403, names the chat
  route) and still rejects any proposal and approves the others (queue priority).

## Chips

* **State line**: `thinking` (a run is going), `quiet` (idle, nothing open, woke in the last 30 minutes), `asleep`, `off`.
* **Mode** (admin): `off`, `observer`, `leading`, with a short explanation under the chips. Changing it needs a fresh
  confirmation (`chief.mode`, the route of entry C1). Others see the mode as a read-only chip.
* **Model and effort** (admin): the choices of the Chief's provider (`PUT /api/firm/chat/model`, fresh confirmation
  `settings`; the Chief project is created on the first change if it does not exist yet). Others see the model.
* **Members may write** (admin checkbox, `PUT /api/firm/chat/settings`, fresh confirmation `settings`, default on).
* **Unread**: the count of messages and cards of the Chief after the person's read marker (kept per person, only moves
  forward). It shows as a badge on the navigation entry and clears while the chat is open.

## Chat protection

Text that looks like a credential (`firm.wash.looks_secret`, the same rules as the leak scanner) is **not sent**. The
page shows "This looks like a key. Use the credential mask?" with **Open mask** (the providers dialog) and **Send anyway**.
The route answers `409 {looks_secret: true, rules: [...]}`: the rule names, never the match. Sending anyway stores and
forwards the **washed** text (the value is replaced by `[redacted:<rule>]`), so it reaches no table, event or log. The
same holds for the free-text answer of a question. Text the Chief writes is washed as well.

## Attachments

At most **3 per message, 2 MB each**, on a positive list: images `png`, `jpeg`, `gif`, `webp`; text `txt`/`log`, `md`,
`csv`, `json`. The server checks the first bytes of an image against its type, the name against the type, text as UTF-8
without NUL, and **washes text**. No svg, no html, nothing else. Files are served from
`GET /api/firm/chat/attachments/<id>` with the stored type, `X-Content-Type-Options: nosniff` and
`Content-Security-Policy: default-src 'none'; sandbox`. The Chief sees the names and the washed text of text files in its
wake text; images are only named (it has no way to view them). Images are not re-encoded, so their metadata stays.

## Rights

| Who | Reads | Writes | Decides |
| --- | --- | --- | --- |
| admin | yes | yes | proposals, mode, model, member setting |
| member | yes | while `chat_member_write` is on (default) | nothing |
| guest | **no chat** (403, no navigation entry) | no | no |
| Chief token | its own routes only | `reply`, `say` (and the C1 routes) | nothing |

All lines are in `backend/firm/access.py`; `tests/test_access_matrix.py` pins them.

## Routes

| Route | Method | Who | What |
| --- | --- | --- | --- |
| `/api/firm/chat?since=&limit=` | GET | member, admin | messages (oldest first, newest page), unread, open count, state line, mode, model block, limits |
| `/api/firm/chat/messages` | POST | writer | `{text, attachments:[{name, mime, data (base64)}], force}`; 201, or 409 (looks like a key) |
| `/api/firm/chat/read` | POST | member, admin | `{upto}` moves the read marker |
| `/api/firm/chat/attachments/<id>` | GET | member, admin | the file |
| `/api/firm/chat/questions/<id>/answer` | POST | writer | `{answer, force}` |
| `/api/firm/chat/proposals/<id>/approve` | POST | admin, `chief.proposal` | approve (critical or not) |
| `/api/firm/chat/settings` | PUT | admin, `settings` | `{member_write}` |
| `/api/firm/chat/model` | PUT | admin, `settings` | `{model, effort}` |
| `/api/firm/chief/reply` | POST | Chief token | `{reply_to, text}`: answers ONE message of a person |
| `/api/firm/chief/say` | POST | Chief token | `{text}`: a note |

The older admin route `POST /api/firm/chief/message` now goes through the same path (the message shows up in the chat; its
text is washed, never held back).

## Data

`chat_messages` (id, author `human|chief|system`, by, kind `text|question|proposal`, body, reply_to, state, ref,
created, seen, answered) and `chat_attachments` (message, name, mime, size, data). A card's `ref` is the id in
`chief_questions` / `chief_proposals`; its live state is read from there. Read markers live in the company key/value
table (`chat_read:<name>`), the member setting in `firm_settings`.

## Tests and walk-through

`cd backend && python3 -m unittest tests.test_chat tests.test_chief_runtime`, `cd frontend && node --test tests/*.test.mjs`,
`scripts/chat_rundgang.py` (fixture walk-through, 390 and 1512, light and dark, with the layout check).
