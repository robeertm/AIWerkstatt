# Full acceptance of the company features (plan entry A4)

The last check before the company part becomes the default. It repeats the interim acceptance of milestone 1
([acceptance-m1.md](acceptance-m1.md)) on everything that was built since, adds the two probes that were still missing
(a role matrix over every route and the existing-user upgrade probe) and runs every test series once on the candidate.

## What was run

| Area | How | Result |
| --- | --- | --- |
| Backend series | `cd backend && python3 -m unittest discover -s tests` | 1663 tests green, plus the new role matrix |
| Chain, release check, branch check, test runner, security gate scripts | `python3 -m unittest discover -s scripts/chain` and the tests next to the other scripts | 131 + 125 + 18 tests green, release/branch check green |
| Frontend | `npm ci`, `npm run build`, `node --test tests/*.test.mjs` | build ok, 234 tests green |
| Security gate | `scripts/security-gate/security_gate.py check . --exceptions security-exceptions.json` | green (dependencies and 256 commits of history) |
| Leak scan | `python3 backend/scrub/scan.py .` | 0 blocking (7 review hints, all test constants and field names) |
| Click walk-through of every view | `scripts/acceptance_rundgang.py`, WebKit 390 and Chromium 1512, light and dark | all four rounds green, layout findings 0 |
| First start and demo | `scripts/setup_rundgang.py`, en and de, same widths and schemes | green, layout findings 0 |
| Role matrix | `tests/test_role_matrix_all_routes.py` | see below |
| Update from the previous releases | `scripts/upgrade_probe.py --from v0.54.1 --from v0.55.0 --from v0.72.0 --updater` | 103 checks green (three old releases), see below |
| Switch off = the old app | `scripts/acceptance_rundgang.py --teil off --basis-dist <build of v0.72.0>` | green, gallery 0.000 % and project at most 0.021 % pixels differ (animated dots) |

The walk-through of the company part ran on a machine that was heavily loaded at the time (load average 20 to 50 on four
cores). The two fragile spots in the scripts (finding 2 below) were repaired first; one round (WebKit 390, dark) then
still timed out twice on a slow confirmation sheet and was green on the next run, with no change to the product in
between.

## Role matrix over every route

`tests/test_role_matrix_all_routes.py` walks the whole URL map (241 method/route pairs: company part, projects,
tasks, providers, users, setup, security, updater, static page) as a real browser session (sign-in, CSRF cookie, origin)
for **anonymous, guest, member and admin**, with the company part and the sign-in security on. The expected shape is the
documented one ([sign-in-security.md](sign-in-security.md)):

- anonymous gets 401 everywhere except health, who-am-I, the page and its assets, sign-in and sign-out;
- a guest reads only a short list of routes and writes only to their own account (second factor, confirmation) and the
  read marker; every other write is 403;
- a member's only 2xx writes are those same own-account and read-marker calls; everything admin-only is 403;
- no route answers with a server error for any role (the one 502 is the notifier test without a target);
- a role never gets more than the role above it;
- the knowledge base, chat, reports, issues, live feed and exports are closed to guests.

The emergency stop of the switch page is the one write that changes the world under the walk; the stored choice is
removed after every call so the later routes are walked with the company part on. The company routes were already
covered for members and tokens by `tests/test_access_matrix.py`; this adds guests and every non-company route.

## Existing-user upgrade probe

`scripts/upgrade_probe.py` answers one question: *a user of an older release updates; is anything lost?*

For each old release it unpacks that tag, starts **its own backend** on a fresh data folder and seeds what a real
folder holds (accounts with PINs, a provider key with a made-up value, projects, tasks; for releases with the company
part also a knowledge document, a chat message and a decision). It stops it, copies the folder (the backup a rollback
restores) and starts the **candidate** on the same folder:

1. defaults of a real install (company part off): every account signs in with the old PIN, projects and tasks are
   listed, the key reads back and is no longer plain text on disk, the page offers nothing new, every company route
   answers 404;
2. two more restarts keep the snapshot equal (the migrations are idempotent);
3. company part switched on, as the default will be: same data, the Chief a watcher (observer), knowledge, decision and
   chat still there, no second factor forced, the setup wizard offered to the admin once, skippable, never to a member;
4. rollback: the backup folder with the old release reads everything again.

With `--updater` the **real** `scripts/self-update.sh` of the old release updates a git install and a zip install (no
`.git`) to a candidate release (candidate commit with a bumped version, tag, archive, checksum, release info) against a
stand-in for `docker`: the target is the tag, data, `.env` and the override stay, the backup ref or `.update/previous`
exists, the backend of the updated tree reads the same data, a second run changes nothing.

Run: `python3 scripts/upgrade_probe.py --from v0.54.1 --from v0.55.0 --from v0.72.0 --updater` (system python with Flask and git,
about two minutes). v0.54.1 is the last release before the company part, v0.55.0 the first with the updater that takes the
released tag and can update a zip install, v0.72.0 the latest published one.

**Limits, stated plainly.** The probe starts backends from the unpacked trees; it does not build images or start the
containers, and the swap runs against a `docker` stand-in (the real compose file of the candidate was validated with
`docker compose config`). An install of a release **before** the updater fix (v0.54.1 and older)
still uses its own old updater for the very first update: a git install follows the branch head and works, a **zip install
cannot update in the app at all** and refuses cleanly ("no git checkout", nothing changed, data and `.env` untouched; the
probe asserts exactly that). Those installs need one manual reinstall of the release zip over the folder (data volume and
`.env` stay); from v0.55.0 on every update is one click. That cannot be repaired from here.

## Findings

| # | Finding | Where | Resolution |
| --- | --- | --- | --- |
| 1 | The per-account quota notice on the project gallery was a column flex box with a 16 rem basis: one line of text in a box 340 px tall (found by looking at the photos, the layout measurement does not call it empty) | `views/Gallery.tsx` | now a row, 75 px at 1512 and 149 px at 390; the walk-through measures it (`quota-moved` at most 220 px) |
| 2 | Walk-through fragile on a slow machine: the authenticator code was computed once before the page had drawn, so a slow page used a code of an earlier 30-second step; the emergency-stop check looked at the navigation in the same instant the notice was drawn | `scripts/acceptance_rundgang.py`, `scripts/setup_rundgang.py` | a fresh code per attempt; the check waits for the next `/api/me` |
| 3 | With the switch off, the phone header differs from v0.54.1 (compact header with the menu button) | phone layout work | intended; the switch-off baseline is the last published release, the pixel comparison against it is 0.000 % |

No open finding. Notes for the next steps: the setup wizard opens by itself once for an admin of an existing install
when the company part is switched on (skippable, nothing is forced); the default flip of entry A5 is the maintainer's
decision.
