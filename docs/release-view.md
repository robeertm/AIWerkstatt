# Releases view

> Company entry R2 ([firm-blueprint.md](firm-blueprint.md), section 4.7). Behind `AIWERKSTATT_FIRM=on` and the area switch
> `AIWERKSTATT_FIRM_TRAINS` (the same area as the [release train](release-train.md)). Switched off, the page shows the
> gallery as before and `GET /api/firm/releases` answers 404.

`#/releases` shows, for every registered repo:

* **main against latest** — the version on the default branch, how many commits it is ahead of the last release tag, the
  last published release, and the version the next train would make (with the bump kind read from the changelog).
* **Unreleased entries** — the bullet lines under `## [Unreleased]` (at most 14, washed, long lines cut).
* **The train** — the running one, otherwise the last one: seven stations (freeze, gate, approval, tag, files,
  verify, latest) as dots with the word "stopped here" or "failed here" where it ended, every gate step with green, red or
  running, its duration, its detail and a washed excerpt of its log.
* **Why it is stuck** — one sentence and who is on it (admin, the repo's workflow, the forge, the train itself), with how
  long it has been so: paused by the kill switch, stalled, waiting for approval, no container runtime, waiting for release
  files, a step is retried, last gate red, last train failed, the forge or repo cannot be read.
* **Buttons** (admins only): *Start train* (fresh confirmation, purpose `release`), *Approve release* (the train's own
  single-use confirmation: the admin types the words `repo@commit tag` shown, the page asks for the token and approves
  with it; a second factor is not asked twice), *Cancel train*, *Look again*. Members and guests get no access to the page;
  a coordinator token reads the document but sees no buttons (`can_write` false).

Stuck repos are listed first, then running trains, then repos with unreleased work, then the quiet ones.

## Reading without waiting

The page never makes the server wait for the forge. The train's own tick (`release_view.refresh_due`, at most every five
minutes per repo, at once when an admin asks via `POST /api/firm/repos/<id>/refresh`, answer 202) fetches the branch and
the tags into the repo's bare mirror, reads the version file and changelog at the tip and asks the forge for the latest
release. The result lives in memory (`Service.status`); `GET /api/firm/releases` only reads that, the register and the
trains. A repo that cannot be read keeps its last known numbers marked stale and shows the reason; it is never hidden.
The look never raises into the tick and never stops a train.

## Washing

Every text that came from outside (changelog lines, step logs, error text) passes `wash.clean` (secret rules, control
characters, length); the forge token is also cut out by value. The document has no raw paths or hosts of the operator.

## Document

`releases/1`: `{format, generated, paused, can_write, stations, repos: [{id, name, remote, project, kind, branch, enabled,
approval, release_by, status: {ok, error, state, stale, fetched_at, age_s, main, latest, unreleased}, refreshing, train:
{id, state, open, version, tag, commit, since, hours, stalled, error, pipeline, steps, verify, bump, phrase}, blocker:
{code, detail, hours, on_it}, actions: {start, refresh, cancel, approve}}]}`. `status.state` is one of `current`,
`unreleased`, `version_set` (the version was raised but not released), `unlogged` (commits after the release without a
changelog entry) or `unknown`.

## Access

`firm_releases_get` is an admin read (and a coordinator-token read); `firm_repo_refresh` is an admin write; the train
start needs the fresh confirmation `release`. All three have their line in the role table
(`backend/firm/access.py`), checked by the matrix test.

Tests: `backend/tests/test_release_train.py` (class for the view), `backend/tests/test_access_matrix.py`,
`frontend/tests/releases.test.mjs`.
