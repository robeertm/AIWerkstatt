# In-app updater

AIWerkstatt updates itself with one click from the admin header: **What's new & update** opens a dialog with the
release notes of the new version, then **Update now** (or **Update after current tasks** while agents work).

## What it installs

Always the **latest published release** — the one that `releases/latest` of the repository names. A tag push creates a
pre-release first; only after the promote step has downloaded and checked the published archive does the release
become "latest" (see [releasing.md](releasing.md)). So an install never receives commits that did not pass the release
gate, and never the head of a branch.

## How it works

The web container cannot replace itself, so a small `updater` sidecar runs `scripts/self-update.sh` (it reaches
Docker only through the hardened socket proxy, see [security.md](security.md)). The script picks the way by itself:

| Install | Target check | Swap | Backup | Rollback |
| --- | --- | --- | --- | --- |
| **git checkout** (`git clone`) | fetches exactly the release tag; the version inside the tag must be the version on the tag | fast-forward of the branch to the tag commit (a detached checkout moves to the tag); refused when the tag is not a descendant of what runs (local commits) | `refs/aiwerkstatt/pre-update` | back to the recorded commit |
| **release zip / archive** (no `.git`) | downloads `aiwerkstatt-<v>.tar.gz` **and** `aiwerkstatt-<v>.tar.gz.sha256` from the release; no checksum file or a wrong checksum = no update; every entry must lie below `aiwerkstatt-<v>/`; the version inside must be `<v>` | unpacks into `.update/stage`, moves the old top-level files into `.update/backup`, moves the new ones in | `.update/previous` (kept until the next update) | old files back, new-only files removed |

Then, for both: build the images, create or recreate the app services of the new compose file (see below), and wait
until `/api/health` answers with the new version. If the build, the recreate or the health check fails, the old version
comes back and is rebuilt.

