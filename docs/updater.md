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
| 5 | version problem (not newer, no valid tag, version inside differs from the label) |
| 6 | checksum file missing or wrong, archive unreadable or with paths outside its folder |
| 7 | another update is running |
| 8 | compose problem: the new file does not fit `.env` / `docker-compose.override.yml`, or `docker-compose.yml` was edited in place |
| 10 | rolled back to the previous version |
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

## Release notes

`GET /api/update` carries the body of the release (the CHANGELOG section of the tag, which `release.yml` uses as the
release text) as `notes`. The dialog shows it as plain text blocks; no HTML from the notes reaches the page.

## Switch

`AIWERKSTATT_UPDATE_CHECK=off` stops the automatic check; the "Check for updates" button still asks on an admin's
click. Without the `updater` service there is no one-click update; update by hand (README, "Update").

## Test bench

- `backend/tests/test_self_update_script.py` — the script against a throw-away git origin, a local releases folder
  (file:// URLs) and a fake `docker` that reads compose files (services, profiles, overrides, config hash, running
  containers). Starting point is the compose file of the last public release; for zip and git installs: a new
  service, variable and mount arrive, a failed build or silent health URL removes the new service again, an invalid
  new file or an override that no longer fits changes nothing, the override is kept, a dropped service is removed, a
  changed proxy is reported, an in-place edit is refused. Also: tag instead of branch head, not promoted = not taken, older or mislabelled
  release refused, archive with wrong or missing checksum / foreign paths / wrong version changes nothing, rollback
  on build failure and on a silent health URL (old tree restored byte for byte), data and `.env` kept.
- `backend/tests/test_update_guard.py` — 409 while a run works, scheduled update holds new runs and starts once the
  runs are done, cancel, hold during the install and its end, release notes in the check.
- `frontend/tests/releaseNotes.test.mjs` — notes become plain blocks.
- `scripts/update_rundgang.py` — walk-through of banner, dialog, busy answer, scheduled, running and rolled-back
  update (fixtures, phone and wide, light and dark) with the layout check.
