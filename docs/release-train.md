# Release train per repo

> Company entry R1 ([firm-blueprint.md](firm-blueprint.md), section 4.7). Everything here sits behind
> `AIWERKSTATT_FIRM=on` and the area switch `AIWERKSTATT_FIRM_TRAINS` (default on). Switched off, the routes answer 404, no
> table is created and no background thread starts: the app behaves exactly as before. The [releases view](release-view.md) (entry R2) builds on
> this API.

A release train takes one repo from "the default branch has unreleased changes" to "the verified release is latest", with one
rule that is never bent: **nothing is tagged or published without a green gate on exactly the pinned commit.**

## The repo register

Each repo the operator releases from the app has one entry (`PUT /api/firm/repos/<id>`, admins):

| Field | Meaning | Default |
| --- | --- | --- |
| `id` | short slug (a-z, 0-9, `-`) | required |
| `project_id` | the project in the app the repo belongs to (used for the proposed fix task) | empty |
| `remote` | `owner/name` on the forge | required |
| `forge_url` | web address of the forge (https); a self-hosted forge serves the same REST API below `/api/v3` | `https://github.com` |
| `release_kind` | `none` (never released), `tag` (the tag is the release), `release` (tag + release with verified archive), `image` (as `release`, plus container images) | `release` |
| `default_branch` | the branch a release comes from | `main` |
| `version_files` | files that carry the version; the first one is authoritative. `pyproject.toml`, `Cargo.toml`, `package.json`, `VERSION` work without a pattern, anything else needs `{"path", "pattern"}` (a regular expression with one group) | required unless `none` |
| `changelog` | Keep-a-Changelog file with an `## [Unreleased]` section (empty = no changelog) | `CHANGELOG.md` |
| `tag_prefix` | `v` or empty | `v` |
| `delivery` | the delivery forms the release promises (below) | `[{"kind": "source"}]` for `release` |
| `gate` | the gate definition (below) | branch check, version, leak scan |
| `approval` | `manual` (an admin approves each release) or `auto` (a green gate is enough) | `manual` |
| `release_by` | `train` (the train creates the pre-release) or `ci` (the repo's own workflow creates it on the tag; the train waits for it) | `train` |
| `identity` | `Name <address>` for the version commit | `AIWERKSTATT_TRAIN_IDENTITY`, else the forge account's no-reply address |
| `enabled` | a switched-off entry starts no train | `true` |

### Delivery forms

| Form | Example | Checked after publishing |
| --- | --- | --- |
| `{"kind": "asset", "pattern": "...", "archive": true, "checksum": ".sha256"}` | `aiwerkstatt-{v}.tar.gz` | the file and its checksum partner are attached and uploaded; with `archive: true` this is the archive that is downloaded and verified |
| `{"kind": "source"}` | — | without an `archive` asset, the forge's source archive of the tag is downloaded and verified |
| `{"kind": "image", "ref": "registry.example/owner/app"}` | — | `ref:<version>` exists in the registry (anonymous check, public images) |

Placeholders in a pattern: `{v}` (version without prefix), `{tag}`, `{name}` (repo name).

### Gate definition

An ordered list of steps; the first red step ends the gate.

| Step | What it runs | Source in this repo |
| --- | --- | --- |
| `{"kind": "on_branch"}` | the commit is the tip of the default branch or one of its ancestors (fetched fresh) | branch check (`scripts/branch-check`) |
| `{"kind": "version"}` | every version file carries the release version, the changelog has its section and no Unreleased entries are left | release contract (`docs/releasing.md`) |
| `{"kind": "leak_scan"}` | the leak scanner over the files of the commit (`backend/scrub/scan.py`, private overlay via `AIWERKSTATT_SCRUB_RULES`) | leak scan |
| `{"kind": "check", "cmd": "...", "target": "local"}` or a plain string | a command in an unprivileged container of the review runner, on exactly this commit, with the runner's targets and limits (`local` = no network, `online` = network, no credentials) | review runner steps (`backend/review_jobs.py`) |
| `{"kind": "preset", "name": "security_gate"}` | `python3 scripts/security-gate/security_gate.py check . --only dependencies` (target `online`); the repo must contain the script | security gate (`scripts/security-gate`) |
| `{"kind": "preset", "name": "unit_tests"}` | `python3 -m unittest discover -s tests` | — |
| `release_check` (added by itself for `release` and `image`) | after publishing: archive, checksum, version inside, leak scan of the unpacked archive, every delivery form | release check (`scripts/release-check`) |

A green result is stored per repo, commit and gate definition (`train_gates`): the same commit with the same gate stays green
and is not run again; a changed gate definition runs again.

## The life of a train

| State | What happens | Leaves to |
| --- | --- | --- |
| `frozen` | fetch the default branch, pin its tip, assign the version: Unreleased entries → next version (patch for fixes and security only, minor for added/changed/deprecated, major for removed or `BREAKING`, a minor step while the major is 0), or the version already set at merge when the version file is ahead of the newest tag. Version files and changelog are rewritten in a **version commit** on top of the pinned tip, pushed **fast-forward only**; the pinned commit is that version commit. Moved branch → pinned again (at most five times). Nothing new → `cancelled` | `gating` |
| `gating` | the gate on exactly that commit | `awaiting_approval`, or `tagging` with `approval: auto`; red → `red` |
| `awaiting_approval` | an admin approves with a fresh confirmation | `tagging` |
| `tagging` | the gate result is checked again for exactly this commit, the commit must still be on the default branch; the tag is created on exactly this commit through the forge API (an existing tag on another commit is never moved: `failed`); kind `tag` ends here as `published`; otherwise the release is created as a **pre-release** (or the train waits for the one the repo's CI creates) | `waiting_release` |
| `waiting_release` | until the release exists, is no draft and every announced asset is uploaded. A release the forge already marked latest before the train verified it → `failed` | `verifying` |
| `verifying` | download the archive (checksum when declared), unpack it safely (no absolute paths, no `..`, no links leaving the folder, no devices, at most 2 GB / 100,000 files), compare the version files inside, leak scan of the unpacked files, every delivery form | `promoting`; a finding → `failed`, the release **stays a pre-release** |
| `promoting` | set the latest marker, read it back | `published` |

Terminal states: `published`, `red`, `failed`, `cancelled`. Every step is idempotent and its state is in the database, so a restart
continues where it stopped; a container step that was running during a restart runs again (its half result is never trusted).

**One train per repo:** a partial unique index on `release_trains` refuses a second open train (also past the API); starting one
answers 409 with the number of the running train.

## Events

`release.train.started`, `.pinned`, `.green`, `.approved`, `.tagged`, `.published`, `.cancelled`, and:

- `release.train.red`: the red steps and a **proposed fix task** (`proposal: {action: "fix_task", project, title, text}`) for the
  Chief or a human to file;
- `release.train.blocked`: verification found something (or a tag/branch rule was hit); the release stays a pre-release;
- `release.train.stalled`: the train sat in one state for more than two hours (once per state).

Audit lines: `repo.create|update|delete`, `train.start`, `train.approve`, `train.tag`, `train.promote`, `train.cancel`.

## Approval and roles

| Route | Who |
| --- | --- |
| `GET /api/firm/repos`, `GET /api/firm/trains[?repo=&limit=]`, `GET /api/firm/trains/<id>` | admin, coordinator token (read) |
| `PUT` / `DELETE /api/firm/repos/<id>` | admin (signed in) |
| `POST /api/firm/repos/<id>/train` | admin: start |
| `POST /api/firm/trains/<id>/cancel` | admin |
| `POST /api/firm/trains/<id>/confirm` | admin: fresh confirmation for this train → `{token, expires_in, phrase}` |
| `POST /api/firm/trains/<id>/approve` with `{"confirm": token}` | admin; without a token 403 `{confirm_required: true, purpose: "release"}` |
| `GET /api/firm/trains/<id>/log/<step>` | admin: tail of a step log |

The confirmation token is single use, valid for 120 seconds and bound to the train, its commit, version, gate and the admin who
asked for it. **Releasing is never a Chief matter:** no token profile reaches a write route (they also refuse any token
explicitly). When the generic fresh confirmation of the sign-in security entry is in place, these routes use its purpose
`release`.

## Credentials

The train uses the forge connection of the app (the token stored when connecting the forge account). It is sent only as the
`Authorization` header of HTTPS requests to the forge API, and to git only through the environment of the one child process that
needs it (`GIT_CONFIG_*` extra header for the forge host): never in a command line, a remote address, `.git/config` or a log;
error text is washed. A download redirect to the forge's storage host is followed without the token.

## Where things live

- Code: `backend/firm/release_train.py` (register, gate, versions, trains, verification), `backend/firm/forge.py` (forge and
  registry adapters), `backend/firm/mirror.py` (bare mirror per repo below `<workspaces>/.release-mirrors/<id>`, version commit
  with git plumbing on a private index), `backend/release_api.py` (routes, real adapters, background tick every 15 s).
- Step logs: `<data>/firm/trains/<train>/step-<n>.log`.
- Service register entry `release-train`; kill switch file `<data>/firm/OFF-release-train` pauses every train (nothing is lost).
- The tick runs in the web container, because check steps start containers through the Docker socket proxy only it can reach.

## Example: this repo

```json
{
  "remote": "owner/AIWerkstatt",
  "release_kind": "release",
  "version_files": ["pyproject.toml"],
  "delivery": [{"kind": "asset", "pattern": "aiwerkstatt-{v}.tar.gz", "archive": true, "checksum": ".sha256"}],
  "release_by": "ci",
  "gate": [{"kind": "on_branch"}, {"kind": "version"}, {"kind": "leak_scan"},
           {"kind": "check", "cmd": "cd backend && pip install -q -r requirements.txt && python3 -m unittest discover -s tests", "target": "online"},
           {"kind": "preset", "name": "security_gate"}]
}
```

## Tests

`cd backend && python3 -m unittest tests.test_release_train` — versions and changelog, register validation, one train per repo
(also in the database), the whole train against a real bare origin and a forge stand-in (version commit fast-forward, tag on
exactly the gated commit, pre-release, verified archive, latest), red gate without a tag and with a fix proposal, leak in the
commit, leak in the published archive (never latest), wrong checksum and version, a moved or rewritten branch, an existing tag on
another commit, tag-only repos, a release made latest by others, stall event, restart, cached green gate, kill and area switch,
confirmation rules, no token in argv, URLs or error text, safe extraction, API switch, roles and the admin flow.

## Network failures

Reads from the forge API (`HttpForge._call`, GET only) are repeated after a short pause on a network error, a server error or a rate limit: up to four attempts, pauses of 10, 30 and 90 seconds. Authorisation and lookup errors (401, 403, 404, 422) are never repeated, and neither is any write, so a tag or release is never created twice.