**Encrypted secrets and going back.** From the version that encrypts the stored secrets on (see
[security.md](security.md#encryption-at-rest)), the first start of the new version encrypts the existing provider keys
and tokens once. An older version cannot read them: if an update is rolled back after the new version already started,
or you install an older version by hand, re-enter the provider keys and tokens there, sign in again and set up the
authenticator app again (the sign-in cookie key and the authenticator secrets are encrypted the same way). Keep `<data>/secret.key` in every
backup of the data volume.

## Going back

`sh scripts/self-update.sh --previous` only asks: it prints the version one could go back to (nothing when there is
none), takes no lock and writes nothing. A git checkout offers the version at `refs/aiwerkstatt/pre-update` when that
commit is a real ancestor of the running one; a zip install offers the version recorded in `.update/previous`. It is
never the running version.

`sh scripts/self-update.sh --rollback` goes back to it with the same guarantees as an update: one run at a time (exit 7),
a pre-check that changes nothing (exit 5 nothing to go back to, exit 2 local changes in tracked files of a git
checkout, exit 8 a `docker-compose.yml` edited in place of a zip install, or an old compose file that does not work with
the install's `.env` / `docker-compose.override.yml`), then the swap (git: the branch moves back to the recorded commit,
a detached checkout moves detached; zip: the running files go to `.update/backup`, the files of `.update/previous` move
in), build, recreate and the health check with the old version. If any of that fails, the version from before the
attempt is restored (exit 10; exit 11 when even that fails). Services the old version does not know are removed once it
is healthy, volumes never. Afterwards there is no further step back (the recorded state is dropped, the file list and
the compose checksum of a zip install describe the old tree again); the next update works as usual. The files of the
version left stay in `.update/backup` until the next update or the next way back. The warning about encrypted secrets
above applies. After a way back the app holds the version (it does not offer the newer one again by itself).

## Compose changes travel with the update

A release may change `docker-compose.yml`: a new container (such as the `firm` company worker), a new variable with a default,
a changed mount or a new named volume. The update applies that without hand work:

- **Before the swap** the new file is checked together with the install's `.env` and `docker-compose.override.yml`
  (`docker compose config`). If it does not fit (for example an override names a service the release dropped), the
  update stops with exit 8 and a plain message; nothing is changed.
- **After the swap** every image is built and every app service of the new file is created or recreated
  (`docker compose up -d --no-deps <services>`): new containers start, new variables take their default unless `.env`
  sets them, new volumes are created. Services the release no longer has are removed once the new version is healthy.
  Volumes are never removed.
- **On rollback** the services the new release added are stopped and removed first, then the old files come back and
  the old services are recreated with their old configuration.
- `dockerproxy` and `updater` carry the update itself and are never recreated from inside (that would cut the run
  off). When a release changes them (or the updater image), the result says so; the next `docker compose up -d` applies
  it — the launchers (`AIWerkstatt.command`, `.bat`, `.sh`) run exactly that on every start.

**Your own settings:**

- `.env` is never touched; compose merges it, your values win over the defaults.
- Put compose changes into `docker-compose.override.yml`. It is never touched either, compose merges it with every new
  release, and it is part of the check before the swap.
- A `docker-compose.yml` edited in place is never overwritten: the update stops (exit 8 for zip installs, exit 2 for git
  checkouts) and says how to move the edits into the override file. A zip install compares the file with what the
  running release shipped (the checksum recorded by the last update, or on the first update the running release's own
  archive); if that cannot be read, the update goes on and the old file stays in `.update/previous`.

**Never touched:** `.env`, `docker-compose.override.yml`, `data/`, the named volumes (database, provider keys, workspaces, events, knowledge),
`.git`. Files a release no longer ships disappear on the next archive update (the list of installed files is kept in
`.update/manifest`).

The outcome of each run is written to `.update/last-result` (`<code> <epoch> <text>`); the web app reads it through the
updater container and shows a failed or rolled-back update in the banner.

| Exit | Meaning |
| --- | --- |
| 0 | updated, or nothing to do |
| 2 | local changes in tracked files (git) |
| 3 | release information, download or remote not reachable |
| 4 | the tag is not a fast-forward of the checkout (git) |
| 5 | version problem (not newer, no valid tag, version inside differs from the label); `--rollback`: nothing to go back to |
| 6 | checksum file missing or wrong, archive unreadable or with paths outside its folder |
| 7 | another update is running |
| 8 | compose problem: the new file does not fit `.env` / `docker-compose.override.yml`, or `docker-compose.yml` was edited in place; `--rollback`: the same for the old file |
| 10 | rolled back to the previous version (also: the way back failed and the version from before the attempt is back) |
| 11 | rollback incomplete (old files stay in `.update/backup`; run `docker compose up -d --build`) |

## Never during running tasks

`POST /api/update/install` refuses with **409** while an agent run is alive (a runner container works) and starts
nothing. The dialog then offers **Update after current tasks** (`{"when": "after_tasks"}`):

1. new tasks wait in the queue (nothing is dropped; follow-ups into a run that already works still reach it),
2. the running tasks finish,
3. the update starts by itself (`DELETE /api/update/install` cancels it until then).

During the install new tasks keep waiting, until the updater reports a result, a new web process with the new version
starts, or at the latest after `AIWERKSTATT_UPDATE_HOLD_MAX_S` (default 3600 s). The state lives in
`update-state.json` on the data volume; `GET /api/update/status` shows phase, running and waiting tasks and the last
result.

## Automatic update at night

Off by default; an admin switches it on in **Updates** (`PUT /api/update/settings` with `{"auto": true}`, audit entry
`update.auto_switch`). Once on, the web app looks every minute at the window **02:00–05:00 local time of the web
container** (`TZ`). Inside it the stable version installs by itself with exactly the run of a click: the same
guard (new tasks wait, running ones finish first), the same updater script with its pre-check, backup, health check and
automatic way back. It stands back, and says why on the page, when:

- the admin holds a version (below),
- the update search is switched off (`AIWERKSTATT_UPDATE_CHECK=off`) — it never contacts GitHub for the sake of it,
- an update is already scheduled or running, or there is no updater,
- the new version has been published for less than a day (`published_at`; without a date this rule is skipped),
- that version was already tried automatically — one try per version, so a rolled-back version is never retried by
  itself; a newer version is a new chance and a click is always possible.

An automatic update that is still waiting for running tasks when the window ends is cancelled. Every automatic start
writes the audit entry `update.auto` (actor `auto`).

## Hold this version

**Hold** keeps the running version: the banner and update notices disappear, an install request is refused with
`409 held`, and the night update does not start. The hold is a version number in `update-settings.json` on the data
volume; release it on the same page. After a way back through the app the version is held automatically.

## Back from the app

The Updates page offers **Back to X.Y.Z** when `self-update.sh --previous` names a version (see "Going back" above).
It asks first (what stays, the warning about encrypted secrets), then `POST /api/update/rollback` with the same guard as
an update (`409 busy` while tasks run, **after current tasks** possible) starts `self-update.sh --rollback` in the
sidecar. The page follows the health URL and reloads when the old version answers.

## Set up the updater (installs without the sidecar)

The `updater` service is in the compose file, so a normal install has it from the first start. An install that was
started some other way can lack it. Then the update dialog and the Updates page show **Set up the updater**
(`POST /api/update/setup-updater`, admin): the app builds the sidecar image from the recipe shipped in its own image if it
is missing and creates the container through the same hardened Docker proxy, with the install folder mounted at its
host path and the compose labels of the install, so a later `docker compose up -d` adopts it instead of making a
second one. It needs the app to run from a compose project (the labels name the folder); otherwise it says so in
plain words and the launcher in the install folder adds the updater on its next start. A command is never shown as the
main path.

## Release notes

`GET /api/update` carries the body of the release (the CHANGELOG section of the tag, which `release.yml` uses as the
release text) as `notes`. The dialog shows it as plain text blocks; no HTML from the notes reaches the page.

## Switch

`AIWERKSTATT_UPDATE_CHECK=off` stops the automatic check; the "Check for updates" button still asks on an admin's
click. Without the `updater` service there is no one-click update; the dialog and the Updates page then offer
**Set up the updater** (see below), and the README's "Update" section remains the manual fallback.

## Test bench

- `backend/tests/test_self_update_script.py` — the script against a throw-away git origin, a local releases folder
  (file:// URLs) and a fake `docker` that reads compose files (services, profiles, overrides, config hash, running
  containers). Starting point is the compose file of the last public release; for zip and git installs: a new
  service, variable and mount arrive, a failed build or silent health URL removes the new service again, an invalid
  new file or an override that no longer fits changes nothing, the override is kept, a dropped service is removed, a
  changed proxy is reported, an in-place edit is refused. Also: tag instead of branch head, not promoted = not taken, older or mislabelled
  release refused, archive with wrong or missing checksum / foreign paths / wrong version changes nothing, rollback
  on build failure and on a silent health URL (old tree restored byte for byte), data and `.env` kept.
- `backend/tests/test_self_update_rollback.py` — `--previous` and `--rollback` for git and zip installs: the old version is named and
  comes back (data, `.env`, override kept, no second step back, update works again), nothing to go back to changes nothing, a
  silent health URL or failing build falls back to the version before the attempt (files byte for byte), a service the old
  version does not know is removed, a running update locks it out, local or compose edits and an unusable old compose file
  are refused.
- `backend/tests/test_update_auto.py` — the night decision (off by default, window incl. midnight, hold, search off, busy,
  young version, one try per version, cancel at the end of the window), settings endpoints (admin only, audit), hold
  refuses the install, rollback endpoint (flag, hold afterwards, busy, nothing to go back to, scheduled), plain no-updater
  answer, and "Set up the updater" (labels, install folder, network, build when the image is missing, stopped one started).
- `backend/tests/test_update_guard.py` — 409 while a run works, scheduled update holds new runs and starts once the
  runs are done, cancel, hold during the install and its end, release notes in the check.
- `frontend/tests/releaseNotes.test.mjs` — notes become plain blocks.
- `scripts/update_rundgang.py` — walk-through of banner, dialog, busy answer, scheduled, running and rolled-back
  update (fixtures, phone and wide, light and dark) with the layout check.
