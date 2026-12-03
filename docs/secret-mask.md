# Secret washing and the credential mask

> Entry S2 of the company plan. Part of the company core: it needs `AIWERKSTATT_FIRM=on` and the area switch
> `AIWERKSTATT_FIRM_SECRETS` (default on while the master switch is on). With the master switch off nothing here runs and
> the app behaves as before.

Two things keep credentials where they belong: **washing** (nothing that looks like a credential leaves in text) and the
**mask** (credentials go in through one write-only door).

## Washing: `backend/firm/wash.py`

One function family for every output the company part shows or sends:

| Place | What is washed | Profile |
|---|---|---|
| Chat | task title, request and follow-up text, before they are stored **and** before they are handed to the agent; the timeline of a task | people (`strict=False`) |
| Live feed | every string of every entry the web app hands out for a run | people |
| Knowledge | the notes shown from the project knowledge folder | people |
| Event payloads | every string of a payload before `events.emit` stores it | people |
| Notifications, mail subjects, the night report, issue-watch posts | title and text | strict |

A finding is replaced by `[redacted:<rule>]`, where `<rule>` is the name of the rule that matched (for example
`[redacted:github_pat_classic]`). The found value is never logged, never returned and never stored, not even masked; the
log line carries the place and the rule names only (`aiwerkstatt.wash`, level info).

**One net of patterns.** The rules live in `backend/scrub/rules.default.toml`, the file the leak scanner reads before every
push. `scrub.scan.wash_rules()` turns the same data into a net for text; `wash.py` has no pattern list of its own (a test
fails if one appears). Optional fields per rule: `scope` (`both` default, `scan` = files only, `wash` = text only),
`strict` (only in the strict profile) and `keep` (replace only what follows a capture group, e.g. keep `https://`). A
private overlay of a maintainer (`AIWERKSTATT_SCRUB_RULES`) is a release-time deny-list and is not part of everyday text.

**Two profiles.** Notifications and reports use the strict profile: a false positive costs one word, so long hex strings
and long mixed tokens are removed too. Text between people keeps commit hashes, so the people profile skips the rules
marked `strict`.

API: `clean(text, limit, multiline, strict, where)`, `redact(text, strict)` (text and the rule names found),
`findings(text)`, `looks_secret(text)` (for the chat protection: ask before sending, name the rules, never the match),
`clean_data(obj)` (every string of a JSON-like value), `dirty(text)`.

## The mask: `backend/firm/secret_mask.py`

Provider keys (`PUT /api/firm/accounts/<id>/secret`), forge tokens (`PUT /api/firm/issues/forges/<forge>/token`),
notifier credentials (`PUT /api/firm/notify/secret/<name>`) and registry read tokens
(`PUT /api/firm/update-watch/registries/<host>/secret`) are **written only**:

* the answer is exactly `{"ok": true, "fingerprint": "ab12…ef56"}`;
* no route returns a stored credential, and no read route exists (a test walks the route table);
* the request body is never logged; refusals never repeat the value;
* the audit chain gets the action and the name, never the value;
* every one of these writes needs the fresh confirmation of the sign-in security (purpose `secrets` or `providers`), and
  only admins may call them.

The **fingerprint** lets a person tell credentials apart without making them guessable: HMAC-SHA-256 of the value under an
instance secret (the *pepper*, 64 hex characters, created on first use and kept in the company key/value table), first
four and last four hex characters of the digest. Two instances show different fingerprints for the same key. The overview
lists of the forge tokens and registry tokens show the same fingerprint instead of a plain hash.

The credentials themselves stay in the app's `secrets` table, as before; the mask changes how they enter and what comes
back, not where they rest.

## "No credential in argv"

`/proc/<pid>/cmdline` is readable by every local user. `backend/tests/test_git_credentials.py` holds two guards:
a line scan over the whole shipped code (credential URLs, Authorization headers, `extraheader`) and, new, a syntax-tree
guard over `backend/firm`, the rest of `backend` and `agent-runner`: every call that starts a program, and everything
`build_argv` returns, is checked; a variable argument list is followed through its assignments and `append`/`extend`
calls. A name that says token, secret, password, credential, api key, bearer, authorization or oauth, an Authorization
header, a `--token`-style option or credentials in front of a host fails the test. Secrets reach a program through its
environment or a file.

## Tests

`cd backend && python3 -m unittest tests.test_wash tests.test_secret_mask tests.test_git_credentials`, and
`python3 backend/scrub/scan.py .` (no blocking finding). `test_secret_mask` puts a canary value through every write route
and then looks for it in every answer, log line, audit line, file and table (the `secrets` table is the one allowed
holder). Stand-ins in tests are assembled at run time; no test file holds a complete credential look-alike.
