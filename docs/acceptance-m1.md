# Interim acceptance of milestone 1 (plan entry Z1)

Milestone 1 is the company base: core, company view, chat with the Chief, knowledge and the quota accounts. Before the
next block is built on top of it, one script walks the whole base the way a person does, on **real instances** (no
fixtures, no intercepted answers), and one test pins the role table.

```
cd frontend && npm run build
python3 scripts/acceptance_rundgang.py --out OUT --breiten 390,1512 --farben hell,dunkel --basis-ref v0.54.1
```

`--basis-ref` builds the old UI from a git tag (needs `npm ci` in `frontend/`); `--basis-dist` takes a finished build.

The backend needs Flask, the browser part Playwright (Chromium for the wide width, WebKit for the phone). The review
runner's image has no Flask, so the walk runs on a machine that has both (`nas_rundgang.py --lokal`). A busy machine
stretches every wait: `RUNDGANG_ZEIT` (default 3) is the factor. `--teil on` or `--teil off` runs one half.

## What it does

Each round starts a fresh instance (throwaway data directory, demo provider, six users: two admins, three members, one
guest) with `AIWERKSTATT_FIRM=on`, sign-in security on, and a seeded conversation (a message, a question with buttons, a
proposal).

| Step | What is checked |
| --- | --- |
| Sign-in with a second factor | an administrator sets up the authenticator app (QR, recovery codes), signs out and in again with the second step, a wrong code is refused with a visible message, the critical write *add a user* asks for the code and goes through with it |
| Tabs and links | every navigation entry opens its page (drawn, no raw text, no raw catalog key, no HTTP 5xx, no refused read, console without errors); on the company page the links *Flow*, *Capacity* and *Quota per account* lead to their pages |
| Chat | the seeded question is answered by a button, the proposal is approved (asks for the fresh confirmation, PIN for a user without a factor), a message is sent and shows up |
| Knowledge | a new lesson, an edit, search with marked hits and the empty hit list, history with two revisions and the line diff, restore |
| Capacity and accounts | slots per department, the flow page, the quota page with the demo account |
| Two languages | chat, company and knowledge in German: the German words are there, the English ones are gone |
| Role matrix | admin, member and guest: the navigation each role is offered, the answer of the API to the same calls from the signed-in page (read and write), no write control in the page, pages typed by hand that a role may not use |
| Switch off = the old app | see below |

Every scene is photographed and measured with `scripts/layout_check.py` (see [layout check](layout-check.md)); the walk exits
1 on a failed step, raw text, a console error or an open layout finding.

## Role matrix

Pinned by `backend/tests/test_acceptance_rundgang.py` (the same table against the Flask routes, in seconds) and walked by
the script in the browser. The full per-route matrix, including every token profile, is `tests/test_access_matrix.py`.

| Navigation entry | admin | member | guest |
| --- | --- | --- | --- |
| Chief (chat), Knowledge | yes | yes | no |
| Projects, Company, Plans, Releases, Updates | yes | yes | yes |
| Issues, Reports | yes | no | no |

| Call | admin | member | guest |
| --- | --- | --- | --- |
| `GET /api/firm`, `/capacity`, `/flow` | 200 | 200 | 200 |
| `GET /api/firm/chat`, `/knowledge` | 200 | 200 | 403 |
| `GET /api/firm/reports`, `/issues` | 200 | 403 | 403 |
| `POST /api/firm/chat/messages` (empty body) | 400 | 400 | 403 |
| `PUT /api/firm/knowledge/doc` (empty body) | 400 | 403 | 403 |
| `PUT /api/firm/chief/mode` (empty body) | 400 | 403 | 403 |
| `POST /api/firm/capacity/departments/build/off` | 403 (asks for the fresh confirmation) | 403 | 403 |
| any of them, signed out | 401 or 403 | | |

## Switch off = the old app

A second instance without `AIWERKSTATT_FIRM` is photographed on the scenes of the README (the gallery, a project, the
providers dialog) and checked:

* no navigation is drawn, a firm hash (`#/company`, `#/chat`, `#/knowledge`, `#/updates`) shows no firm page;
* `/api/me` does not report the company part as on, every checked `/api/firm` route answers 404;
* the page itself makes no request to `/api/firm` at all;
* with `--basis-dist` (a build of the old UI, here the last tag before the company part, `v0.54.1`, served by its own
  backend with the same seed) the gallery and the project page are compared pixel by pixel with the old UI. A pixel counts
  when its channels differ by more than 64 in sum (a tweaked tint passes, a moved or new element does not); at most
  0.1 % may differ (`--tolerance`; the animated dots of the *building* chip are what remains). The differing places are
  written next to the photo as `…-diff.png`.

Deliberate exceptions, with the reason: the header is left out and each page is compared from its "Check for updates" button down, the first thing under the header in both builds, because
the language switch is not behind the company switch (public first, [i18n](i18n.md)) and the phone header became a menu sheet
since the old build, also independent of the switch; the providers dialog is photographed and checked for company parts but not
compared, because it gained the guided sign-in and the Copilot entry since the old build, independent of the switch. The
project colours are seeded the same in both instances (`PYTHONHASHSEED`), since a project's accent is drawn from a hash.

## Findings of the first walk

Findings go to the plan entries they belong to; only the very small ones are fixed here.

* **Wrong PIN or wrong second-step code reads "You are signed out"** (sign-in security, S1): the server answers 401 with
  a sentence ("The code does not match."), and `friendly.ts` turns every 401 into the signed-out message. The login form
  shows the signed-out text, empties the code field and keeps the pending step. Needs its own catalog key per case
  (`login.wrongPin`, `login.wrongCode`) and a rule that the login calls are not mapped by status alone.
* **A guest who types `#/chat` or `#/knowledge`** gets a bare red sentence with no title and no way back; a member on
  `#/issues` or `#/reports` gets the page title and a card ("Only admins can see and answer issues."). One shape for both
  would be calmer (chat and knowledge entries, C3 and M2).
* **The side navigation starts at another height on each page** (wide): the German company page starts it 40 px lower than the
  chat (the heading row above the content), so the navigation jumps when you change page (navigation, G2).
* **Revision list in the knowledge history** (phone): the chosen row's frame reaches past the padding of its card.

## Related

[firm blueprint](firm-blueprint.md) · [sign-in security](sign-in-security.md) · [chief chat](chief-chat.md) ·
[knowledge view](knowledge-view.md) · [layout check](layout-check.md)
