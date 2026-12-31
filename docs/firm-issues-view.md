# Issue watch view (`#/issues`)

> Entry I3 of the company blueprint ([firm-blueprint.md](firm-blueprint.md), section 4.6). It is the face of the issue
> watch core ([issue-watch.md](issue-watch.md)): same switches (`AIWERKSTATT_FIRM` and `AIWERKSTATT_FIRM_ISSUES`), same routes,
> no new tables. With a switch off the page says so and nothing is called beyond one read; the app behaves as before.
> **Admins only**: the navigation entry is hidden for members and guests, the API answers them 403.

## Pages

| Page | Hash | What it shows |
| --- | --- | --- |
| Cases | `#/issues` | A card per case: `owner/name#number`, kind (issue or pull request), title, stage, reporter (trusted, new, team or unknown), "needs a person" for odd cases and the answer deadline as a coloured dot **and** words. Counts on top (open, overdue, need a person, waiting for a click), filter by repo and by open or all. Refreshes every 15 seconds while the tab is visible. |
| One case | `#/issues/case/<id>` | The stages as a track with "Move on to ..." (forward only), facts (reporter, opened, comments, contributions on record), the odd reasons in plain words, the **analysis** (state, classification, summary, the open question, the proposed task; buttons **Analyse now** and **File as urgent task**), the task of the issue (open it, or file one with your own words), the **proof of the fix** (fix file and text, **Check release** for a version, the failed check steps in plain words, or **No change needed** with a reason), the replies written so far (kind chip, "waits for the proof" on a final reply without one, "posted alone") and the editor. |
| Reporters | `#/issues/reporters` | Search by name, reporters with open cases first. Per reporter (by numeric forge id): switches **Trusted** and **May run alone** (alone needs trusted; switching it on asks first and says what it means, switching it off works at once, also for open cases), open cases, the number of contributions, and the **book**: counts per kind and the last rows (issue opened, comment, edit, ...). |
| Repos | `#/issues/repos` | Watched repos with "Read now" and "Stop watching", a form to watch another repo, and the write-only forge token (only a short fingerprint is ever shown). |

## Replies and posting

The editor writes **drafts**, never posts. Three kinds:

| Kind | Stored as | Meaning |
| --- | --- | --- |
| Interim answer | action `comment`, stage = the case's own stage (reply and later stages count as `release`) | A short answer while the work goes on. The case stays where it is. |
| Final answer | action `comment`, stage `reply` | The answer that says what was done. Can only be approved once the case has a proof (card **Proof of the fix**). |
| Close | action `close`, stage `close` | Closes the issue on the forge; a last word is optional. |

While typing, the preview shows the text exactly as it will be posted, **with the footer** the watch adds (the server sends
it with the list, so the preview cannot drift from the post). A draft waits as **Waiting for a click** with the buttons
**Approve and post** and **Reject**. Approving posts and needs a **fresh confirmation** (purpose `issue.post`, see
[sign-in-security.md](sign-in-security.md)); a failed post keeps the draft as `failed` with the forge's reason and can be
approved again. Rejecting uses the same route and therefore asks as well. Nothing in this view reaches the forge any other way.

## Untrusted text

The view shows only titles, names and drafts written by an admin. All of them are drawn as plain text (never as markup, never
through `innerHTML`); a title that contains `<b>` shows the characters. The only link built from forge data is "Open on the
forge", and only for an `https` address. The issue body itself is not stored by the core and never shown.

## Changes in the backend

- `GET /api/firm/issues` also returns `footer`, `now` (the server clock for the deadline light) and, per case,
  `reporter_trusted` and `reporter_alone`.
- New confirmation purpose `issue.post` for `POST /api/firm/issues/drafts/<id>/decide`.
- I2: the case answer carries `analysis`, `proofs`, `proof`, `analysis_mode` and `footers` (the preview of a draft posted
  alone shows the footer of that way); each proof check carries a `key` that the view translates (`release`, `published`,
  `tag`, `archive`, `file`, `text`, `no_fix`). See [issue-watch.md](issue-watch.md#flow-i2).

## Tests

`cd frontend && node --test tests/issues.test.mjs` pins the routes, the stage, odd-reason and ledger lists against the
backend source, the draft kind mapping, the analysis classes and proof steps against the backend source, the deadline light, the reporter state, the https-only link rule and that every word
exists in English and German. `cd backend && python3 -m unittest tests.test_issue_view` pins the list additions, the
confirmation and that saving a draft posts nothing. `scripts/issues_rundgang.py` walks the pages with placeholder cases at
390 and 1512 px, light and dark, and measures the layout.
