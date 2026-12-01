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

Then, for both: build `web` and `agent-runner`, recreate **only** `web`, and wait until `/api/health` answers with the
new version. If the build, the recreate or the health check fails, the old version comes back and is rebuilt.

**Never touched:** `.env`, `data/`, the named volumes (database, provider keys, workspaces, events, knowledge),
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
  (file:// URLs) and a fake `docker`: tag instead of branch head, not promoted = not taken, older or mislabelled
  release refused, archive with wrong or missing checksum / foreign paths / wrong version changes nothing, rollback
  on build failure and on a silent health URL (old tree restored byte for byte), data and `.env` kept.
- `backend/tests/test_update_guard.py` — 409 while a run works, scheduled update holds new runs and starts once the
  runs are done, cancel, hold during the install and its end, release notes in the check.
- `frontend/tests/releaseNotes.test.mjs` — notes become plain blocks.
- `scripts/update_rundgang.py` — walk-through of banner, dialog, busy answer, scheduled, running and rolled-back
  update (fixtures, phone and wide, light and dark) with the layout check.
