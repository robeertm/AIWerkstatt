# Changelog

All notable changes to this project are documented here. The format is based on
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres
to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added
- **Take your data with you.** Settings → *Your data* saves projects, tasks with their history and app settings as one
  file (version and checksum inside) and restores it on a fresh installation after a preview that shows the counts.
  Keys, tokens, PINs and secret-looking project files are never in it; the page says what to enter again. Nothing is
  overwritten and no task starts by itself. See `docs/data-transfer.md`.

## 0.89.1 — 2026-12-30

### Fixed
- Tasks still waiting in the queue when the models were switched started with the old model they had been stored with. They now start with the newer model of the same family, and every later start of that thread (resumed session, re-queue after a hung run, automatic retry, follow-up) stays on it instead of falling back. An older model picked explicitly after the switch is respected.

## 0.89.0 — 2026-12-28

### Added
- Replace a provider key without risk: the new Claude key or sign-in code is tested with the smallest possible request first (`POST /api/providers/<id>/replace`), and only a working one is stored. A wrong key, an unreachable provider or a missing test setup leaves the old credential untouched, with a plain sentence saying why. The provider card shows "Last checked: <date>" for the last finished test. Keys are never shown and never logged.
- Claude Opus 5.6 and Sonnet 5.6. 🤖 Auto, new defaults and the example plans use them; Haiku stays at 5.5.

### Changed
- The default Claude model is Opus 5.6 (before: Opus 4.8). The 5.5 and earlier IDs stay valid and are marked "older"; chain tokens may still use the 5.5 ones.
- The agent-runner image pins the Claude CLI to 2.1.358; 2.1.332 does not recognise the 5.6 models.

### Fixed
- The test suite no longer fails when a fast host creates two test machines within one millisecond, and it runs under pytest inside a container as root: every worker gets its own data folder, the update tests no longer let git overwrite `/dev/null`, and a repeated class set-up no longer changes a project id.

## 0.88.1 — 2026-12-28

### Fixed
- README: the company section no longer says the features are upcoming or "stay off until the full acceptance" (they ship, off by default, switched on in the setup wizard); the **chief** service-token profile is listed next to the others; the broken quickstart badge link points at the quickstart again; every page under `docs/` is now reachable from the README (building-block table).

## 0.88.0 — 2026-12-26

### Added
- Updater failure cases are now tested for both install kinds (git checkout and release archive): no network, a release without archive or checksum, a half-loaded or cut-off archive, a file that is no archive, an unreadable checksum, an older or the same version offered. Each case leaves the running version, the data and the containers untouched and names the reason.

## 0.87.0 — 2026-12-26

### Added
- Access matrix pinned to a file: `backend/tests/test_zugriff_matrix.py` with `backend/tests/daten/zugriff.json` lists every endpoint with its kind and minimum role; the route count of the test must equal the app's, a new endpoint fails until it is listed on purpose, and every non-public route must answer 401 without a sign-in.

## 0.86.0 — 2026-12-26

### Added
- First-install smoke test `tests/smoke/install_smoke.sh`: follows the README quickstart in a fresh throw-away container (image build, health, first-run sign-in and PIN change, first demo project) and reports every difference between the instructions and reality as a finding. Manual workflow `install-smoke.yml` (path-filtered, `workflow_dispatch`).

## 0.85.2 — 2026-12-24

### Fixed
- Demo company: the decision book no longer shows the raw demo key or the author word "demo"; entries read "Demo company" (German: "Demo-Firma") and the technical key is hidden for demo entries. Empty lists already explain themselves (decisions, requests, plans, gallery).

## 0.85.1 — 2026-12-22

### Fixed
- Phone header: all chips in the header (guest chip included) are at least 44 px tall and wide up to the 720 px switch to the compact header, and share one height in the row; before, the guest chip stayed 26 px between 561 and 720 px.

## 0.85.0 — 2026-12-22

### Added
- README pictures now come in a light and a dark variant: `scripts/readme_images.py` renders every picture twice with the browser's colour scheme emulated (`NN-name.png` and `NN-name-dark.png`, option `--scheme light|dark|both`, `--check` also verifies the pairs), and the README shows both with `<picture>` and `prefers-color-scheme`, so the project page matches the reader's GitHub theme. A unit test guards the pairs.

## 0.84.2 — 2026-12-13

### Changed
- Parity check against the private side's wave 20 recorded in `docs/parity-inventory.md` (commit checker git time limit, train metrics writer, core hours per consumer, finding book IDs and phone version list have no counterpart).

## 0.84.1 — 2026-12-13

### Fixed
- Acceptance walk: the engine's "due to access control checks" and "Frame load interrupted" messages for requests that a page change cancelled count as tool noise when the page navigated within the last 5 seconds; the same text later is still an error.
- Flaky tests that depended on test order: the night report tasks test now uses a private database instead of the shared task table, the pool snapshot remaining-time test ignores finished tasks left by other tests, and the self-healing tests restore the retry settings after the class. Verified with 20 random-order runs.

### Changed
- Parity check against the private side's wave 19 recorded in `docs/parity-inventory.md` (walk noise mirrored; commit checker time budget, idle-time rule and archive size guard have no counterpart).

## 0.84.0 — 2026-12-12

### Added
- Layout check: new kind `siblings_unequal`. Like siblings (same tag and class set, same parent) standing in one row must have the same size within 1 px; chips and buttons that carry text may differ in width, only their height must match.

### Changed
- Parity check against the private side's wave 18 recorded in `docs/parity-inventory.md` (sibling rule mirrored; train liveness rule, merge union for doc appends and wait marks for UI runs have no counterpart).

## 0.83.0 — 2026-12-12

### Added
- Layout check: new kind `scroll_no_hint` (a sideways scrolling table with a column cut at the edge and no fade, shadow, arrow attribute or swipe word as a hint) and new kind `foreign_language` (a country name of the other language, or two function words of the other language, on a page whose `<html lang>` is `de` or `en`; quotes with their own `lang`, code and `data-layout-ok` elements are exempt).

### Changed
- Layout check: `half_row` also reports an incomplete last row in a grid of three or more columns when it stops short of the right edge; `clipped_ellipsis` is red when less than 60 % of a shortened text is visible, even without room beside it.
- Parity check against the private side's wave 17 recorded in `docs/parity-inventory.md` (calendar rot, version drift, review lead time, fewer questions, lane choice: all checked, none applicable to the public app).

## 0.82.0 — 2026-12-12

### Added
- Release check: signing-key hand-over rule. The newest release is red (`signature` gap `signing-key`) when it is signed with a minisign key that the previous final release does not know; a bridge version listing the new key (optional `json_path_list`) makes the hand-over green, an unreadable previous key file shows as a hint.

### Changed
- Parity check against the private side's wave 16 recorded in `docs/parity-inventory.md`.

## 0.81.0 — 2026-12-11

### Added
- Test choice by changed files: CSS, language and asset files now select the tests that read them (file name as a literal in the test, or the folder name together with a read call) instead of running everything; plain docs and pictures select none.

### Fixed
- The release train retries a failed forge read after a short pause (up to four attempts, only for network errors, server errors and rate limits, never for 401/403/404/422, never for writes) instead of failing on one hiccup.
- The remaining-time list shows a run once: a vanished progress file replaced by a newer run of the same kind and order is no longer listed as a second run.

### Changed
- Parity check against the private side's changes 0.383.0 up to wave 15 recorded in `docs/parity-inventory.md`.

## 0.80.1 — 2026-12-11

### Fixed
- The GitHub Copilot sign-in helper no longer leaves its throw-away home folder behind when the app stops it while the folder is being removed (the stop signal is ignored during the removal). This showed up as an occasional red test on a busy machine.

## 0.80.0 — 2026-12-10

### Added
- Layout check rule `select_clipped`: a drop-down whose chosen option is wider than its box is a finding (it has no overflow style, so the old checks never saw it).

### Changed
- Parity check against the private side's changes 0.371.1 to 0.382.1 recorded in `docs/parity-inventory.md` (one rule mirrored, the rest is covered already or has no public counterpart).

## 0.79.0 — 2026-12-10

### Changed
- Parity check against the private side's latest changes recorded in `docs/parity-inventory.md` (the release train already refuses idle releases; the rest has no public counterpart).

### Fixed
- **The Chief no longer hangs on a provider nobody connected.** On a fresh install with only the demo provider and no project yet, the Chief ran on `claude`, answered "Not logged in" to itself and the chat showed "Thinking…" for ever. The Chief now takes a connected provider (a connected real one, else the demo), moves from an unconnected one on its next wake, and waits instead of looping when none is connected. The chat then shows a clear notice with a **Connect a provider** button (admins) or a hint to ask an admin. `docs/chief-runtime.md` is updated.
- **A wrong PIN in "Confirm it's you" says so.** It used to report "You don't have permission for this"; it now says the PIN, password or code is not right, with the hint that before the first change the PIN you signed in with so far is still the one. An expired confirmation says that, too.
- **The confirmation dialog names the right reason.** Adding a machine and creating a new pairing link each ask with their own sentence (new purposes `machine.add` and `machine.pair`) instead of the one about the code hosting account; the generic sentence for stored credentials no longer names the code hosting account either.
- **Audit table on a phone** (Machines): the result tag keeps its normal size (it was stretched to a tall pill) and a label such as "Path or command" no longer breaks in the middle of a word.
- **Long task titles are cut at a word end with "…"**, never in the middle of a word (chat, side cards, company view, flow); the full title is the tooltip. The demo Chief cuts its own task titles the same way.
- **Importing a repository that is already a project** now says so and offers **Open it** with the project, instead of "Fix that first, then try again".
- **Run tokens end with the run, on the server.** The machine run token of a task is deleted when the run ends, also when the pool had already forgotten the run (the container exited before the monitor woke up), and a copy taken during the run then answers `401`. A run that started after the one that ended keeps its own token; a Chief run's token is deleted with the run as well.
- The app now starts without a Docker socket: the orchestrator creates its Docker client lazily (on first use, retried every
  30 seconds) instead of failing at start-up. Docker features stay off and `/api/health` reports `docker.available: false`
  with a short reason. This also lets the app-level tests run in containers without a socket.
- The new update routes (`/api/update/settings`, `/api/update/rollback`, `/api/update/setup-updater`) now have a line in the access table: admins only, settings and the way back ask for a fresh confirmation like an update does.
- A follow-up that reaches a run which is just closing is no longer lost: it is queued again when the run has ended and starts a resumed run (before, it stayed unread in the inbox).
- The lazy Docker client also works for objects that skip the constructor and can be reset (`del`), which fixes the app-level tests that swap the client.
- The Chief chain probe no longer depends on the time of day (the daily handover wake, due after 22:30, started the Chief before the other work held the slot).
- The demo world finds the repository root instead of assuming one folder above the script, so the walk-throughs also run from a flat supplement on the review runner (`AIW_REPO_ROOT` or `pyproject.toml` next to the script).

### Added
- The Windows gate (`gate.ps1`) is now tested for real: the git-checking part runs in a throwaway PowerShell container (no network, no PowerShell on the host) against the same attack cases as the shell gate (abbreviated long options, hidden aliases and unknown subcommands, words that leave the folder, quoting tricks). The tests skip with a stated reason when neither `pwsh` nor a suitable container image is available.

## 0.78.0 — 2026-12-09

### Added
- **One-click container update, complete.** On the Updates page admins can switch on **Update automatically at night** (off by default): the stable version installs by itself between 02:00 and 05:00 with exactly the checked run of a click (backup, health check, automatic way back), only when it has been out for a day, nothing is held, no task runs and the update search is on; a version that failed is not retried by itself.
- **Hold this version** (no update notices, no update starts until released) and **Back to the previous version** (asks first, same checks, data kept, that version is held afterwards). `scripts/self-update.sh` gets `--previous` and `--rollback` for git and zip installs.
- **Set up the updater**: an install that runs without its update container gets it with one click (the app builds the recipe shipped in its image and creates the container through the Docker proxy, with the compose labels), instead of a command to copy.

### Changed
- The update texts no longer tell people to run commands: a missing updater offers the set-up click, a failed rollback points to the launcher in the install folder. The manual commands stay in the README as the fallback.

## 0.77.0 — 2026-12-09

### Added
- **Import existing projects** (`docs/project-import.md`). *New project → Import project* brings in a project that was made outside the workshop: a Git repository by address (https only; a private one with a token that goes to git through the environment of that one process and is kept encrypted), a project found in a folder mounted read-only at `/import` (admins), or the folders of editor workspaces and recently opened editor folders that exist below it (admins). The import recognises the stack, README and tests (with a hint how to run them), builds the project card with a short description, and copies the project: dependency folders, symlinks, hooks and secrets files stay out and are counted, a Git working tree gets its own branch `aiwerkstatt`, the original is never changed. The same folder or repository cannot be imported twice ("already imported as …"). Imported projects get an "existing project" first message instead of "build a small web app". New settings: `AIWERKSTATT_IMPORT_FOLDER`, `AIWERKSTATT_EDITOR_FOLDER`, `AIWERKSTATT_IMPORT_MAX_MB`, `AIWERKSTATT_IMPORT_MAX_FILES`, `AIWERKSTATT_IMPORT_ALLOW_PRIVATE`. Walk-through: `scripts/import_rundgang.py`.

## 0.76.0 — 2026-12-09

### Added
- **The Chief steers the slots end to end.** A slot can ask the Chief: every task the Chief files tells the slot to end its reply with a line `QUESTION TO THE CHIEF:` instead of guessing; that reply is reported as `task.question`, wakes the Chief at once, shows as *Asks the Chief* under the message, and the Chief answers with a follow-up in the same task (accepting waits until then).
- **End-to-end probe of the Chief chain** (`scripts/chief_chain_probe.py`, `tests/test_chief_chain.py`): a fresh instance without a key or a Docker daemon, the real web app, queue, orchestrator and session driver with the demo provider as the stand-in model; it checks wake, own seat, one task per request with a tier, replies, the slot's question and the answer, results back, acceptance and the chat view, and writes a protocol.
- The native tool loop of the Chief can answer in the chat (`reply_message`, `chat_note`); before, a Chief on the loop had no way to reply to a person.
- **Your own machines (desktop, laptop, server, NAS).** A new admin page "Machines" adds a computer in a few clicks: pick name, kind, system, rights and folders, download the setup file for that system (Linux, macOS, Windows) or copy one line, run it once on the machine, done. The setup installs the SSH server if needed, a small gate script and one restricted key; the machine reports back with a single-use pairing code (30 minutes, stored only as a hash) and its host key, which is pinned from then on. Without a direct way back, the setup prints one reply line to paste. See `docs/remote-machines.md`.
- **Rights per machine and per project.** Three levels: `read` (list, read, read-only git), `folders` (also write, create, move and delete inside the shared folders, git with local writes, no commands) and `full` (also commands). The machine itself holds the ceiling (level and folders in its gate config); the app grants each project (or all projects) a level and folders at most up to that ceiling. Home itself, its parents, hidden and system folders and anything named `.git` are never shared or written.
- **Agents work on a machine.** A new task can name a machine and a folder. The run gets a short-lived run token as a file inside its container (never in its environment) and the `aiw-machine` command (`ls`, `cat`, `get`, `put`, `write`, `mkdir`, `rm`, `mv`, `git`, `run`); the first task text describes the machine, folder and level. An unreachable machine answers within seconds with a clear error and exit code 4, never a hang.
- **Audit and one-click revoke.** Every access (allowed, refused, unreachable) is written to a hash-chained audit table that refuses updates and deletes, with the chain check in the page. Revoke deletes the key, grants and run tokens at once and then removes the key line on the machine when it is reachable; otherwise the page offers a removal script.

### Fixed
- **The Chief no longer waits for a build slot.** Its run had been an ordinary build order: with every slot busy (or switched down) a person's message stayed unanswered and no work was distributed until a build finished. The Chief now has its own seat outside the pool, starts first and is not counted as a busy slot.
- **The demo Chief really distributes work.** It used to answer "I do not act on it"; it now files one task per message, answers questions of a slot and accepts finished tasks, so a fresh install without a key shows the whole chain.
- A Chief run on an agent CLI got the builder rules and the Agent tool ("fan out to subagents, finish everything in this run"); it now gets coordinator rules and exactly its own tool list.
- A follow-up, priority change or stop on a task is shown under the message that task was made for; an action out of a wake without a person's message is no longer pinned on an older message.
- The worker pool test no longer depends on a queue priority left behind by another test module.

### Security
- Private machine keys are generated in the app, stored only encrypted in the secret store and handed to `ssh` as a temporary file in memory (`/dev/shm`, mode 0600, deleted after the call). `ssh` runs with batch mode, strict host key checking against the pinned key and a connect timeout.
- The gate on the machine is a forced command: no port, agent or X11 forwarding, no terminal, no user rc. It checks every path after resolving symlinks and allows on `read` and `folders` only git options from an allow list per subcommand, spelled out in full (git accepts unique abbreviations such as `--upl=` for `--upload-pack=` and hidden aliases such as `--recv-pack`, so a deny list is not enough). Plain git words must stay relative and inside, a repository must lie wholly inside the shared folder of the task, and git runs without hooks, fsmonitor or pager, never opens an implicit bare repository and only speaks https, http, ssh and git. The app checks the same list before it calls the machine and can never raise the level the machine allows.
- Pairing reports and run calls refuse browser sessions; the run token is bound to one task run, expires after 24 hours and is dropped when the run ends. Failed pairing attempts are rate limited.

## 0.75.0 — 2026-12-09

### Added
- **A follow-up inherits the priority of its order.** The queue priority file now also remembers urgent and manual rank per thread (newest 200). A task that follows an order (return from review, added note, restart) has a new task id and takes over the predecessor's priority until the order is set to normal; a task's own entry still wins.
- **Switching the quota controller to "off" releases the slots.** The pool is set back to its maximum (unless the call names `active`); "observe" and "on" leave the slots and say so. `POST /api/quota` answers `slots_after` with the effective count and a sentence.
- **Check commands are self-tested at hand-off.** The review runner parses every check command with the shell it will run in (parse only, nothing executes). A command with prose in brackets, an open quote or a stray bracket is refused at once, and all faults of the list come back in one error that names the hint field for explanations, instead of failing later inside the runner after the builder was freed.
- **Merge without a network remote.** The reviewer brief detects a workspace without a remote: the fast-forward stays local, nothing is pushed, and the proof is a local ancestor check on the main branch. A missing remote is no longer read as a failed delivery.

### Fixed
- **Hand-off time follows the flow clock.** The review flow now stamps the hand-over with its own clock like every other step, so the review lead time stays computable when the clock is injected or shifted (the DST clock check failed with an empty median).

## 0.74.0 — 2026-12-09

### Added
- **Company release note (entry A5).** The company features ship in this version and stay off by default: set `AIWERKSTATT_FIRM=on` or open the setup assistant (`docs/firm-setup.md`) as an admin to switch them on; nothing is mandatory and an existing installation behaves exactly as before until then. Updating from an earlier release keeps all data; zip installations older than v0.55.0 need one manual reinstall (`docs/acceptance-a4.md`).
- **Full acceptance of the company features (entry A4, `docs/acceptance-a4.md`).** Role matrix over every route for anonymous, guest, member and admin (`tests/test_role_matrix_all_routes.py`) and the existing-user upgrade probe (`scripts/upgrade_probe.py`): an older release is installed with data, updated to the candidate (data, rollback, the real updater script for git and zip installs) and nothing may be lost. All test series, the click walk-throughs (WebKit 390, Chromium 1512, light and dark, en and de), the first-start walk-through and the switch-off comparison were run on the candidate.

### Fixed
- The role matrix test no longer depends on test order or machine: the guest read list now names every read the access policy allows guests (a task read answered 200 once an earlier test had created task 1), the module imports under pytest, and the test setup tolerates a machine that has the container SDK but no daemon. The README picture script no longer carries a fixed interpreter path (set `AIW_PLAYWRIGHT_PYTHON` when playwright lives elsewhere).
- The role matrix test also accepts the 2xx a member write ends in when the access table opens that route to members (a stop of task 1 answers 202 once an earlier test has created the task); such a write is still never open to guests, and every other write stays on the own-account list.
- The tier policy tests no longer depend on the order of the test files: a test class that cleared the auto mode hook left the next test without the app's hook, so the first API test saw the built-in ladder. The hook is saved and restored. Parity inventory: three rows for the merge helper's migration renumbering, red-on-main fix tasks and NAS test stages (no public counterpart, with reasons).
- The per-account quota notice on the project gallery no longer grows into a box several hundred pixels tall (a column flex layout gave its text a 16 rem height); it is one row again.
- The walk-through scripts take a fresh authenticator code per attempt and wait for the navigation to follow the emergency stop, so they no longer fail on a slow machine.

## 0.73.0 — 2026-12-09

### Added
- **All README pictures come from one script.** `scripts/readme_scenes.py` holds the scenes of the classic app (pictures 01 to 17: login, gallery, project, thread, providers, live app, onboarding, usage, users, publish, account, new task, live feed, queue, review flow, quota) in the same demo world as the company pictures; `scripts/readme_images.py` now renders the whole set (01 to 25, phone variants included) and stamps every PNG with the version of `pyproject.toml`. `readme_images.py --check` fails while a picture shows another version.
- A unit test (`backend/tests/test_readme_images.py`) keeps the set in one render pass and keeps the scene scripts free of typed-in release versions.

### Fixed
- **Every README picture shows the current version.** Pictures 01 to 17 and 20 to 25 still showed an older version chip because no script in the repository could render them; the updates walk-through also carried a typed-in version.
- **The "check for updates" row on a phone now lines up with the page content.** From 720 px down the page content uses a narrower side margin; the update row kept the wide one, so its left edge sat 2 px to the right of the page title (found by the company walk-through).
- The Chief home walk-through takes its slots, running tasks and open questions from the demo world, and no longer reports the hidden idle update row as visible.

## 0.72.1 — 2026-12-08

### Fixed
- **README pictures of the company view and the Chief chat show one consistent demo company.** The version chip and the update line now carry the version from `pyproject.toml` (read when the picture is rendered, not typed in), and every picture shows the same five slots, the same three running tasks, no waiting task and the same two open questions. The demo numbers live in one place (`scripts/demo_world.py`); `scripts/readme_images.py` re-renders the four pictures from it.

## 0.72.0 — 2026-12-08

### Added
- **README pictures for the company features (entry A3).** Eight new images (company view, Chief chat, knowledge, plans, issues, releases, updates, night report) and two phone images (company, chat) in a new README subsection "The company at a glance". All pictures were rendered again for the current version from neutral demo data; each was checked by OCR for private terms, addresses and hosts, and for overflow.
- **Company documentation (entry A2).** README section "Your AI company" with the function list, setup and honest limits, and the overview pages `docs/company.md`, `docs/chief.md` (modes, never list, events, token profile), `docs/knowledge.md` and `docs/night-report.md`; they link to the detailed pages. A row in `docs/parity-inventory.md`.

### Fixed
- The test browser helper now looks up the CSRF cookie for the host the page was loaded from. With Werkzeug 3 (as in CI) it
  only searched `localhost`, so the passkey secure-context test, which loads the page from a LAN address, failed there.

## 0.71.1 — 2026-12-08

### Security
- **Security review of the company features** (entry A1, `docs/security.md`, section "Company features"): a threat model
  for the Chief token, the never list, issue text, forge tokens, the update watch, the Docker proxy, the second factor,
  washing, CSRF and rate limits, knowledge paths and dependencies, checked against the code, with a findings table.
  Fixed in this release:
  - the emergency stop (and the master switch turned off in the app) no longer switches off sign-in security: CSRF checks,
    fresh confirmations, sign-in limits and the second factor stay on;
  - a browser write from another origin is refused in every mode, also with the company part off; this covers forms on
    apps the agents serve on other ports of the same host (`AIWERKSTATT_PUBLIC_ORIGIN` and `X-Forwarded-Host` from a
    reverse proxy are accepted);
  - publishing reuses an existing repository only when this project published to it before (an admin can ask to replace
    on purpose), and repository names are checked: a project owner can no longer force-push over another repository of
    the connected account;
  - changing the PIN, adding a further second factor and approving a waiting release train need a fresh confirmation;
  - the old sign-in (company part off) has the same sign-in limits as the new one;
  - the Chief cannot file, continue, stop or reorder work in projects on the blocklist or the chain exclusion list, stays
    silent while it is off, and a proposal approved twice at once runs once;
  - issue fields reach the Chief marked as outside text (command line and default rules), automatic tasks get the fixed
    title, the injection guard reads normalised text (hidden, direction and styled characters, white space, more
    languages), and a comment by anyone but the reporter or other trusted reporters ends "acting alone";
  - forge API calls drop the token when a redirect leaves the host and refuse https to http;
  - the audit chain washes target and detail before chaining them.
  `backend/tests/test_security_review.py` holds one test per finding, including a canary credential sent through chat,
  live feed, knowledge, notifier, night report, event bus and audit chain.

## 0.71.0 — 2026-12-07

### Added
- **Setup wizard, switch page, safe defaults and demo company** (`docs/firm-setup.md`): an assistant that opens once for an
  admin while the company is on and can be skipped at every step or run again (second factor, providers, mode off / simple /
  full, budgets per API-key account, optional repository and webhook with write-only credentials, summary). A **switch page**
  at `#/settings` lists every function with plain words and the source of its value, with an **emergency stop** that switches
  the company off at once and deletes nothing. The choice made in the app is stored beside the database (the `firm` worker reads
  the same file) and wins over the environment; protections (events, register, audit, secrets, sign-in security) cannot be
  switched off from the app. **Safe defaults** (Chief observer, issue drafts only, update watch and regulator observe, no
  notifier) are read from the code that decides them and checked by a test. A **demo company** fills the app with example
  decisions, requests, notes and one conversation without any key and removes exactly what it added. The welcome tour follows the
  navigation while the company is on. Instances that never use it behave as before. English and German.
- **Interim acceptance of milestone 1** (`scripts/acceptance_rundgang.py`, `docs/acceptance-m1.md`): one walk-through on
  fresh real instances (demo provider, company part on, sign-in security on) that clicks through sign-in with a second
  factor, every tab and the links of the company page, the chat (question by button, proposal with the confirmation,
  message), knowledge (new, search, edit, history, restore), capacity and quota, both languages and the role matrix
  admin/member/guest; with the switch off it checks that nothing of the company part is drawn or asked for and compares the
  gallery and project page pixel by pixel with the old UI. `backend/tests/test_acceptance_rundgang.py` pins the role table
  against the routes and the router's navigation list.

### Fixed
- Night report test no longer depends on the shared task table being free of queued or running rows left by other tests or
  worker threads (it failed intermittently with `open: 1` in CI and in the release gate).
- Two more clock-dependent tests no longer fail when a wall-clock second or a 30-second code step ends in the middle of
  the test: the second-factor tests freeze their security clock, and the self-healing retry test reads its timestamp once
  (both failed intermittently in the release gate).

## 0.70.1 — 2026-12-06

### Fixed
- A wrong PIN or a wrong second-factor code no longer says "You are signed out": the sign-in answers carry their own
  reason, so the message now says the name, PIN or code is not right (English and German). "Signed out" stays for a
  really lapsed session (the server's sign-in-needed flag).
- Closed pages share one shape: a guest on the chat page now sees the title, a card and a way back (instead of a bare red
  sentence), and the knowledge, issues, releases and company pages use the same card with a back link.
- The side navigation now starts at the same height on every page (the idle "check for updates" line keeps its space,
  hidden, on the Chief's page instead of moving the bar up by one line).
- Knowledge history on a phone: the frame of the chosen revision no longer sticks out past the card padding.

## 0.70.0 — 2026-12-05

### Added
- **Smooth on small phones (375 and 320 px wide)**: every dialog, sheet and menu now goes through one overlay stack. While
  one is open the page behind no longer scrolls (also on iOS), is inert (no taps, no focus), focus moves into the overlay
  and back to the button that opened it, Tab stays inside, Escape closes the top one, and closing gives the exact scroll
  position back. On a phone overlays are bottom sheets that fill the visible part above the on-screen keyboard, with their
  own scroll area, a head that stays at the top, an action row that stays at the bottom and a short drag down to close.
  The full-screen live log no longer opens above the screen. Text fields never make the browser zoom in, the notch and the
  home indicator are kept clear, the header is one compact line, the update banner is one row, the sign-in card and the
  user list fit 320 px, the smallest text is larger. Details: [docs/phone-layout.md](docs/phone-layout.md).
- **Phone walk-through** `scripts/phone_rundgang.py`: photographs and measures every view and every overlay at 375 x 812
  and 320 x 568 and probes for every overlay that the background does not scroll while it is open (plus inert background,
  focus, Escape, restored scroll position). The layout check measures 375 by default and knows the real phone heights.

## 0.69.1 — 2026-12-05

### Fixed
- Release gate went red on 0.69.0 (and the backend CI job with it): the combined backend test run ran out of host ports
  (range 8100-8199) because several test setups created a project per test and never deleted it, so the first project
  created late in the run failed with "No free ports left". Those tests now delete their projects again; the full suite
  keeps about ten ports in use instead of a hundred.
- The second red of that gate run (`test_chief_central`: `KeyError: 'thread'` in the real-executor test): test setups that
  swap in a stand-in Chief executor restored it with `addCleanup(set_executor, chief._executor)` *after* the swap, so they
  gave the stand-in back to itself instead of the web app's executor. Whichever module ran next (`test_chat` before
  `test_chief_central`) then filed a task into the stand-in. The previous executor is now remembered before the swap, in the
  shared base class and in the two other places that swap it.

## 0.69.0 — 2026-12-04

### Added
- **The Chief as the one entry point** (behind `AIWERKSTATT_FIRM` and `AIWERKSTATT_FIRM_CHIEF`, docs/chief-central.md).
  The empty address opens the Chief: the chat, a panel *At work now* with the busy slots, waiting orders, lately
  distributed tasks and what waits for a person, and for admins a setup card that proposes leading mode with a daily
  budget (one confirmed request). Every message of a person shows the tasks the Chief made of it with number, project,
  slot, tier, model, effort, live state and the acceptance. The Chief is the first navigation entry. The Chief gains
  `aiw stop`, `aiw show`, `aiw accept` and `aiw tiers`, a tier class instead of a model (`--class hard`), `--for` to
  name the message, and the API loop gets the same tools. While the quota controller brakes an account, leading mode
  files work on it as a proposal. On a phone the first screen is head, chat and composer: a one-line head (title,
  state, a mode button that opens the settings sheet), a compact setup card with *Later*, the view opens at the newest
  message, a task's state sits below its title, pictures show as previews; the Chief's page draws no idle update line
  and an opaque top bar. Without the company switch, with the Chief area off or for guests nothing changes.

### Fixed
- Release gate went red on 0.68.0: the Copilot settings route (`PUT /api/providers/copilot/settings`) had no access line,
  so it would have been refused for everyone. It now needs an admin with a fresh "settings" confirmation like the other
  provider settings. The Copilot CLI is listed in the third-party notices, and the credential-in-argv guard knows the
  `--secret-env-vars=NAMES` option (variable names only, never values) while still catching every other secret-looking
  argument.

## 0.68.0 — 2026-12-04

### Added
- **GitHub Copilot as a provider** (for Copilot Business, Enterprise or a personal plan, also company accounts with single
  sign-on). Runs drive the official Copilot CLI (pinned in the agent-runner image) in its documented programmatic mode:
  one prompt per message with a stable session id, the token only in the CLI's documented variable (never in argv or a
  log, hidden from the agent's shell commands), the CLI's built-in GitHub MCP server off unless
  `AIWERKSTATT_COPILOT_GITHUB_MCP=1`. **Sign in with GitHub** in ⚙️ Providers runs the unmodified CLI's device-code sign-in
  in a helper container: the one-time code appears large with *Copy* and *Open GitHub*, the company's single sign-on runs
  on GitHub's own page, success is noticed by itself and a short check then tells apart works, single sign-on not
  authorized, organization policy, no seat, allowance used up and network or certificate problems in plain words. A
  fine-grained token with *Copilot Requests* is the alternative; classic tokens are refused with that reason. Models:
  *Copilot Auto* plus the ids the organization allows (admin setting) and the models runs really used. **Monthly
  allowance:** *left this month* only from the numbers the CLI reports (GitHub's budget for the person, or an own monthly
  budget `budget_credits` per account against the person's consumption); in company mode the account's controller runs
  its curve over the calendar month, stops new runs at 100 % unless paid additional usage is allowed, and every run gets
  an AI-credit cap of what is left (`AIWERKSTATT_COPILOT_MAX_CREDITS_PER_RUN` optional). GitHub Enterprise Cloud with
  data residency (`https://<name>.ghe.com`) is supported. New route `PUT /api/providers/copilot/settings`. See
  `docs/providers-copilot.md`. Tests: `backend/tests/test_copilot_provider.py` (stand-in CLI, no network),
  `frontend/tests/copilot.test.mjs`.
- **Company proxy and root certificate for every agent run.** `HTTPS_PROXY`, `HTTP_PROXY`, `NO_PROXY` and
  `AIWERKSTATT_EXTRA_CA_FILE` (a PEM file mounted into the web container) are handed to every runner and sign-in helper;
  the certificate is added to the provider CLIs' system roots (`NODE_EXTRA_CA_CERTS`). `docker-compose.yml` keeps the
  Docker proxy direct. See `docs/providers-copilot.md#behind-a-company-proxy`.

## 0.67.0 — 2026-12-04

### Added
- **Issue watch flow: sandboxed analysis, urgent task, proven final reply, close last** (company entry I2, behind
  `AIWERKSTATT_FIRM` and `AIWERKSTATT_FIRM_ISSUES`). The analysis runs as its own runner in the hidden system project
  `_issues`: a read-only snapshot of the repo made outside the sandbox (root-owned files, no links, no history), the issue
  text as fenced data, no volumes, no forge or app token, all capabilities dropped, network only towards the provider
  (`AIWERKSTATT_ISSUE_ANALYSIS_NETWORK`) and read-only tools; adapters that cannot enforce read-only are refused. Its
  result (classification, summary, task and reply proposal, open question, fix file and text) is only a proposal. New
  cases of trusted reporters are analysed by themselves (`AIWERKSTATT_ISSUE_ANALYSIS=trusted|all|manual`). The task is
  filed urgent in the repo's project (duplicate guard of I1), alone only with the reporter's switch and the stage policy.
  The final reply is refused until a proof exists: a published release whose archive contains the fix text in the fix
  file (checked by itself for new tags, or at once for a version), or a person's "no released change needed" with a
  reason. Every post carries exactly one AI footer whose wording says whether a person approved it or the watch posted
  alone; footers already in a text are removed first. The issue is closed only after the final reply (one close draft per
  case). The Chief reads cases, is woken by `issue.*` events and drafts with `aiw issue draft` through its own route; its
  drafts always wait for a click. The case page shows the analysis with **Analyse now** and **File as urgent task**, a
  **Proof of the fix** card (fix file and text, check a release, failed steps in plain words, no change needed) and the
  kind of every reply. New routes `POST /api/firm/issues/cases/<id>/analyse`, `PUT …/fix`, `POST …/proof`,
  `POST /api/firm/chief/issues/<id>/draft`. See `docs/issue-watch.md`. Tests: `backend/tests/test_issue_watch_flow.py`.
- **Chat with the Chief (`#/chat`, plan entry C3).** Every message a person writes has a state: sent, seen (the wake
  batch that carried it was filed) and answered. Every message needs its own reply (`aiw reply <number>`; a reply
  names one message), and a message without one is marked "Waiting for a reply" and counted, so none is left over. The
  Chief's questions are cards with one button per option, its proposals are cards with Approve and Reject (a proposal
  that starts agent work asks the admin for a fresh confirmation; the older decide route no longer approves those while
  sign-in security is on). Chips show the state (thinking, quiet, asleep, off), the mode and the model with its effort
  (admins change them, others read them), and an admin setting decides whether members may write (guests have no chat).
  Text that looks like a key is held back ("Use the credential mask?" / "Send anyway", the washed text is what goes out).
  Small attachments (up to 3 per message, 2 MB each; png, jpeg, gif, webp, txt, md, csv, json) are checked against their
  type, text is washed. Unread count as a badge in the navigation, composer above the keyboard on the phone, English and
  German. The company view's Chief card links to the chat. Part of the Chief area (`AIWERKSTATT_FIRM_CHIEF`), no new
  switch; with the company part off nothing changes. See `docs/chief-chat.md`. Tests: `backend/tests/test_chat.py`,
  `frontend/tests/chat.test.mjs`, walk-through `scripts/chat_rundgang.py`.

### Changed
- The Chief's rules and wake text now ask for one `aiw reply <number>` per human message (new commands `aiw reply` and
  `aiw say`); the demo Chief answers each message that way.

## 0.66.0 — 2026-12-04

### Added
- **Context pack 2.0 and a per-project reading proof** (company entry M3, knowledge area on). The context pack of a new
  run reads from the knowledge store: an excerpt of the index, the project document (head, newest dated sections,
  pitfalls) and the memory and lesson documents that match key words of the order (at most 3 each), same 12 KB cap,
  paths and lines cited, secret-like documents and sections left out. The reading proof (`READ:` line) is now a project
  setting (default, on, off) that wins over `AIW_READING_PROOF`; its result (ok, or missing after the follow-ups) shows
  in the task's live feed. With the area off nothing changes. Docs: `docs/knowledge-store.md`.
- **Events to the Chief, a daily handover and lesson proposals** (company entry C4, behind `AIWERKSTATT_FIRM` and
  `AIWERKSTATT_FIRM_CHIEF`; with the switch off nothing is reported, written or woken). One function,
  `chief_events.report(kind, payload)`, is how a source tells the Chief something: the same key inside 30 minutes
  (`AIWERKSTATT_CHIEF_DEDUP_S`) is one event, repeats are only counted, and a source is never stopped by it.
  Wired sources: task done, failed, given up by the self-healing, sent back for rework and escalated; the review result
  of every round; a hang found by the stall guard; a state change of the quota regulator or of a provider account; the
  finished night report; plus the plan runway, release train, issue watch and update watch events that were already on
  the bus. The Chief's own project never reports about itself. A daily wake at `AIWERKSTATT_CHIEF_HANDOVER_TIME`
  (default 22:30, local time) asks the Chief to write the handover: exactly one wake per day, only while the Chief is
  idle and not braked, waiting events ride along; the Chief answers with the new `aiw handover --state --open --next`,
  stored as `handover/<day>.md` (the file name comes from the server) and used to seed the next fresh session. After an
  escalation or the third repeat of an event on one day the Chief gets a `lesson.candidate` hint and may propose a
  lesson with `aiw lesson`: it is only ever a proposal (every mode, no direct action), nothing is written to `lessons/`
  until an admin approves, credentials are refused. New route `POST /api/firm/chief/handover` for the Chief token only
  (the positive list grows by exactly this one write). The demo provider writes a plain handover so a fresh install can
  watch the whole day. See `docs/chief-events.md`. Tests: `backend/tests/test_chief_events.py`.
- **Chief without an agent CLI (company, behind `AIWERKSTATT_FIRM`).** A Chief account can switch to `runtime: "api"`: the
  Chief then runs on a native tool loop in the runner (`agent-runner/providers/api_tools.py`) that talks to the provider's
  HTTP API directly - the messages API, OpenAI-compatible chat completions or responses (also local model servers on your
  own endpoint) or Gemini. Its only tools are the Chief API with the chief token (no shell, no file access; an unknown tool
  runs nothing). Answers stream into the live view in the same shapes as a CLI run, every turn reports tokens to the
  account, transient errors (broken stream, 5xx, overload, short 429) are retried in the run and then handed to the
  existing API-error rule, a real usage limit pauses like before, the conversation is compacted on demand and resumed
  from a stored transcript on the next wake. New account fields `runtime`, `api_form`, `endpoint` (existing accounts stay
  on the agent CLI); builders keep their agent CLIs. Docs: `docs/chief-runtime.md` ("Without an agent CLI"),
  `docs/providers.md` ("Own endpoint"), `docs/provider-accounts.md`. Tests: `backend/tests/test_api_tools_adapter.py`.

## 0.65.0 — 2026-12-04

### Security
- **Sign-in session key and authenticator-app secrets are encrypted at rest too.** The key that signs the sign-in
  cookies (formerly plaintext `meta.secret_key`) and the TOTP secret of every user (`user_auth.totp_secret`, plus the
  secret of a setup that is still open) now use the same AES-256-GCM box and key as the provider credentials. Existing
  values are encrypted once at start, in the same transaction as the secrets table and each checked before it replaces
  the old one; the session key keeps its value, so nobody is signed out by the upgrade; the file is vacuumed afterwards.
  Missing or different secret key: people sign in again after a restart, an authenticator secret never turns its factor
  off (the code check says the server key is missing; passkeys and recovery codes still work), nothing is deleted. `rotate`,
  `status` (`two_factor` counts) and `forget-undecryptable` cover them; new `python3 -m secret_box probe` names any
  credential still in the clear in the database or the data folder (place and rule, never a value). The remaining
  clear-text items and why are listed in `docs/security.md`. A version before this one cannot read them (sign in and set
  up the authenticator app again after a downgrade). Tests: `backend/tests/test_session_and_factor_encryption.py`.

### Fixed
- **Database start-up could fail with `duplicate column name` when two threads asked for the connection at the same
  moment** (a background worker and a request, or a test's set-up). The shared connection is now opened and migrated
  under the lock and published only when it is ready, and a column another connection added between the check and the
  `ALTER` is accepted instead of raising.
- **Flaky backend test run.** One test module imported the app while the tests were collected, which started the live
  ingest and orchestrator loops for the whole run; they raced with tests that point the event and queue folders at a
  temporary directory (stall guard tests failed now and then). That import keeps the background threads off.

### Added
- **Chief runtime (company, behind `AIWERKSTATT_FIRM`).** The Chief is a hidden system project with one thread and no
  permanent process: the company worker collects events with its own cursor, bundles them (2 minutes quiet, at most
  10 minutes, at once for a person; a busy thread or a braked account holds the batch) and files ONE follow-up per
  batch, exactly once, into the Chief's resumed session. Each night the session is replaced by a fresh one seeded with
  the rules, mode and limits, the newest handover, the index and what is open. Modes `off`, `observer` (default, every
  write is a proposal) and `leading` (direct within a daily budget, `AIWERKSTATT_CHIEF_DAILY_ACTIONS`, then proposals);
  only an admin switches, with a fresh confirmation. Release, publish, plan approval, settings, users, providers,
  secrets and updates are never possible. Proposals, questions and messages, a rules document `notes/chief-rules.md`
  (safe defaults, never overwritten), and the kill switch `OFF-chief`. A run gets a fresh `chief` token as a 0600 file
  (never argv, environment or a shared volume) and a network that reaches the app but not the Docker proxy; the new
  `aiw` command is its only way to act. New area switch `AIWERKSTATT_FIRM_CHIEF`, routes `/api/firm/chief…`, the
  company-view card shows mode, model, last wake and open items. See `docs/chief-runtime.md`.

## 0.64.0 — 2026-12-03

### Added
- **Connect a Claude subscription in one click, no terminal.** ⚙️ Providers → *Connect my Claude subscription* opens three
  illustrated steps: open Claude's own sign-in page, paste the code it shows, done. AIWerkstatt starts the unmodified CLI
  (`claude setup-token`) in a short-lived, unprivileged agent-runner container, shows the link the CLI prints and types the
  pasted code into it; it never builds a sign-in link and never sees a password. The token comes back one-time-pad
  encrypted, is stored like every other provider credential and never reaches the browser, a log or the live feed. A
  sign-in belongs to the admin who started it; one at a time. Without Docker access the dialog shows the same steps for
  any computer with the CLI. New `agent-runner/signin.py`, `backend/provider_signin.py`, routes
  `/api/providers/<id>/signin…`, `/check`, `/probe` (admins only).
- **Says what you pasted.** Subscription code, API key (costs extra per use, needs an explicit yes), renewal code, browser
  cookie, sign-in code or a key of another provider, each in one plain sentence; `export NAME=…`, quotes and line breaks
  are forgiven. Each provider keeps exactly one credential, so a forgotten API key is no longer billed instead of the
  subscription.
- **Test call, end date and reminder.** After connecting, one tiny request through the CLI (API keys: the provider's free
  model list) tells in plain words whether it works, the plan limit is reached, the sign-in ended, the code is wrong or
  the account may not use the CLI. The card shows the end date (one year after the sign-in); two weeks before, admins
  get a banner with a one-click *Renew*. English and German. See `docs/providers.md`.
- **Knowledge view `#/knowledge` (entry M2, behind `AIWERKSTATT_FIRM` and `AIWERKSTATT_FIRM_KNOWLEDGE`).** Search with the
  hit marked in a short snippet, the documents as a tree by kind (memory, lessons, handovers, projects, notes), one
  document drawn from markdown by a small safe reader (raw HTML stays text, images show their alt text, `javascript:` and
  every other scheme is neutralised, links only to http, https, mailto and documents of the store), backlinks and links
  without a target. History lists every revision with a line diff against the current text or the previous revision and
  restores one as a new revision; restoring needs a fresh confirmation (new purpose `knowledge.restore`). The editor shows
  the front matter as a form (name, type, description), keeps unknown front matter lines and saves an untouched document
  byte for byte, with a preview and the revision it edited (a conflict offers to load the current version). An index page
  shows the generated `INDEX.md` and the topic indexes. Members read, admins write, guests see nothing and have no
  navigation entry; on the phone the list and the document are two pages. English and German. New route
  `GET /api/firm/knowledge/index`. See `docs/knowledge-view.md`.

### Fixed
- The company view texts for the background service `firm-knowledge` (name and purpose in English and German) were missing, so the frontend test that pins every announced service failed in CI; they are added.
- **Provider secrets are now really encrypted at rest.** Every value of the secrets table (provider keys and
  subscription tokens, the GitHub token, forge, registry and notifier secrets) is stored with AES-256-GCM, a fresh nonce
  per write and the row name bound as associated data. The key lives outside the database: `<data>/secret.key` (0600,
  created on first use) or `AIWERKSTATT_SECRET_KEY`. Existing plaintext values are encrypted once at start, in one
  transaction and each checked before it replaces the old one; afterwards the file is vacuumed and runs with
  `secure_delete`, so no old plaintext stays in free pages. A missing or different key never deletes anything: the
  integrations look "not connected", saving a new secret is refused with a plain message (English and German),
  `/api/health` reports `secrets.ok`. Tools: `python3 -m secret_box status | rotate | forget-undecryptable`. Back up the
  key file together with the data volume; a version before this one cannot read the encrypted values (re-enter the keys
  after a downgrade). New dependency `cryptography`. See `docs/security.md`, "Encryption at rest". Tests:
  `backend/tests/test_secret_encryption.py` (old-state migration, wrong or missing key, raw-byte probe of the database
  file and its WAL).
- **No more sign-in of its own for the plan readout.** The optional "Connect Claude account" button of the usage dialog
  built its own sign-in link with the CLI's client id and sent the CLI's User-Agent; the provider's terms allow
  third-party apps only the unmodified CLI. It is removed together with its routes (`/api/planlimit/connect…`), and rows
  it may have stored are deleted at start (storing them had never worked). The usage dialog and the quota controller now
  take a subscription's session and weekly use from what the unmodified CLI itself reports during a run (its
  `rate_limit_event`; the runner keeps the latest per account in `<events>/plan/`). The backend makes no provider call
  for it; the numbers appear after the first run on a subscription and never mix two accounts. A repository-wide test
  (`backend/tests/test_no_client_impersonation.py`) fails on a CLI client id, a CLI User-Agent or an own OAuth request in
  shipped code. See `docs/security.md`, "Provider sign-in".
- A `rate_limit_event` whose `rate_limit_info` is not an object no longer breaks the stream parser of a run.

## 0.63.0 — 2026-12-03

### Added
- **Knowledge store for the company part (entry M1, area `knowledge` of `AIWERKSTATT_FIRM`, default on while the master
  switch is on).** Markdown files in the new `knowledge` volume are the source (`memory/`, `lessons/`, `handover/`,
  `projects/<slug>.md`, `notes/`; the common agent memory front matter `name`, `description`, `metadata.type`); the
  database is only an index: FTS5 search (`unicode61 remove_diacritics 2`), `[[name]]` and markdown links with backlinks,
  an automatic `INDEX.md` (newest first, at most 150 lines) plus one topic index per kind. Every save keeps an append-only
  copy under `.history/` (restore writes a new revision, deleted documents come back), checks the revision the caller
  edited, and is washed first: a credential refuses the save with the rule name, never the value. The company worker
  watches the folder (polling, no inotify needed) and picks up changes made outside the app with their own revision. The
  old places (`<vault>/<slug>/knowledge.md`, `AIWERKSTATT_KNOWLEDGE_DIR`, `AIWERKSTATT_MEMORY_DIR`) are adopted once, byte
  for byte, never overwriting. Zip export and import with checks for `../`, links, size and washing; importing twice
  changes nothing. Routes under `/api/firm/knowledge`: members read, admins write, guests have no access; every write is
  in the audit chain. The night report now writes into the store (`notes/reports/`). See `docs/knowledge-store.md`.

### Fixed
- The night report worker test pins the clock to its test day; it only passed on the calendar day of its fixed timestamp.

## 0.62.0 — 2026-12-03

### Added
- **Issue watch view `#/issues` (admins only, behind `AIWERKSTATT_FIRM` and `AIWERKSTATT_FIRM_ISSUES`).** Cases with repo,
  number, title, reporter (trusted, new, team or unknown), stage and the answer deadline as a traffic light that is also
  written out; counts, filter by repo and by open or all. One case shows its stages with "move on", the facts, the odd
  reasons in plain words, the task, the replies and an editor for an interim answer, the final answer or closing, with a
  preview that carries the footer exactly as it will be posted. Approve and reject sit on every waiting draft; approving
  needs a fresh confirmation (new purpose `issue.post`). Reporters page with the trust switches and the book per reporter,
  repos page with the repo choice and the write-only forge token. Issue text is drawn as plain text only. English and
  German. `GET /api/firm/issues` also returns the footer, the server clock and the trust of each reporter. See
  `docs/firm-issues-view.md`.
- **Updates view (`#/updates`, entry U3 of the company plan, behind `AIWERKSTATT_FIRM` and the area switch
  `AIWERKSTATT_FIRM_UPDATE_WATCH`).** A card for AIWerkstatt itself (version, newer version, "Open the updater" opens the
  one-click updater dialog from any page) and one card per watched container: state (up to date, maturing, ready, blocked,
  on hold, skipped, updating, checking, rolling back, ...), installed tag, what is available, mature from, mode and the last
  run with its before/after summary; filters for waiting updates, trouble, observing and applying. One container opens as a
  detail page with the facts (image, compose project, builds, maturity time, window, health, probe, last check), the actions,
  and the before/after table of any run (health, probe, restarts, errors per minute; what got worse is marked) with the
  reasons for a rollback and the protocol. Actions (admin, each with a fresh confirmation): **Apply now** (skips maturity
  time, window and mode, bound to the exact build the person saw, lapses after two hours, refused while held, skipped,
  blocked or without a newer build), **Hold** (open end or 1 to 90 days; keeps automatic updates back), **Skip this version**
  (a newer build ends the skip; also hides a reported newer tag), switch the **mode**, check one item now, and the
  **emergency stop** of the update watch with the own PIN. New routes: `POST /api/firm/update-watch/items/<id>/apply-now`,
  `.../hold`, `.../skip` and `GET /api/firm/update-watch/runs/<id>` (washed protocol; a coordinator token may read it).
  The web app only writes the request; the firm worker still does everything on Docker. Texts in English and German; walk-through
  `scripts/updates_rundgang.py`. See `docs/firm-updates.md`.
- **Secret washing and a write-only credential mask for the company part (area `secrets` of `AIWERKSTATT_FIRM`, default on
  while the master switch is on).** Chat (title, request and follow-ups, also what the agent is handed), the task timeline,
  the live feed, the knowledge notes and event payloads are washed before they are stored or shown: a finding becomes
  `[redacted:<rule>]` with the name of the rule, the value is never logged. There is one net of patterns: the leak scanner
  rule file `backend/scrub/rules.default.toml` now also carries the text-only rules (`scope`, `strict`, `keep` fields) and
  `backend/firm/wash.py` reads it instead of keeping its own list; commit hashes stay readable in text between people while
  notifications and reports stay strict. `looks_secret(text)` is there for the chat protection. Provider keys, forge tokens,
  notifier credentials and registry read tokens are written with `PUT` only and answer `{ok, fingerprint}`: an HMAC with a
  per-instance pepper, four plus four hex characters; the overview lists show the same fingerprint instead of a plain
  hash. A static guard over the syntax tree (`backend/firm`, `backend`, `agent-runner`) fails the tests when a credential
  would reach a program through its argument list. See `docs/secret-mask.md`.
- **Plans view (`#/plans`, entry P2 of the company plan, behind `AIWERKSTATT_FIRM` and the area switch `AIWERKSTATT_FIRM_PLANS`).**
  A list of all plans with their state (draft, active, paused, withdrawn), hours, progress, the hours still ahead and a
  reserve line (runway against the warning horizon); filter per state. One plan opens as a detail page
  (`#/plans/<name>`): who drafted it (a person, the Chief, a file or the command line), an entry table (ID, title, tier,
  hours, dependencies, state; one card per entry on a phone), a time line drawn from the engine's own simulation with a
  "what if there were n slots" choice and the measured pace, waits for other plans, and the difference between a draft
  and the text that was approved (added, removed and changed entries and fields; instructions only as a line count, never
  the text). Admins approve (own PIN plus the hash of the text that was looked at), pause, resume, withdraw, delete a draft,
  set the plan priority and switch an option on; everybody else sees a short note. New read routes
  `GET /api/firm/plans/<name>/schedule?slots=` and `GET /api/firm/plans/<name>/diff` (admin, coordinator token and Chief
  token read, same rows in the role table); the text of an approved plan is kept in the new table `plan_approved` as the
  base of the comparison. English and German, light and dark, 390 and 1512 px (`scripts/plans_rundgang.py`).
- **Releases view `#/releases` (company area, behind `AIWERKSTATT_FIRM` and the trains switch).** Per repo: version on the
  default branch against the last release, the unreleased changelog entries, the running or last train with its seven
  stations, every gate step (green, red or running) with a washed log excerpt, the reason when it is stuck and who is on
  it, and the buttons start train (fresh confirmation), approve release (the train's own confirmation, typed words),
  cancel and look again, in English and German. The document `GET /api/firm/releases` never waits for the forge: the
  train's tick looks at every repo (at most every five minutes, at once on request) and keeps the result in memory;
  texts from outside are washed and the forge token is cut out. See [release view](docs/release-view.md).

### Changed
- Washed text now says `[redacted:<rule>]` instead of `[removed]`; the answer of the notifier credential route is
  `{ok, fingerprint}` (the yes/no list is read from the settings view).

## 0.61.0 — 2026-12-02

### Added
- **Sign-in security for the company part (off by default, area `security` of `AIWERKSTATT_FIRM`).** One role table
  for every route (`backend/firm/access.py`, a matrix test walks `app.url_map` and fails on a route without a line or a
  role that gets further than its line); a new read-only role `guest` (projects and tasks, no file contents, knowledge
  or live feed, never writes). Second factor per user: passkeys (WebAuthn, ES256 and Ed25519, verified by a slim
  standard-library check in `backend/firm/webauthn.py`, tested against the RFC 8032 vectors and a virtual
  authenticator; https or localhost) and authenticator-app codes (RFC 6238) with ten single-use recovery codes; an
  optional password next to the PIN; "second factor required for admins" with a 48-hour grace period, never a lockout.
  Critical writes (publish, release, settings, users, providers, the forge token, update install, project delete, own
  password and factors, plan approval, credentials and settings of the company areas) need a fresh confirmation: single use, at most 120 seconds, bound to user, route and the SHA-256
  of the body (`POST /api/confirm/begin|finish`, header `X-Confirm`). CSRF double submit (cookie `aiw_csrf` + header,
  bound to the session), `SameSite=Strict` session cookie, `Secure` over https, a new session at sign-in, rate limits per
  address and per user (429 with `Retry-After`), every step in the audit chain. The page brings the second sign-in step,
  a security dialog (QR code, keys, passkeys, recovery codes, password), one confirmation dialog for every critical
  change, guest mode without write controls, and role and factor management for admins, in English and German.
  Optional compose profile `tls` (TLS sidecar with a local certificate authority or your own certificate) so passkeys
  work on the LAN. The area must say `on` (`AIWERKSTATT_FIRM_SECURITY`, set by default in `docker-compose.yml`); with it off
  the app signs in and behaves as before, the role table still applies. See `docs/sign-in-security.md`.

## 0.60.0 — 2026-12-02

### Added
- **Flow and capacity pages (behind the company switch).** `#/company/flow` follows every request of the request book through
  request, plan, build, review, release, live and accepted: red with the reason in plain words (waiting for a person, nobody
  picked it up, stalled, review out of rounds, failed task, draft or paused plan, acceptance overdue) and a chip for who is on it
  (a person, the Chief, a slot, a watcher), with jumps to the tasks, plans and releases and a filter. The time limits are the
  ones of the book's deadline watch. `#/company/capacity` shows the slots per department with the remaining time of every
  running task, the queue with the existing priority buttons (read-only for members), the quota state per provider account
  (admins) and a **department switch** (admin, own PIN again, audit line): Build off stops new work from starting and "on"
  returns to the earlier number of slots; Review off switches the review runner off and "on" returns to its earlier mode.
  New area switch `AIWERKSTATT_FIRM_FLOW` (default on while the company switch is on); routes `GET /api/firm/flow`,
  `GET /api/firm/capacity`, `POST /api/firm/capacity/departments/<build|review>/off|on`; coordinator tokens may read both, nothing
  else changes for them. English and German. See `docs/firm-flow.md`.

## 0.59.0 — 2026-12-02

### Added
- **Issue watch core (company core, behind `AIWERKSTATT_FIRM`).** New area switch `AIWERKSTATT_FIRM_ISSUES`. The `firm`
  worker polls the issues, pull requests and comments of watched repos through the forge adapter (GitHub-compatible API):
  every list call sends `If-None-Match`, a 304 costs nothing against the rate limit and still counts as a confirmed poll,
  and the repo pauses until the forge's reset time when the limit runs low or the forge says "wait". The cursor moves only
  after a whole listing went through, so an outage loses nothing. One case per `repo#number` with stage, forge state,
  reporter and answer deadline; reporters are identified by their numeric forge id (`trusted` and `alone` are off by
  default and set by an admin only); a ledger books every contribution once (opened, edited, closed, reopened, comment,
  comment edited) and a daily reconcile fills gaps. At most one open task per issue: a second attempt becomes a follow-up
  note. Stages analysis → task → build → release → reply → close with an approval level per stage (default: every post
  needs a click). First-answer deadline (24 h for trusted reporters) with one escalation, then one overdue event. Issue
  text is fenced as untrusted data; credentials, money, legal, security reports, prompt injection, an odd tone and every
  pull request always go to a person. The forge token is write-only (fingerprint only). New night report section
  "Issues"; admin API under `/api/firm/issues`, coordinator token reads. See [docs/issue-watch.md](docs/issue-watch.md).
- **Night report and notifier (company core, behind `AIWERKSTATT_FIRM`).** New area switches `AIWERKSTATT_FIRM_NOTIFY` and
  `AIWERKSTATT_FIRM_REPORTS`. At a set time (default 05:30, in the configured time zone) the `firm` worker builds one report
  from every registered section: tasks, releases, updates, quota, heals and stalls, open questions, decisions due and other
  notices (overdue items first). Each source announces its own section (`night_report.register_section`); a source that is
  missing, switched off or failing leaves its section out without a trace, nothing depends on any source. The report is kept as
  a knowledge document `knowledge/notes/reports/<date>.md` (front matter in the common memory format, items as checkboxes)
  and shown at `#/reports` (list, report, tickable items, "build report now"). The notifier (`firm/notify.py`) has the channels
  webhook, push service (topic address), mail (SMTP, STARTTLS or TLS) and none, the levels A (immediately), B (bundled in the
  daytime), C (only in the report) and D (only counted), quiet hours with a time zone (level A optionally breaks them), retry
  with back-off, and bundles a flood of messages into one. Every outgoing text is washed (credentials, tokens, long hex strings,
  credentials inside addresses); credentials are write-only (entry mask, stored once, never shown or logged, also removed from
  error texts). The old command hooks `AIWERKSTATT_PLAN_NOTIFY` and `AIWERKSTATT_REVIEW_NOTIFY` keep working: with a channel set
  their text goes through the notifier (level A), otherwise the command runs exactly as before. New admin routes
  `GET|PUT /api/firm/notify`, `PUT|DELETE /api/firm/notify/secret/<name>`, `POST /api/firm/notify/test`,
  `GET /api/firm/reports[/<date>]` (also for a coordinator token), `POST /api/firm/reports/run` and
  `POST /api/firm/reports/<date>/items/<id>`; all 404 while the switch is off. Texts in English and German; walk-through
  `scripts/reports_rundgang.py`. See `docs/notify.md`.

## 0.58.0 — 2026-12-02

### Added
- **Plans in the app (behind the company switch).** The `projectplan/2` engine now also runs inside the app: plans live in the
  database (`plans`, `plan_entry_state`), a draft comes from a file in `data/firm/plans/drafts` or from `POST /api/firm/plans`,
  and the `firm` worker files every ready entry through the internal task function (no chain token needed; plan tasks run
  like coordinator tasks). **Approval is a human act:** an admin session, a fresh confirmation (the admin's own PIN, five wrong
  tries lock it for ten minutes) and the SHA-256 of the draft that was looked at; the hash, who and when are frozen, and a draft
  rewritten in between is refused (409). Without the confirmation the answer is 403. Pause and resume, withdraw (running entries
  go on, nothing new starts, re-approval possible), plan priority 1-9, switching an option on, done and retry by hand, and waves
  (`<plan>:<project>/<ID>`, the view lists the plans a plan waits for and whether they exist). Every step lands in the audit
  chain and on the event bus (`plans.*`). New token profile **`chief`**: reads projects, tasks, plans, register and events and
  writes plan drafts (own hourly limit, `AIWERKSTATT_CHIEF_RATE`), nothing else; it can never approve, pause, withdraw,
  re-prioritise, change settings or release. The command line tool and its tests are unchanged; the image ships the engine in
  `chainlib/`. See `docs/firm-plans.md`.
- **Runway warning with a configurable horizon.** In the app the plans' runway warns below a horizon you set (1-240 h, default
  24 h, `GET/POST /api/firm/plans-settings`); a running entry counts only with the time it still needs; the pace per model
  family comes from the real start of the slot (as in the scripts). The warning is one event `plans.runway`, armed again only
  above 1.5 x the horizon. The scripts keep their fixed 6 h unless the horizon is passed.
- Area switch `AIWERKSTATT_FIRM_PLANS` (default on while the master switch is on), service `firm-plans` in the register (every
  minute, kill switch file `data/firm/OFF-firm-plans`).
## 0.57.0 — 2026-12-01

### Added
- **Related apps (behind `AIWERKSTATT_FIRM`).** The company page shows a tile per sister application (name, link, optional
  health dot) set by an admin under *Related apps*. No shared sign-in, no shared code, no dependency. Documents how a sister
  instance sends wishes through the app feedback inbox (`docs/related-apps.md`).
- **Company view (behind `AIWERKSTATT_FIRM`).** `#/company` shows the org chart: a Chief card (*Not set up* until the Chief
  exists), the departments Build and Review with one tile per worker slot (task, project, model, running time), and the
  watchers (background services with plain-language name and purpose, state, last and next run). On a wide screen it is a
  tree with flush cards, on a phone a stacked list. A click on a busy tile opens a side sheet with the live feed of that
  task (full screen on a phone). Admins can stop and restart a service with an emergency stop that asks for their own PIN
  again (five wrong entries lock it for a few minutes; both directions are audited). New routes: `GET /api/firm` (admin,
  member, coordinator token read-only; other roles get no content), `POST /api/firm/services/<name>/off|on`. All of it is
  404 while the switch is off. Texts in English and German. See `docs/firm-view.md`; walk-through
  `scripts/company_rundgang.py`.
- **Quota controller per provider account and tier policy (company core, behind `AIWERKSTATT_FIRM`).** With the new area
  switch `AIWERKSTATT_FIRM_QUOTA` every provider account gets its own controller (target curve, dead band and damping,
  emergency brake, priority reserve for urgent and issue work, hand limit, modes off/observe/on, default observe) and the
  single controller stops. A plan is measured by its usage source over the plan week, an API key by its tokens in percent of
  the budget over its budget window (cap 0 once the budget is spent), a local model only by its fixed concurrency. The
  control variable is the number of build slots per account: an order whose account is at its limit waits while orders of
  other accounts keep starting; reviewer orders never wait on an account; `observe` never limits anything. New tier policy
  (area switch `AIWERKSTATT_FIRM_TIERS`): task class (trivial, light, standard, hard, critical) to model and effort per
  provider, defaults from auto mode's ladder, editable by admins and used by auto mode for every task; a per-task choice
  still wins. Admin API `GET /api/firm/quota`, `PUT /api/firm/quota/<id>`, `GET` / `PUT` / `DELETE /api/firm/tiers`; new
  view *Company › Quota per account* (`#/company/quota`) with one card per account and the tier table (English and German).
  See `docs/quota-accounts.md`.

### Changed
- **Phone header.** Below 720 px the header keeps the logo, the help symbol and one menu button; providers, usage, users,
  account, language, version and sign-out moved into the menu sheet (tap targets of at least 44 px). Wide screens keep the
  full row.
- **"Check for updates" row** now sits in the page content column (flush with the page title, also next to the side bar)
  instead of floating over the whole width.
- Update watch card: the status line is a sentence in the user's language ("5 containers watched. Nothing needs your
  attention." / "No containers opted in yet. …").

### Fixed
- Gate fix: two things turned the backend CI red on Python 3.12. (1) The release-train archive check refused an
  absolute path only where the interpreter has no extraction filter; the 3.12 `data` filter silently strips the leading
  slash instead. The check now refuses absolute and `..` entries itself, the same on every interpreter. (2) Two processes
  opening a fresh firm database at the same moment could fail with "database is locked" on the switch to WAL (SQLite
  does not call the busy handler for that statement in some races). The switch now looks first and retries until the
  busy timeout is used up.
- Test fix: the app feedback tests no longer race the live orchestrator loop. Where the docker SDK is installed (the release
  gate) the loop claimed the queued task before the test read its "submitted" state, so `test_auto_creates_one_fenced_restricted_task`
  failed with `in_progress`. The test class now stops the loop from polling the queue.
- **Company view, German:** the walk-through fixture announced a service under an unknown name, so its title and purpose
  stayed English. The fixture now uses the real service names, and `company.test.mjs` fails when a fixture service is not
  announced by the worker or when a built-in service lacks a title or purpose in either language. The walk-through also
  checks the German page for English register text and shows the update watch as running fine instead of an error.

## 0.56.0 — 2026-12-01

### Added
- **Update watch engine (company feature, behind `AIWERKSTATT_FIRM`).** The `firm` worker watches the containers you opt
  in (label `aiwerkstatt.watch=1` or a compose project registered in the app; everything else is never looked at, the
  own stack is only shown and stays with the one-click updater). It asks the registry directly over HTTPS (anonymous or
  with an optional write-only read credential) for a new digest of the same tag and reports newer version tags. A new
  digest becomes ready after a maturity time (default 3 days) and is applied only in mode `apply` (default `observe`
  never changes anything) inside a maintenance window: the fixed executor `scripts/watch-apply.sh` in the updater pulls
  exactly that digest and recreates the one service in its compose project. A before/after check (health, optional
  HTTP probe, restarts, error rate in the log) rolls a worse result back to the previous image and blocks that digest.
  Events and audit lines for every step, kill switch `data/firm/OFF-update-watch`, area switch
  `AIWERKSTATT_FIRM_UPDATE_WATCH`, API under `/api/firm/update-watch`, real probe run `scripts/update_watch_probe.py`.
  The Docker proxy surface is unchanged; the `firm` worker now reaches Docker through it (no socket). See
  `docs/update-watch.md`.
- **Release train per repo as a service (company core, behind `AIWERKSTATT_FIRM`).** A repo register (forge remote, release
  kind `none` / `tag` / `release` / `image`, default branch, version files, changelog, delivery forms, approval `manual` or
  `auto`) and a gate definition per repo (branch check, version check, leak scan, review-runner check commands, a security-gate
  preset). One train per repo at a time (refused by the database as well): it pins the branch tip, assigns the version at merge
  (Unreleased entries become the next version and its changelog section in a version commit pushed fast-forward only), runs the
  gate on exactly that commit, waits for an admin's approval with a fresh single-use confirmation, tags exactly the gated commit
  through the forge API (an existing tag is never moved), creates a pre-release, downloads and verifies the published archive
  (checksum, version inside, leak scan of the unpacked files, every delivery form) and only then sets the latest marker. A red
  gate never tags and raises an event with a proposed fix task; a finding in the archive keeps the release a pre-release; a train
  stuck for more than two hours raises an event. The forge token is sent only as an HTTPS header and to git only through the
  child's environment. Routes: `GET /api/firm/repos`, `GET /api/firm/trains[/<id>]` (admin, coordinator token),
  `PUT` / `DELETE /api/firm/repos/<id>`, `POST /api/firm/repos/<id>/train`, `POST /api/firm/trains/<id>/cancel|confirm|approve`,
  `GET /api/firm/trains/<id>/log/<step>` (admins only); new area switch `AIWERKSTATT_FIRM_TRAINS`. See `docs/release-train.md`.
- **Provider accounts and token metering (company core, behind `AIWERKSTATT_FIRM`).** Every credential source is an account
  (`subscription`, `api_key`, `local`) with a budget window (day, week, month; UTC calendar windows). Existing connections
  migrate into accounts on first read without any change of behaviour (the migrated account keeps the provider-wide
  credential, no budget). Runners now report input tokens and the account in their usage file; the web app folds each file
  exactly once into a ledger, so an API key's consumption is counted per account and window and shown as percent of its token
  budget. Currency appears only from an optional price table (empty by default, no built-in prices). Projects can choose their
  account; an account can hold its own credential, which is never returned by any route or written to the audit chain.
  Admin API: `GET /api/firm/accounts`, `POST` / `PATCH` / `DELETE /api/firm/accounts[/<id>]`, `PUT` / `DELETE
  /api/firm/accounts/<id>/secret`, `PUT /api/firm/projects/<id>/account`, `PUT` / `DELETE /api/firm/prices`; new area switch
  `AIWERKSTATT_FIRM_ACCOUNTS`. See `docs/provider-accounts.md`.
- **Company core (off by default).** New package `backend/firm/` (standard library only) with an internal event bus
  (`emit`, claim with a lease, `ack`; two readers, also in two processes, never get the same event; an acknowledged
  event is never delivered again; 30-day retention), an internal service register (services announce name, title,
  purpose, state, last and next run; kill switch file `data/firm/OFF-<name>`), an append-only audit log as a hash chain
  with a verify command (`python -m firm.audit verify`) and an anchor file that also reveals removed lines, and a new
  long-lived `firm` container (same image, `python -m firm.worker`, heartbeat health check, no Docker access) for the
  schedulers. Everything sits behind the master switch `AIWERKSTATT_FIRM` (default `off`; then the app behaves exactly
  as before and the new routes answer 404) plus one switch per area. Read-only API: `GET /api/firm/register`,
  `GET /api/firm/events?since=` (admin, coordinator token) and `GET /api/firm/audit/verify` (admin). SQLite runs in WAL
  mode with a busy timeout for the two processes; the migration is idempotent. See `docs/firm-core.md`.
- **Decision register and request book (company core, off by default).** Two lists in the new area `book`
  (`AIWERKSTATT_FIRM_BOOK`): decisions (topic, reference, state `approved`/`running`/`declined`/`done`/`info`, text, source,
  author, revision) and requests (wording, project, state `open`/`planned`/`in_progress`/`waiting_for_human`/`published`/
  `accepted`/`dropped`, links to tasks and plans). States only move along allowed steps; **a request is accepted only after
  it was published and with an acceptance proof, otherwise the answer is 409**, and an accepted request is final. One write
  path for the state. A coordinator token reads and proposes, an admin approves (proposals apply through the same rules).
  The new `firm-book-deadlines` job of the `firm` worker bundles overdue requests into **one** event per round and never
  repeats one inside the reminder pause. API under `/api/firm/decisions`, `/api/firm/requests`, `/api/firm/proposals`;
  views `#/company/decisions` and `#/company/requests` in English and German. See `docs/firm-book.md`.
- `AIWERKSTATT_BACKGROUND=off` lets `import app` start without background threads (tests that only need the routes).
- **The interface speaks English and German.** Every user-facing text moved from the code into catalogs
  (`frontend/src/i18n/en.json`, `de.json`) with placeholders, plural forms and `Intl` numbers, dates and "ago" times. The
  language follows the browser; a switch in the header (and on the sign-in screen) overrides it and is remembered. A new
  language checker (a Node test in CI) fails on missing keys, differing placeholders or plural forms, unused keys,
  visible literals left in JSX and hand-made locale formatting. See [docs/i18n.md](docs/i18n.md).
- **A hash router and a navigation shell for the coming company areas.** `#/gallery`, `#/project/<id>` and `#/thread/<id>`
  are real addresses now (back and forward work); `#/company`, `#/chat`, `#/knowledge`, `#/plans`, `#/issues`,
  `#/releases`, `#/updates` and `#/reports` open a "being built" page. They show only with the new main switch
  `AIWERKSTATT_FIRM=on` (default `off`, the company core's `GET /api/me` answer carries it as `firm.on`): a side bar from 900 px,
  a bottom bar with *More* on phones, one list for both. With the switch off the app looks and behaves as before, apart from
  the language switch. See [docs/navigation.md](docs/navigation.md).
- Walk-through `scripts/nav_rundgang.py` (navigation, one navigation per width, language switch, layout check).

### Changed
- `frontend/src/App.tsx` (about 1,800 lines) is split into modules (`views/`, `dialogs/`, `pool/`, `project/`, `update/`)
  without a change in behaviour; the app shell keeps sign-in, header, banners and routing.
- Error messages and empty states are catalog entries (`err.*`); "1 runs"-style plural slips in the usage and update texts are
  gone. The walk-throughs `errors_rundgang.py` also run in a flat walk-through stage and read `RUNDGANG_OUT`.

## 0.55.0 — 2026-12-01

### Fixed
- **The one-click update installs the latest published release, not the branch head.** `scripts/self-update.sh` asks for
  `releases/latest` (only promoted releases) and, in a git checkout, fetches exactly that tag, checks that the version
  inside is the version on the tag and fast-forwards to the tag commit (refused when the tag is not a descendant).
  Before, an update could bring commits that never passed the release gate.
- **Installs from the release zip can update.** Without `.git` the updater downloads `aiwerkstatt-<v>.tar.gz` and its
  new `.sha256` file from the release (no checksum file or a wrong checksum = no update, nothing changed), rejects
  archives with paths outside their folder or another version inside, unpacks into a stage folder, moves the old files
  aside (`.update/previous`), swaps, builds, checks the health URL and restores the old files when anything fails.
  `.env`, `data/` and the volumes are never touched. Before, it stopped with "no git checkout".
- **Compose changes travel with the update, without hand work.** The update builds the images and creates or
  recreates every app service of the new `docker-compose.yml` (new containers, new variables with defaults, changed
  mounts, new volumes) instead of only `web`, removes services a release dropped once the new version is healthy, and
  on rollback removes what the new release added before the old stack comes back. The new file is checked together with
  the install's `.env` and `docker-compose.override.yml` before anything is swapped (exit 8 with a plain message,
  nothing changed). `.env` and the override are never touched; a `docker-compose.yml` edited in place is never
  overwritten but reported. Changes to `dockerproxy`/`updater`, which carry the update, are reported and applied by
  the next `docker compose up -d` (the launchers run it on start).
- **No update while tasks run.** `POST /api/update/install` answers 409 with a plain explanation while an agent run is
  alive. **Update after current tasks** (`{"when": "after_tasks"}`) lets new tasks wait, the running ones finish and
  then starts the update by itself; cancellable (`DELETE /api/update/install`). New tasks also wait during the install,
  until the updater reports back (at most `AIWERKSTATT_UPDATE_HOLD_MAX_S`, default one hour). Status:
  `GET /api/update/status`.

### Added
- Update dialog with the release notes of the new version (the CHANGELOG section of the tag, shown as plain text), the
  busy note and the scheduled/running/rolled-back states in the banner.
- `release.yml` publishes `aiwerkstatt-<v>.tar.gz.sha256`; `promote.yml` refuses to promote without a matching one.
- Updater result file `.update/last-result`, one run at a time (lock), exit codes in `docs/updater.md`.
- README section "Update" with the one-time step for older installs; `docs/updater.md`.
- Tests: `test_self_update_script` (46: tag instead of branch head, archive path with checksum/version/path checks,
  compose changes from the last public compose file for zip and git installs, rollback, data kept), `test_update_guard` (17), `frontend/tests/releaseNotes.test.mjs`; walk-through
  `scripts/update_rundgang.py` with the layout check.
- Blueprint for company features (`docs/firm-blueprint.md`) with the decisions taken, a roadmap section in the README and a "Public first" note in the parity inventory. Documentation only.

## 0.54.1 — 2026-11-30

### Fixed
- Release gate: two test placeholders that looked like an API key (token-scrubber test, error-state demo script) are assembled at runtime, and the two matches in the commit history are listed in `security-exceptions.json` (dummy values, with expiry).

## 0.54.0 — 2026-11-30

### Fixed
- Quota controller: the temporary file of an atomic write is unique per call, and the live regulation thread can be switched off (`AIWERKSTATT_QUOTA_LOOP=off`, used by the tests), so it can no longer collide with a caller in the same process (flaky test run).

### Added
- **Plain-language errors and empty states** (`frontend/src/friendly.ts`): every failure the UI shows is now one sentence for what happened plus a "What now?" line — GitHub token missing/expired/rejected, GitHub request limit reached or GitHub down, no GitHub account connected, nothing to publish, secret scan stopped a publish, review runner off, signed out, no permission, server error, server unreachable, failed task. Never a status code, JSON, stack text or token fragment (token-like strings are scrubbed).
- A banner (and, before the first load, a full-screen notice that retries by itself) while the server does not answer; an unreachable server is no longer mistaken for "signed out".
- Empty-project and stale-test-runner states carry a "What now?" hint.
- Tests: `frontend/tests/friendly.test.mjs`; walk-through `scripts/errors_rundgang.py` (fixture + intercepted API answers, phone and wide, light and dark).
- **A session never ends silently without an answer**: 20 minutes before the maximum session duration (`WK_MAX_SESSION`, default
  2 h) the agent gets one heads-up in its session (save state, no new long runs; `WK_MAX_SESSION_WARN`, seconds, 0 = off).
  A session that runs into the maximum with an unanswered task now reports a distinct `no_answer` result field
  (`reason: max_session`) and an explicit event instead of a plain failure; the task is queued again and resumes the same session.
- Tests: `test_session_max_duration`.

## 0.53.0 — 2026-11-30

### Added
- **Light theme**: the UI now follows the system colour scheme (`prefers-color-scheme`). All palette values, tints, overlays and status colours are CSS variables; the dark look is unchanged.

## 0.52.0 — 2026-11-29

### Added
- **Quota controller** (`docs/quota-controller.md`): keeps the weekly spend of a plan on a target curve (90 % twelve hours before
  the reset by default) and moves one control variable, the number of build slots. Short window only when the usage source
  reports one, dead band and damping (one slot at a time, fresh measurement, rest after a switch), priority reserve for urgent
  orders (never while ahead of plan), emergency brake, hand limit (never regulates against the operator), estimate between
  whole percents (always labelled), quiet in normal operation. Modes `off` / `observe` (default) / `on`, emergency file
  `quota-controller-OFF`. The usage source is an exchangeable adapter (`file` via `AIWERKSTATT_QUOTA_USAGE_FILE`, the connected
  Claude account, or your own via `quota_source.register`); without a source the controller is inert.
- `GET/POST /api/quota` (admins, format `quota-controller/1`) and a "Quota" card in the overview: target curve, used, gap,
  build slots, forecast, recent events, mode buttons.
- Tests: `test_quota_controller` (rules, setting, adapters, API and a simulated week with outages, stale data, a person
  switching the slots, urgent orders, a short-window plan and reviewer slots).

## 0.51.1 — 2026-11-29

### Fixed
- Phone: the "Project knowledge" header is a full 44 px tap target and no longer wraps its title; the "Where do I get a key?"
  link in the provider list stays on one line.
- Project cards say "1 task" instead of "1 tasks".

## 0.51.0 — 2026-11-29

### Added
- **Measured plan pace per model family**: `GET /api/threads/<id>` reports `started` (first real run start). The multi-project
  plan keeps one measurement per finished task (slot time vs. plan hours) and derives the pace factor per model family
  (median of the newest 8, inherited when fewer than 3). The runway warning uses it; the environment override still wins.
  Quick proofs, hangs and tasks without a real start are ignored. See `docs/chain.md`, "Measured pace per model".
- Tests: `test_measured_pace_per_model_family`.

## 0.50.1 — 2026-11-29
### Security — dependency maintenance
- Frontend: `npm audit fix` clears three high findings (nanoid, source-map-js, Vite dev server); all in-range updates applied
  and the Vite floor raised to 6.4.6. `npm audit`: 0 findings.
- Backend pins raised: Flask 3.1.3 (two low findings), requests 2.34.2 (two medium findings), gunicorn 27.0.1, docker 7.2.0.
  The full backend suite (470 tests) passes unchanged and the app boots under gunicorn 27. The `packaging` package is no
  longer pulled in transitively.
- Claude CLI pin in the agent-runner image 2.1.310 → 2.1.332 (all three provider CLIs install and start); web and
  agent-runner images and CI move from Node 20 (end of life) to Node 22 LTS.
- Third-party notices regenerated for the new versions.
- Not taken (major jumps, left as findings): React 19, Vite 8 with plugin-react 6, TypeScript 7 (needs a declaration for
  the CSS side-effect import). React 19 and Vite 8 build without code changes, but the in-browser behaviour was not proven yet.

## 0.50.0 — 2026-11-29
### Added — build/review split, part 2: reviewer slots, rework to the same builder session, flow API and card
- **Reviewer slot class** in the worker pool: while the review switch is probe or on, the last `review_slots` active slots
  (default 1, `AIWERKSTATT_REVIEW_SLOTS`) take reviewer tasks only; builders never use them and a waiting reviewer never stands
  behind waiting builders. `review_slots` 0, the switch off, a single slot or an unlimited pool keep one shared pool.
  `GET /api/pool` adds `review_slots`, `busy_review` and `role` per run and queue row.
- **Hand-off by the builder:** new builder tasks learn to commit and write `.aiwerkstatt/handoff.json` (commit, branch, checks,
  hint, release). The web app reads it when the reply arrives (no symlinks, 64 KB cap, removed after reading) and hands it to the
  review runner; the builder's slot is free at once and its session stays parked. A handed-over reply is not deployed; without a
  file nothing changes (short way).
- **Reviewer agent** started by itself when the runner has finished (`AIWERKSTATT_REVIEWER=agent`, or `manual` for findings
  through the API): a brief with commit, step results, task text, layout duty and the finding format; it writes
  `.aiwerkstatt/review-finding.json` and fast-forwards the main branch on green. One reminder for a reviewer without a valid
  finding, then a human decides.
- **Rework back to the same builder session:** an urgent follow-up in the builder's thread (resumes its session, before normal
  work) with the findings. Rework in the last round (`rounds_max`, default 3) escalates instead: a line in the task, the flow
  view and an optional notify command (`AIWERKSTATT_REVIEW_NOTIFY`, text on stdin). Green deploys when the hand-off asked for it.
  Every decision is acted on once.
- **Flow API** `GET /api/review/flow` (`review-flow/1`, admins and coordinator tokens): plan, build, review, rework, release,
  live and escalated per task with round, state, timeline, slots and counts. Admins see it as the **Build → review flow** card
  (stage counts, latest tasks, reviewer slot switch); reviewer slots are marked in "Agents at work" and review lines show in the
  task view.
- Settings `review_slots`, `rounds_max`, `reviewer`, `reviewer_model`, `reviewer_effort` through `POST /api/review/runner/mode`
  (admins; `mode` may be left out), logged in `data/review/mode.jsonl`. Docs: `docs/review-runner.md` (part 2), security and
  architecture notes, parity inventory, README section and picture; 35 new tests (`backend/tests/test_review_flow.py`).
### Fixed — gallery half row
- The project gallery uses fixed column steps (1 / 2 / 3); a lonely last card spans its row instead of standing alone.
### Added — layout check and layout duty
- `scripts/layout_check.py`: measures card rows (uneven bottoms, misaligned edges, half rows, holes), duplicates, clipped text,
  text beyond its card, page overflow, tap targets (phone widths) and raw identifiers; Chromium/WebKit/Firefox, any widths,
  light and dark. Parameters instead of constants (`--tap-min`, `--row-tolerance`, `--max-per-kind`), justified exceptions only
  (`data-layout-ok` or an exceptions file with a reason), report `layout_findings.json` plus the `LAYOUT:` line. Playwright is
  optional; a clear message and exit 2 if it is missing.
- Review finding: a green decision whose `layout` line reports open findings now needs `override_reason`.
### Fixed — phone layout found by the new check
- Phone widths (<= 560 px): buttons, chips and inputs are at least 44 px tall, and an odd last pool tile spans the row instead of standing alone.
- Tests with fixture pages (`backend/tests/fixtures/layout_*.html`), `docs/layout-check.md`, README section.
### Fixed — select overflow on phones
- Phone layout: `<select>` fields (task model, project provider/model/effort) are never wider than the row or card they sit in (project provider/model/effort share one width on phones, "Open live" does not wrap), so long option labels no longer push the card past the 390 px screen edge.

### Added — phone screenshots
- README shows three phone screenshots (project settings, task form, publish panel; the last two cropped to their card) rendered with the screenshot tool's phone mode, which now passes its overflow check.

## 0.49.1 — 2026-11-28
### Added — test gaps closed for modules with outward effect
- Measured which modules reach outside (GitHub, runner start, token exchange) with thin or no tests; the three largest gaps now
  have offline tests (fakes for HTTP and git, each test well under a second):
  `test_publish_delivery.py` (repo lookup/creation, leak-scan gate stops before any call, token only on the push, temp tree
  removed, release tag rules and target commit, zip export), `test_claude_adapter.py` (run argv without secrets, subagent guard
  wiring, usage limit vs. transient API error, stream parsing) and `test_planlimit.py` (PKCE connect, refresh, cache, last good
  value on failure).
### Fixed
- Runner: a malformed stream line whose `message` is not an object no longer raises in the Claude adapter.
### Changed — updater: pre-check, backup and rollback proven
- `scripts/self-update.sh` now checks before it swaps (clean checkout, remote reachable, strict fast-forward, newer version),
  records the old commit (`refs/aiwerkstatt/pre-update`), verifies the new version on the health URL and rolls back to the old
  commit if the build, the recreate or the health check fails. Data and `.env` are never touched.
- 14 new tests (`backend/tests/test_self_update_script.py`) run the script against a throw-away git origin and a fake `docker`
  (no network, no Docker socket); they pin the check switch wiring too.

## 0.49.0 — 2026-11-27
### Added — AI-free review runner and finding format (build/review split, part 1)
- **Review runner** (`backend/review_runner.py`, `backend/review_jobs.py`): a service inside the web app that runs the check
  commands of a handed-over commit. A short prepare container (no network, workspaces volume read-only) extracts exactly that
  commit with `git archive` into a fresh job volume, so git never runs inside the web container and untracked files never reach a
  check; every step is its own unprivileged container on the job volume (no credentials, no Docker access, network only if its
  target allows it). Steps run in order and all of them run, also after a red one.
- **Limits per target**, no total limit: `local` (1, no network) and `online` (1, network) by default, replaceable through
  `AIWERKSTATT_REVIEW_TARGETS` (limit, network, cpus, memory, image). Rework rounds start before first rounds.
- **Green cache** per project, commit, command, target and image for 7 days (`AIWERKSTATT_REVIEW_CACHE_DAYS`); a job whose steps
  are all green from the cache needs no container. Red is never cached.
- **Emergency stop per step**: no output for 45 minutes or longer than 6 hours ends the step red with the reason; steps that were
  running during a restart wait again and the source is prepared anew.
- **Job phases** `waiting_runner`, `running`, `waiting_review`, `in_review`, `green`, `rework`, `escalated`, `cancelled`; one job
  per task and commit, a new commit is the next round and supersedes an older open job.
- **Finding format** (`review-finding/1`): decision green or rework, findings with file, line, photo, expected, measured and
  severity (critical, high, medium, low); rework needs a finding, green with a red step needs a reason.
- **Switch** `off` (default) / `probe` (at most `probe_max` open jobs) / `on`: `AIWERKSTATT_REVIEW_MODE` as default, admins switch it
  with `POST /api/review/runner/mode` (logged), emergency stop file `data/review/OFF`.
- **API** for signed-in admins and coordinator tokens: hand-off `POST /api/review/jobs`, status `GET /api/review/runner`, jobs,
  step logs, cancel, finding. Part 2 (reviewer slots, rework back to the same builder session, flow API) follows.
- Docs: `docs/review-runner.md`, security section, parity inventory; 39 new tests (`backend/tests/test_review_runner.py`).

## 0.48.1 — 2026-11-26
### Added
- `THIRD-PARTY-NOTICES.md` with the Python packages of the backend, the production JavaScript packages of the frontend,
  the images' base software and the provider command-line tools, generated by `scripts/drittlizenzen.py` and checked by
  `backend/tests/test_third_party_notices.py`; the web image carries it together with `LICENSE`.
- `AIWERKSTATT_UPDATE_CHECK=off` switches the automatic update check off (no request to GitHub when an admin opens the
  page); the "Check for updates" button still asks on click. Passed through by `docker-compose.yml`.
- README: a "Network connections" section listing every outbound connection, and a trademark notice.

## 0.48.0 — 2026-11-26
### Added — priority in the task queue (urgent, next, up/down, drag)
- **One rule** (`backend/queue_priority.py`) decides which waiting order gets the next free slot; the orchestrator and the
  "Agents at work" overview both sort with it. Without any priority nothing changes: strictly first come, first served by task
  id. Urgent stands before normal (first come, first served inside the class); next / up / down / to the end / to position n move an
  order only inside its own class; at the edge nothing happens. An order with several waiting parts (the order plus follow-ups of the
  same thread) moves as one block. A running order is never touched, and entries of orders that no longer wait are dropped.
- **API** (admins only): `POST /api/queue/<thread id>/priority` with `{"action": "urgent|normal|front|up|down|end|position",
  "position": n}`; 409 when the order does not wait, 400 for a bad action or position. Every change is logged as one JSON line
  (`data/queue-priority.jsonl`: who, when, what); state in `data/queue-priority.json` (a broken file means plain first come, first served).
  `GET /api/pool` gains the additive field `queue` (one row per waiting order in start order) and `thread_id` in `waiting_list`;
  the waiting list is now in start order.
- **Overview:** new "Queue" list with the start order, buttons of at least 44 px (⚡ urgent/normal, ⏫ next, ▲, ▼) and drag and drop
  on a desktop (inside the own class); on a phone the buttons are the way.
- Tests: `backend/tests/test_queue_priority.py` (15 tests: rule, blocks, edges, start order of the orchestrator, API and rights).
  Docs: `docs/queue-priority.md`, `docs/parity-inventory.md`.

## 0.47.0 — 2026-11-25
### Added — project plans: a dependency on an entry of another plan (`<plan>:<project>/<ID>`)
- `depends_on` accepts `<plan>:<project>/<ID>`. Saving the plan checks only the form (a plan prefix naming the plan itself is
  refused); the state of the other entry is read at run time (`state_key`), so the task waits until it is finished and its
  filing text and the "waiting on predecessor" block list it. The simulation and the timeline treat it as met from outside.
- Tests: `scripts/chain/test_projectplan.py` (class `ForeignPlan`). Docs: `docs/chain.md`.

## 0.46.0 — 2026-11-23
### Added — wave 2 of the private control plane, bundled: queue classes for the test runner, early warning "the plans run dry"
- **Queue classes (`scripts/test-runner/remote_test.py`):** a waiting run is class `release` (`--queue-class release` or
  `AIWERKSTATT_TEST_RUNNER_CLASS=release`, set by release gates) or `task` (probe runs, default). Waiting `release` runs go before
  waiting `task` runs, first come, first served inside a class. A `task` run that has waited longer than 45 minutes
  (`AIWERKSTATT_TEST_RUNNER_QUEUE_AGE_S`) ranks with the releases by arrival, so a stream of releases never starves it. A run that
  already holds a slot is never displaced; no deadline, nothing is aborted. The collector shows the class per waiting run
  (`queue.waiting[].class`, additive). Older clients without a class count as `task`. Why: waiting for the test machine dominated the
  time of a release gate, while probe runs of working tasks sat in front of it.
- **Early warning (`scripts/chain/projectplan.py`):** `runway` = remaining hours of all approved, not paused plans x pace factor
  (`AIWERKSTATT_PLAN_PACE_FACTOR`) divided by the switched-on slots. Below 6 hours exactly one event (log entry `runway_warning` and an
  optional notification command `AIWERKSTATT_PLAN_NOTIFY`, text via stdin); armed again only above 9 hours. New status field `runway`
  (additive) and a status line. Why: idle slots appear quietly when the last planned tasks are filed.
- Not ported, with the reason in `docs/parity-inventory.md`: wish list status from the claim book, browser-test environment tool, load
  fingerprint, reply draft for finished issue cases (all tied to private services or host tooling) and the delivery way for small
  services (every repo here goes through the release train or has no release target).
- Tests: `scripts/test-runner/test_remote_test.py` (queue order, aging, class in the summary, setting), `scripts/chain/test_projectplan.py`
  (class `Runway`, 5 tests). Docs: `docs/test-runner.md`, `docs/chain.md`, `docs/parity-inventory.md`.

## 0.45.0 — 2026-11-22
### Fixed — project plan chain: ready tasks were silently held back by the daily brake
- The daily brake compared the number of tasks filed today across ALL plans with the limit of a single plan and stopped that plan
  for the rest of the day - a plan with top priority filed nothing while plans with a lower priority carried on, and the status
  only said "will be queued shortly". The brake is removed (`per_day` stays an accepted plan field without effect, in line
  with 0.43.0: no hidden brakes, everything goes through the queue). What still holds a task back is a real dependency, the
  track rule, the release way, pause and the kill switches - each with its reason in the status.
- Tests in `scripts/chain/test_projectplan.py` (no daily brake, held task by track rule); docs/chain.md.

## 0.44.0 — 2026-11-22
### Added — stall guard: hung runs are detected on several axes and healed; remaining time "overdue since ..."
- **Why:** an agent can wait in a polling loop (`ps | grep <gate>; sleep 30`) on a process that belongs to another run. No output,
  no CPU, no growing log - yet the output-silence watchdog never fires because the loop keeps starting new tool calls. The slot
  stayed busy for hours although the work was long done, and the remaining time sat on "~3 min" the whole time.
- **Measuring (`agent-runner/stall_guard.py`, new, on by default, `WK_STALL_GUARD=0` turns it off; the I/O axis counts only a
  process's own I/O per thread, never the inherited I/O of reaped children - a `ps` polling loop stays quiet):** activity on six axes instead of "last agent
  output" - output (API replies, tool results), CPU and I/O of the tool processes under the agent (the provider CLI itself is
  excluded), growing files named on tool command lines or written by background tasks, git activity in the working directory, and
  gate progress (`aiwerkstatt-progress/1` files of this run with a fresh heartbeat). A polling loop is silence; a long gate run with
  progress is never a stall. Provider-neutral: it only looks at the process tree.
- **Stages (`agent-runner/session.py`, thresholds `WK_STALL_GUARD_STAGES`, default 900,1500,2400 s of silence on ALL axes, tick 60 s):**
  1 nudge the agent; 2 end the hung tool processes and ask it to check the state and continue; 3 end the run cleanly and report
  `hung` (event type `hung`, no `failed` event, no retry request - the normal self-healing retry does not fire a second time).
  Every stage and every healing is visible in the task history. Release, gate and deploy scripts (recognized by program or script
  name, never by a word inside a shell line) and their whole tool subtree are never ended; while one runs, stage 3 waits. With the
  guard on, the plain output-silence watchdog is only a backstop and never ends a run the guard sees activity on.
- **Re-queue at the front (`backend/engine.py`, `requeue_hung`):** a `hung` event puts the task back under the same task id (the queue is
  FIFO by id, so it sorts in front of everything newer) with a short context hint (last action, branch, last commit, uncommitted
  files). First hang: the same session continues; second: a fresh session with the original request plus context; after
  `AIWERKSTATT_STALL_GUARD_MAX` (default 2) hangs the old path takes over (self-healing retry with its growing pause). Attempts are not
  counted for a stall-guard re-queue.
- **Remaining time (`backend/eta.py`, `overdue_s` / `overdue_text`):** far over its estimate, a task shows "overdue since HH:MM" instead of
  a frozen figure - experience rule: runtime > max(1.5 x experience, +15 min); step rule: all steps done and unchanged for > 15 min, or
  the current step stands longer than max(3 x the task's pace, 30 min); a running gate never. The runner keeps `todo.stand_since`;
  the pool overview gets the additive fields `eta_overdue_since` and `stall_guard` per run (stage, quiet time, active axes); the task
  figure now also uses the todo counter. UI: amber remaining time when overdue, one line for the guard state, `hung` event bubble.
- Config: `WK_STALL_GUARD`, `WK_STALL_GUARD_STAGES`, `AIWERKSTATT_STALL_GUARD_MAX` (compose + `.env.example`); optional
  `AIW_STALL_GUARD_PROGRESS_DIR` for the gate axis (defaults to `AIWERKSTATT_PROGRESS_DIR`).
- Tests: `backend/tests/test_stall_guard.py` (15: detection, axes, state machine, real process trees), `test_session_stall_guard.py` (7: fake agent -
  hanging tool healed in stage 1/2, still hanging ends in stage 3 without `failed`, long gate with progress and growing log never a
  stall, protected step never ended, off by default, old watchdog without the guard), `test_stall_guard_engine.py` (14: front re-queue,
  second hang fresh session, hand-over, no double retry, overdue rules and pool fields). Docs: `docs/stall-guard.md`, parity inventory.

## 0.43.0 — 2026-11-22
### Changed — multi-project plans queue everything
- `scripts/chain/projectplan.py`: every ready task (dependencies done) is filed at once and waits in the normal queue. The total
  ceiling, the per-project ceiling and the "only when nothing foreign waits and a slot is free" rule are gone; `limits.total`,
  `limits.per_project` and `limits.priority` stay valid in old plans without effect. Kept: kill switches, pause, one running task
  per track, the release way of a repository, the daily emergency brake. The dry-run simulation no longer applies a per-project cap.
- Plan priority: optional plan field `plan_priority` (1-9, 1 = first, default 5, validated), override command
  `projectplan.py plan-priority <plan> <n>`. Plans are filed in that order. There is no queue interface that reorders an already
  filed task here, so priority only decides the filing order; a filed task is never moved afterwards.
- Status (additive): `plan_priority` per plan, block `waiting_on_predecessor` (unfiled tasks with open dependencies or the reason they
  are held; keys and titles only), per-task `waiting_on`; block `total` now reports `applies: false`.
- Tests rewritten for the new behaviour (`Brakes`, `Priority`, simulation) and extended; docs/chain.md updated.

## 0.42.0 — 2026-11-22
### Added — app feedback intake
- Service token profile `app`: bound to one project and one instance (`service_token.py create <name> --profile app --project <p> --instance <i>`;
  without both the token is never valid). It can only submit a wish and read the state of its own instance's wishes.
- Routes `POST /api/app-feedback/<project>/wishes` (text up to 2000 characters, optional context, optional png/jpeg/webp image up to 1.5 MB with
  magic-byte check), `GET …/wishes`, `GET …/wishes/<id>`. Only from allowed networks (socket address, `AIWERKSTATT_APP_FEEDBACK_NETS`, default
  tailnet + Docker + loopback), 10 submissions per hour per token (`AIWERKSTATT_APP_FEEDBACK_RATE`), request size cap.
- Per-project mode (`AIWERKSTATT_APP_FEEDBACK_MODES`, default `collect`): `auto` turns a clean wish into one restricted task (text fenced as
  untrusted); a deterministic screen (injection phrases, threats, secrets requests, over 1200 characters) holds the wish for review instead.
  The same wish is never stored or turned into a task twice.
- Admin or coordinator token: list pending wishes, release one into a task, close it as `done` (needs a version) or `declined` (needs a short
  answer; links, addresses and paths are stripped). State `in_progress` once the task has started.
- `docs/app-feedback.md`, parity inventory row, tests `backend/tests/test_app_feedback.py`.

## 0.41.0 — 2026-11-21
### Added — release check (published release completeness)
- `scripts/release-check/release_check.py`: after each release, checks that the published release contains every deliverable the
  project declares in `deliverables.json` (format `deliverables/1`): assets present and non-empty, `.sig` partners, checksum file
  entries equal to the GitHub asset digest, no file with a foreign version, updater manifest (version, platform URLs, signature
  equals `.sig`), minisign signatures verified cryptographically (optional `cryptography`), container image tags (`:<version>`,
  `:latest`, signature / SBOM through the OCI referrers tag scheme, any registry with the anonymous bearer-token flow), version
  files at a ref, release notes, the latest-release marker and a download page probe.
- Gaps inside a grace period or while CI of the tag runs are waiting; every gap must persist 20 minutes before healing (repository
  command, re-run failed CI runs, promote workflow, never promoting back when a newer version is in flight) or red. On red an
  optional operator hook (`on_red`) runs once per project and version with a JSON report. Output format `release-check/1`, last
  line `RELEASE-CHECK: green|waiting|gaps`, exit 0/1/2; a `STOP` file turns healing and the hook off.
- Commands `check`, `status`, `history`, `assign`, `trigger`, `run-triggers`; example declaration, example systemd units,
  `docs/release-check.md`. Tests: `scripts/release-check/test_release_check.py` (CI job `backend`).

## 0.40.1 — 2026-11-21
### Fixed — test runner: unique probe container names
- Two runs that started in the same second (for example two overflow chunks of one gate on two slots) got the same
  container name `probe-<repo>-<time>`; the second failed with docker rc 125. The name now ends with the tail of the run id
  (`probe-<repo>-<time>-<id>`). Test: `ProbeName` in `scripts/test-runner/test_remote_test.py`.

## 0.40.0 — 2026-11-21
### Added — parity inventory and CPU cap per agent run
- `docs/parity-inventory.md`: table of what the private control plane has, what is mirrored here, what is unnecessary by
  design, what is a real gap (queue priority) and what stays private on purpose.
- `AIWERKSTATT_RUN_CPUS` (cores, e.g. `1.5`): optional CPU cap for every agent container; empty or 0 = no cap (unchanged).
  Test: `backend/tests/test_run_cpus.py`.

## 0.39.1 — 2026-11-21
### Docs
- All 15 README screenshots re-rendered against the current UI (v0.39.x) with neutral demo data: the **Agents at work**
  strip now shows the slot switch, remaining time per run, waiting-order start and test runner line. Leak gate green.

## 0.39.0 — 2026-11-21
### Added — security gate (dependencies + secrets in history)
- `scripts/security-gate/security_gate.py`: Python (`pip-audit`), Node (`npm audit`) and Rust (`cargo audit`, if installed)
  dependency audit with critical/high = red, plus a secret scan over the **whole git history** using the block rules of
  `backend/scrub/scan.py` (no second pattern set; findings masked + fingerprint).
- Exceptions in `security-exceptions.json` need a reason and an expiry date (max 366 days); an invalid list is red, an expired one no longer covers.
- Offline-capable through a content-keyed result cache; no result and no network = red (fail closed). One core, `nice -n 19`.
- CI: new job `security-gate` (full-history checkout, tests, gate, JSON artifact). Docs: `docs/security-gate.md`; tests: `scripts/security-gate`.

## 0.38.0 — 2026-11-21
### Added — plans never leave slots empty (multi-project plans)
- The total brake counts only tasks that really hold a slot (`running`); `question`, `waiting_release`, finished and stopped
  tasks never do. The ceiling is 5; without a `total` in the plan the effective total is the number of active slots
  (`slots_total` in the load file, default 5) minus 1 reserve that only applies while an urgent foreign task waits.
  An explicit `total` stays a plain cap.
- Refill hook: `projectplan.py check` is meant to run the moment a task ends, plus a 2-3 minute fallback (documented in
  `docs/chain.md`).
- Status (additive): `total` (effective, occupying) and `idle` (minutes with a free slot and ready tasks that nothing filed,
  today/yesterday, unwanted share, reasons).
- Tests in `scripts/chain/test_projectplan.py` (default total 5, reserve only with an urgent task, only running tasks count,
  idle minutes).

## 0.37.0 — 2026-11-21
### Added — roll out and measure after every release (multi-project plans)
- Plan tasks with a release target now carry the mandatory steps "roll out to all running instances, measure the live version"
  and must end with a result line `LIVE: <instance>=<version> ...`. Project/task field `live`: `kind` `rollout` (default) |
  `none` (no running instance) | `workstation` (main workstation only), `instances`, `how`.
- The plan checks the last `LIVE:` line when the task finishes (or after publication when `RELEASE STATE: waiting` was
  reported). A missing line, a missing instance or an older version posts a follow-up to the task (at most 2), then the task is
  held (`live: held`) in the status. Older state without the marker is untouched.
- `status.json` (additive): `tasks[].live`, `live.not_live`. Tests in `test_projectplan.py` (class `LiveCheck`), docs in `docs/chain.md`.

## 0.36.1 — 2026-11-21
### Docs — credit limit of plan chains
- The private counterpart gained a switchable credit guard and a card/endpoint/CLI to set its floor. The public task chain has
  no credit or quota logic, so there is nothing to port; `docs/chain.md` now says so and shows how to build a floor with
  `pause` / `resume`. No code change.

## 0.36.0 — 2026-11-21
### Changed — branch check without false alarms (`scripts/branch-check/branch_check.py`)
- A branch the final answer plans for a collective release train ("train 1.2.0", found in `--text` or given with `--train`) is
  `unclear` instead of `not_pushed` while it is on a remote and the answer is younger than `--train-grace-hours` (default 48);
  afterwards the finding returns. A branch that exists only locally stays `not_pushed` always.
- New `--running`: a task that is working again (follow-up, retry) is answered `unclear`; report it only after it ended.
- Tests in `scripts/branch-check/test_branch_check.py` (+5), docs in `docs/branch-check.md`.

## 0.35.0 — 2026-11-21
### Added — multi-project plans (`scripts/chain/projectplan.py`)
- New tool next to the task chain: plans of format `projectplan/2` span several projects. Every project has its own tasks and
  tracks, tasks can depend on tasks of other projects (`<project>/<ID>`), every task has a release target (`none | train | own`)
  and every project can carry a `history` for a timeline. Same API and same `chain` token as `chain.py`; the plain chain is unchanged.
- **Approval is mandatory**: a draft never runs by itself (`approve <name>` validates, freezes the plan with SHA-256, author and time).
- **Brakes** (a plan can only lower them): 4 open tasks in total (default 3), 2 per project (default 1), 1 per track, 60 per day
  (default 30). **Priority**: a task is filed only if nothing foreign waits in the queue and a slot is free (queue state from a file,
  unknown = nothing is filed); `"priority": "queue"` switches that off.
- **Release rules**: no new task for a repository while its release backlog is `stale`/`critical` or its train is red (except
  `release_fix`); one release way per repository.
- **Completion detection without result files** (question, stuck, stopped, failed, "waiting for release" until the release state
  shows the version), status file `projectplan-status/1`, dry-run simulation, kill switches, per-plan pause.
- A configurable list of excluded projects is refused in plans and by the API.
- API: the `chain` token may additionally file into the projects listed in `AIWERKSTATT_CHAIN_PLAN_PROJECTS` with the title prefix
  `AIWERKSTATT_CHAIN_PLAN_PREFIX`; `AIWERKSTATT_CHAIN_PLAN_EXCLUDED` projects are never reachable. Everything else about the profile
  is unchanged (standard models, no attachments, own tasks only, rate limit, review gate).
- Docs: `docs/chain.md` ("Multi-project plans"), `docs/security.md`; example `scripts/chain/example-projectplan.json`.
- Tests: `scripts/chain/test_projectplan.py` (format, approval, brakes, priority, release rules, detection, status, command line),
  `backend/tests/test_chain_plan_token.py` (allowed target and every refusal).

## 0.34.0 — 2026-11-20
### Added — switch the worker pool down: "only N of M slots active"
- New runtime setting **active worker slots** (0 to `AIWERKSTATT_MAX_PARALLEL_RUNS`). The pool only starts a run while the
  number of live runs is below the active count; this is checked in the one place that already guarded the pool size.
  **0 = nothing starts, every order waits in the queue.** Runs that are already working are never aborted: they finish, the
  slot then stays empty. If the setting is missing the pool behaves exactly as before (all slots active); an unlimited pool
  (`AIWERKSTATT_MAX_PARALLEL_RUNS=0`) is not affected.
- Stored in `<data>/pool-slots.json` (atomic write, survives restarts); each change appends one line (who, when, before,
  after) to `<data>/pool-slots.jsonl` (`backend/pool_slots.py`).
- API (admins only, the single write path): `GET /api/pool/slots`, `POST /api/pool/slots` with `{"active": N}`; invalid
  values give 400.
- `GET /api/pool` gains the additive fields `active`, `configurable` and `waiting_reason` ("waiting because only N of M slots
  are active"). The start estimate of waiting orders counts only active slots; with 0 active slots there is no estimate and
  the text reads "starts once a slot is switched on".
- UI: the "Agents at work" card shows "N of M slots active" with quick-pick buttons 0..M (44 px touch targets, wraps on
  phones), switched-off slots are dimmed, and the queue shows the waiting reason.
- Not ported: "stop the running run right now and continue it later at the front of the queue". It would need a clean pause
  of a live container plus a resume of the same session in a fresh slot, which the pool cannot guarantee for every provider;
  so slots are only switched off after the current run.
- Tests: `backend/tests/test_pool_slots.py` (missing = max, 0 starts nothing, lowering aborts nothing, restart keeps the value,
  admin only, estimate with active slots).

## 0.33.0 — 2026-11-20
### Fixed — remote test runner keeps one cache image per dependency state (`scripts/test-runner/remote_test_receiver.py`)
- Before, the receiver kept a single `rtr-cache/<profile>:last` image. A run of another branch with different requirements
  replaced it, and the next build of the first branch rebuilt every dependency layer (system packages, browsers) — slow, and with
  the image environment from 0.32.0 it also counted as a new environment, which forces a full run.
- Now each state of `Dockerfile`, `requirements*.txt` and `.dockerignore` gets its own tag `rtr-cache/<profile>:<stamp>`; the 3 most
  recently used stay (`cache-use.json`, `RTR_CACHE_KEEP`), the old `last` tag is dropped on the first clean-up. Test `CachePerState`.

## 0.32.0 — 2026-11-20
### Added — test runner: image environment, full-run rule, variants, work tree runs (`scripts/test-runner/`)
- **Image environment in the result store** (`result_store.py` 1.1.0): every result carries the image id and a fingerprint of the
  image environment (base image + dependency layers before the source code). A green result from a known, different
  environment is never reused; `foreign_env()` finds such results after the run, when the fingerprint is known. Older stores are
  migrated in place; results without a fingerprint behave as before.
- **Full-run rule**: at least one full green run per minor version and per image environment (`full_run_reason`,
  `record_full_run`, `plan(..., everything=True)`, CLI `full-runs` and `backfill-full-runs`). Why: reusing green results is only
  safe if a complete run has proven the suite in the environment that is about to be released.
- **Variants**: results of a sibling environment that differs only by an environment variable count too; per test the newest
  result wins (red stays red), except for test files that read the variable (`variant_exclusions` via `git grep`; a name
  used in application code or helpers means nothing is taken over).
- **Receiver**: after every build it reports the image identity (control line `image`, field `fp_type`, also in the end
  record), never failing a run if it cannot be determined. New read-only subcommand `images` (identity of the base test images
  without code) and the optional mode key `targets_required` for modes that must be given explicit test targets.
- **Client** (`remote_test.py`): `--worktree` (work tree with uncommitted changes through a throw-away commit from a private
  index; real index, branches and stash stay untouched), `--meta FILE` (result of the run as JSON including the image
  identity), `--images`, and `--only-needed` now stores the identity with every result, reruns results of another image
  environment, applies the full-run rule and accepts `--variant`.
- Tests for all of it (real git in throw-away repositories, stand-ins for docker and ssh), `docs/test-runner.md` sections
  "Image environment and full-run rule", "Variants" and "Work tree, meta file and image identity".

## 0.31.0 — 2026-11-20
### Added — branch check: is the work of a "waiting for the release" task really on main? (`scripts/branch-check/`)
- **`branch_check.py`** (standard library only, read-only): given a clone and the branches/commits a task named in its final
  answer (`--branch`, `--commit`, or `--text FILE|-` to extract them), it says where the work is: `in_tag` (on main and in the
  newest `v*` tag), `on_main` (on main, in a release-train branch `origin/*train*` / `origin/release/*`, or the same patch on
  main under another SHA), `not_pushed` (only local, or only on an unrelated remote branch) or `unclear`. Without a branch the
  newest resolvable commit counts, so squashed work-in-progress commits do not matter. Exit code 0 in tag/on main, 3 not pushed,
  2 unclear or error; `--json` for tools. It never merges, pushes or deletes.
- Why: a task whose work only lives on a local branch that nobody pushed kept reading "built, waiting for the release" for days,
  and a later release did not contain it. Wire it into the chain or a task rule: a task that waits for a release must name its
  branch and commit, and the check must find them on main.
- Tests `scripts/branch-check/test_branch_check.py` (real git in throw-away repositories), CI step, `docs/branch-check.md`.

## 0.30.0 — 2026-11-20
### Added — result store "green stays green" (`scripts/test-runner/`)
- **`result_store.py`**: a per-test result store (SQLite, standard library only). Results are keyed by project, environment and
  test id and carry commit, outcome, duration, run id and attempt kind. A green result is reused when nothing it depends on
  changed: same commit; test-side-only changes (except changed test files and importers of a changed helper; `conftest.py`
  never invalidates others); app-side changes rerun the affected test files via a pluggable `--selector` command (prints
  test files or `FULL`) or, by default, transitive Python imports (non-Python app files rerun everything). Results older than 7
  days, red, aborted and never-run tests always run. Every result is committed at once, so an aborted run resumes with
  `--deselect`. Flaky tests (red, then green in a serial retry) are stored green plus a row in the `flaky` table. Includes the
  JUnit and `pytest -v` parsers, target collapsing, a nightly `report` and a CLI (`ingest`, `plan`, `status`, `flaky`, `report`).
- **`remote_test.py --only-needed`** (opt-in, default off): for a full-suite request, runs only the needed targets, records
  streamed results, retries red tests serially up to twice and prints a summary with reused and new counts.
- Tests: `scripts/test-runner/test_result_store.py` and new cases in `test_remote_test.py`. Docs: `docs/test-runner.md`.

## 0.29.0 — 2026-11-20
### Added — reading proof (opt-in)
- **Reading list + proof line.** With `AIW_READING_PROOF=1` (default off - nothing changes for existing installations) the first
  message of a new run starts with a "Reading duty" section: the master document(s) of the project (`find_docs`), the best
  matching memory topic index (`find_index`) and up to four memory notes that match key words of the order title (a file name hit
  counts 3, a hit in the file head 1, weighted by rarity; words found in more than 30 % of the notes do not count). The agent has to
  end its result with a line `READ: <file1>, <file2>, ...`. New: `reading_list()` in `backend/context_pack.py`.
- **Exception "light".** Release-train fixes and test orders (title starts with "release train" or "test:", mentions a red gate,
  "tests only") only have to read the project's master document - no index, no memory pass; the proof line stays required.
- **A missing proof keeps the task open, once.** `agent-runner/session.py` checks the reply of the task that started the run
  (parser and check in the new `agent-runner/reading_proof.py`). A line is valid when it names at least one listed place (file
  name without `.md`, spelling aside); without listed places any line with content counts, also `READ: none - <reason>`; the
  template `<file1>` does not. If it is missing the task stays open, a progress event says so and ONE follow-up ("Reading proof
  missing: read first, then confirm.", plus the listed places) goes into the same session (`AIW_READING_MAX_NUDGES`, default 1).
  After that the reply goes out in every case: no abort, no loop, nothing discarded. The session result gets `reading`
  (`required`, `entries`, `valid`, `nudges`, `missing`).
- **Wiring.** The orchestrator hands `AIW_READING_PROOF`, `AIW_READING_STEMS` and `AIW_READING_PATHS` (JSON lists) and
  `AIW_READING_MAX_NUDGES` to the runner of a new run and stores the list as `reading-list-<thread>.json` in the events volume.
  Follow-ups of an existing thread do not repeat the duty.
- Tests: `backend/tests/test_reading_proof.py`. Docs: README ("Knowledge folder and memory folder"); `.env.example` and
  `docker-compose.yml` list the new settings.

## 0.28.0 — 2026-11-19
### Added — notes between parallel tasks (token profile `peer`)
- **New token profile `peer`** (`service_token.py create <name> --profile peer`): its only route is
  `POST /api/threads/<id>/peer-note` with `{"from": <own thread id>, "text": "<1-4000 chars>"}`. Allowed only between two
  different **open** tasks (queued, running, retrying or waiting); a restricted (review-gated) receiver answers 409, so a
  note cannot slip past the review gate. The text is delivered as a follow-up prefixed with `↳ from #<id>:`. No stopping, no
  queue priority, no task creation, no attachments; every other route answers 401 for this profile.
- **Limits and trail:** own hourly limit `AIWERKSTATT_PEER_RATE` (default 30; 0 or junk falls back to 30), kill switch and
  audit log like every token, plus an append-only `<data>/peer-notes.jsonl` (sender, receiver, size; never the text).
- Tests: `backend/tests/test_peer_note.py`. Docs: README and `docs/security.md`.

## 0.27.0 — 2026-11-18
### Added — stop with a reason for the coordinator, and the plan survives a resume
- **Stop with a reason** (`POST /api/coordinator/threads/<id>/stop`): body `{"reason": "<4-500 chars, required>",
  "replacement": <thread id, optional>}`. Only for the trusted coordinator token or a signed-in admin; every other token
  profile (restricted, reporter, chain) gets 401, a signed-in non-admin 403. A missing or out-of-range reason answers 400,
  an unknown thread or replacement 404. The effect is the same as the normal stop (queued, running and retrying tasks are
  cancelled), and the thread gets the note "stopped by the coordinator: <reason> (continued in #<replacement>)". Each stop is
  also appended to `<data>/coordinator-stops.jsonl` (append-only) and, like every token call, to the audit log. The plain
  `POST /api/threads/<id>/stop` stays sign-in only (a token still gets 401 there).
- **The plan survives a resume** (`agent-runner/session.py`): on every change of the agent's todo list (TaskCreate /
  TaskUpdate / TodoWrite) the list is saved next to the status file together with the session id. A resumed run shows it at
  once in the status file (`todo`, flagged `carried_over: true` so the UI can label it "last plan") and continues the task list
  only when it resumes the same session (otherwise the CLI numbers its tasks from 1 again). A real reply discards it, a plan
  older than 7 days is ignored. The resume prompts now ask the agent to update its todo list as the first action.

## 0.26.0 — 2026-11-18
### Added — release train: a check result is valid for exactly one commit, and "built but not published" is visible
- **The tag goes on the checked commit** (`scripts/chain/chain.py`): the release request to the broker now carries `commit`
  (the full 40-character SHA of `origin/<branch>` that the gate log was verified against). A broker tags exactly that
  commit, never whatever the branch has moved to in the meantime; several single gates racing against a moving branch can
  no longer all go stale. A short or unreadable commit is refused (fail closed). The GitHub release path of the app does
  the same: `publish.release_payload()` / `release_project(..., commit)` set `target_commitish` to a full SHA, and
  `POST .../release` accepts an optional `commit`.
- **Gate result bound to the commit, not to a clock**: the age ceiling of a gate log rises from 48 hours to 7 days
  (`release.max_age_hours` can still only lower it). The binding is the commit comparison, which already refused a log
  whose commit is no longer on the branch.
- **Release stand** (`chain.py stand [--json]`, also part of `check` and of `status.json` as `release_stand`): compares
  the version on `origin/<branch>` (and entries under an `Unreleased` changelog heading) with the newest `vX.Y.Z` tag of
  the clone. Levels `ok`, `open`, `stale` (unpublished for 2 h, hint to file the release), `critical` (6 h, exactly one
  alert in the status that clears itself when published) and `unknown` (an unreadable clone is never shown as "ok"). The
  clock restarts whenever a new tag appears. New optional `release` keys: `changelog_file`, `stale_after_h`,
  `alert_after_h`.
- **`waiting_for_release`**: a release task whose gate is green but whose release is not published yet shows this state in
  `status` instead of `done`; it counts as finished only when tag, release and image are measured.
- **Acceptance before an announcement** (`chain.py proof <version> <file> <pattern>`): exit 0 only when the evidence is in
  the PUBLISHED state (the tag `v<version>`), not just on the branch; "fixed in" replies should be gated on it.
- **Other tasks of a release plan** are told to run no release gate of their own, not to bump the version and to put
  changelog entries under `Unreleased`; the release task assigns the version.
- Tests: `scripts/chain/test_chain.py` (classes `ReleaseStand`, `ReleaseStandGit` against a real git clone: levels,
  restarting clock, alert cleanup, unreadable clone, changelog parser, threshold validation, `waiting_for_release`,
  100-hour-old log accepted for the same commit and refused after the branch moved, short commit refused, prompt, proof
  incl. path/pattern/version validation, request carries the commit), `backend/tests/test_release_commit.py`
  (release payload pinned to a full SHA, short or odd values refused).

## 0.25.0 — 2026-11-17
### Added — remaining time per run and per task: "done in ~X min / ~X h / ~X days"
- **`backend/eta.py`**: writer `Run` (progress file per run in `AIWERKSTATT_PROGRESS_DIR`, default
  `~/.local/state/aiwerkstatt/progress`; phases with status, tests done/total, heartbeat every minute with a load sample;
  at the end one line of measured phase durations into `history-<user>.jsonl`; every error is swallowed, without write
  permission the writer is silent) and reader (`estimate()`, `task_eta()`, `start_times()`, `duration_text()`).
- Estimate = rest of the current phase (test progress x measured rate, else moving median of the last 10 runs minus
  elapsed; a writer that knows the duration itself, e.g. the queue wait, takes precedence) + median of the remaining phases
  (repeat phases weighted by how often they ran) x load factor (clamped 0.75-1.6). Range from the 20/80 % quantiles.
  Without history: "unknown (first run of this kind)"; with default durations from the writer: reliability "rough".
  A run without heartbeat for 15 min counts as gone. Format "~12 min", "~2 h 10 min", "~1 day 4 h", from 48 h "~3 days".
- Whole task: running run + remaining steps, else the median of finished tasks. Waiting tasks: FIFO onto the slots that
  free up first.
- **Remote test runner** (`scripts/test-runner/remote_test.py`) writes progress (queue with the expected wait, then test);
  its own file only without a parent run (`AIWERKSTATT_PROGRESS_PARENT`); a missing module or an unwritable folder changes
  nothing. `AIWERKSTATT_PROGRESS_THREAD` links a run to its task thread.
- **`GET /api/pool`** (additive, existing fields unchanged, errors never break the view): per busy slot `eta_s`, `eta_text`,
  `eta_spanne`, `phase`, `run`, `eta_line`; `waiting_list` with `start_in_s` and `start_text` per waiting order; `eta_runs`.
- **"Agents at work" card**: remaining time in bold per slot, `phase - phase i/n - tests - then ...`, slim progress bar
  (estimated share paler), "starts in ~X" per waiting order; nothing extra when the fields are missing.
- Tests: `backend/tests/test_eta.py` (format, with/without history, load factor, test rate, repeat-phase frequency, task
  estimate, FIFO start, missing/broken files, vanished runs, writer without permission), `backend/tests/test_pool_snapshot.py`
  (new fields additive, broken progress never breaks the view), `scripts/test-runner/test_remote_test.py` (class `Progress`:
  queue then test, expected wait, parent run, unwritable folder, missing module).

## 0.24.0 — 2026-11-16
### Changed — no wait locks, queues instead: remote test runner and task chain
- **Remote test runner** (`scripts/test-runner/remote_test.py`): a free slot means the run starts at once, also when the
  runner is loaded (high CPU, load or pressure). Before, the client waited up to `--wait-max-min` as soon as CPU >= 70 %,
  load >= 3/4 of the cores or a test was running, even with a free slot. Throttling happens only on the test machine (low
  cgroup weight plus the CPU limit from `profiles.json`).
- Both slots taken -> **FIFO queue** on the client machine (`<STATUS_DIR>/queue/`, override `AIWERKSTATT_TEST_RUNNER_QUEUE`):
  one file per waiting run (arrival time, PID and process start time), message "queue position N, ahead of you: <run>,
  expected free in ~X min" (median of the own protocols). First come, first served; no deadline, no abort, no overtaking;
  orphaned entries clean themselves up. If the receiver still answers `busy`, the run keeps its position - exit 100 is no
  longer used for waiting time, only when the runner is really gone or broken (3 unanswered status requests while waiting).
- `--wait-max-min` is still accepted for old callers but has no effect. Protocol JSON: new fields `started`, `queue`.
- The collector writes `queue` {`length`, `waiting`} into `status.json`; `GET /api/pool` carries the count as
  `test_runner.queue_waiting` and the "Agents at work" card shows "N waiting in the queue".
- **Task chain** (`scripts/chain/chain.py`): the total ceiling ("2 running in total") is gone. Every ready task is created
  at once and waits in the normal FIFO queue of AIWerkstatt; queue and slots regulate the load. "One per track" stays (a
  dependency, not a load lock); `status` shows such a task as "waiting for the previous task in track X". A `"total"`
  entry in old plans is accepted without effect. Per-day ceiling, kill switch and gate rules are unchanged.
- Tests: `scripts/test-runner/test_remote_test.py` (class `Queue`: free slot at 97 % CPU starts at once, three runs wait
  without deadline and start strictly in order, `busy` despite a free status keeps the position, the receiver refuses a
  third run, orphans, estimate, collector), `scripts/chain/test_chain.py` (no total ceiling, one per track, status text),
  `backend/tests/test_test_runner_status.py` (queue count only, no run ids).

## 0.23.1 — 2026-11-16
### Fixed — an automatic background continuation never starts for a task that already has a final reply
- Hardening of the 0.23.0 self-healing: the session driver remembers which tasks already received their final reply (including the "stuck" reply) and drops a pending wait for such a task instead of feeding a continuation into the session. In the normal flow the case does not occur; it closes the path by which a finished task could be set back to running without a process.

## 0.23.0 — 2026-11-15
### Fixed — a turn that ends with open background work is not a finished task (self-healing)
- When the agent started a long job in the background (Bash `run_in_background`, the Monitor tool, a background subagent) and ended its turn with "I am waiting for the notification", the session driver took that result for the final reply: the task became `done`, the session closed after the idle timeout and killed the background job. Now the Claude provider reports the CLI's open background tasks as a neutral `background` event (full list from `background_tasks_changed`, fallback `task_started` / `task_updated` / `task_notification`), and the driver keeps the task open when a successful result arrives while background work is open, or (fallback) when a short reply (at most 1200 characters) only announces a wait (narrow pattern on its last 500 characters). A progress event "Waiting for a background run" carries the reply text; no reply is emitted. Other providers never emit the event and are unaffected.
- While waiting there is no stall watchdog and no idle close. The CLI wakes the agent itself when a background task ends; if nothing is open for `AIW_BG_EMPTY_S` (default 60) without a new turn, or the wait exceeds `AIW_BG_NUDGE_S` (default 900), the driver feeds an automatic continuation into the same session. At most `AIW_BG_MAX_CONTINUATIONS` (default 3) per task; if the agent still ends a turn with open work, the task ends with a reply starting "Stuck on a background run", the session result carries `stuck` and `continuations`, and nothing is requeued.
- The status file gains `background_open` and `background_wait` (since, count, continuations, max, reason, description). The backend adds the live state `waiting_background` (live vitals) and `background_wait` per run in the pool snapshot; the UI shows "waiting for background run" instead of finished or stuck.
- Agent rules: wait for long runs in the foreground with a timeout and a sleep loop; notifications from background Bash or Monitor after the turn ends are not reliable.
- Tests: `backend/tests/test_session_background.py` (fake CLI with the real stream events: unchanged reply, open task until the CLI wakes itself, one continuation, long run nudge, text fallback, three continuations then stuck without requeue, event parsing).

## 0.22.1 — 2026-11-15
### Changed — remote test runner: cache-friendly base image template
- `profiles.example.json` installs the pinned test tools before `requirements.txt`, and `docs/test-runner.md` explains the layer order: system packages and browsers depend only on the pins, so a changed requirements file rebuilds only the last layer (a browser install measured about an hour on a small second machine).

## 0.22.0 — 2026-11-15
### Added — remote test runner: a second test machine and its load in the admin overview
- New tool `scripts/test-runner/remote_test.py` (client, standard library only): packs one commit with `git archive`, sends it over a dedicated SSH key with a forced command to the receiver on a second machine, passes the test output through unchanged and returns the exit code of the test run. Throttle instead of abort: while the runner is busy (CPU, load, pressure or a test already running) the start waits up to N minutes (default 60) and then runs anyway; the receiver never accepts more than 2 runs at once. Exit 100 means runner unavailable, request refused or a fault of the runner itself, so the caller runs the tests locally. A dropped connection never aborts the run; the client fetches the result afterwards. Also `--status`, `--available` and `--collect [--once]` (collector: `status.json` plus one JSONL file per day, 14 days). Configuration only from a file or the environment (`AIWERKSTATT_TEST_RUNNER_CONFIG`), no defaults with hosts.
- New `scripts/test-runner/remote_test_receiver.py` (Python 3.8+, standard library only), the forced command: `status` (load, cores, pressure, free RAM, CPU, own runs, nothing about other services), `run <request>` and `result <id>`. Runs only for profiles and modes of an allow list in `profiles.json` (must belong to root or the runner user and not be writable by others; see `profiles.example.json`), with two build kinds: `repo` (the package's Dockerfile, like an update gate) and `base` (cached test image from a fixed Dockerfile template plus `requirements.txt` and pins). Request fields, arguments, environment variables and the uploaded archive are validated; containers run with `--rm --network none --cap-drop ALL --security-opt no-new-privileges --no-healthcheck`, a memory limit, a low CPU weight, a CPU limit (`--cpus` or `--cpuset-cpus`, chosen in `profiles.json`), a read-only root file system and a read-only source mount, no Docker socket. Emergency brake against hung containers, one protocol line per run with load and CPU samples and unhealthy containers before, during and after.
- New `scripts/test-runner/install.sh` (target, folder and source address from variables, no defaults with hosts; proves that the key cannot run an arbitrary command) and an example systemd unit for the collector.
- `GET /api/pool` (admins only) gets an optional field `test_runner` (load, cores, CPU, runs, `fresh` while the last sample is younger than 120 s, `stand`) when `AIWERKSTATT_TEST_RUNNER_STATUS` points to the collector's `status.json`; without it the field is absent. The Agents-at-work card shows one line, for example "Test runner: 37 % CPU · load 3.4 / 8 cores · 1 of 2 runs", with a "stale" chip when there is no fresh sample.
- Docs: `docs/test-runner.md`, README and `docs/security.md` ("Remote test runner"). Tests: 37 in `scripts/test-runner/test_remote_test.py` (stand-ins for ssh and docker, never a real one) and 5 in `backend/tests/test_test_runner_status.py`; CI runs and byte-compiles them.

## 0.21.0 — 2026-11-15
### Added — task chain: gate green = release
- New command `chain.py release --id <id> --gate-log <name>`: verifies a gate log (bare file name in the configured folder, regular file, no symlink, at most 2 MB and 48 hours old, `GATE: GREEN`, no line starting with `GATE: RED`, exactly one distinct `SUMMARY (version V, commit C, image I)` line, image equal to the published `<image>:V`, version and commit equal to `origin/<branch>` of the clone) and only then files an atomically written request in the drop box of a release broker. No double request, none when the version is already out, only for release tasks, fail closed. The chain never creates a tag; the broker does.
- New release kill switch `<root>/RELEASE_OFF`: releases rest (exit 3, state `held`), building continues; the hard `KILL` stops releases too.
- New command `chain.py verify [<version>]` (also run by `check`): measures tag, GitHub release (not a draft), image digest and `latest` read-only (with `GH_TOKEN`/`GITHUB_TOKEN` from the environment if set, otherwise anonymously; rate limits, network errors and 5xx count as unclear, never as missing, and an unclear answer never leads to a request); a refusal in the broker status file marks the release `failed` and raises an alert, as does a request without result after 3 hours or a `latest` that does not point to the new image.
- New plan fields: `release` (repo, image, queue dir, broker status file, gate log folder, clone, branch, version file, identity, slug, max age) and `extern_release` (external conditions that are releases resolve themselves once tag, release and image are provably out, checked at most every 10 minutes; `manual-done` stays as an emergency) and `human_reasons`.
- Steps from results are sorted: waiting for the main workstation only with a reason (signing keys, passkeys, real desktop browser), releases are done by the chain, notes and documentation go through the inbox, everything else is a coordinator decision. The status lists them separately (additive fields) and old state entries are sorted on loading. Results may carry `release`.
- Changed: the step "release by hand (the chain never releases)" is gone; with a `release` block it is a chain step resolved by the release, without one it goes to the coordinator.
- Docs: `docs/chain.md`. Tests: 26 new tests in `scripts/chain/test_chain.py` (fake broker, registry and clock, no network).

## 0.20.0 — 2026-11-15
### Added — `chain` service token profile and a task-chain tool
- New profile `chain` (`service_token.py create|register <name> --profile chain`) for an automatic task chain. It may only create a task, read a task and send a follow-up, and every create is checked: the project must be `AIWERKSTATT_CHAIN_PROJECT`, the title must start with `AIWERKSTATT_CHAIN_TITLE_PREFIX` (either one unset: always 403), the model must be `auto` or from the standard list (no special-purpose or legacy model), the effort must be a known step, and attachments are refused. Reading and follow-ups only on tasks this same token created (403 otherwise, also for unknown ids). No project access, no other route. AIWerkstatt has no per-task working folders, so there is no folder rule.
- Chain tasks are restricted tasks by default (review gate, snapshot, hold). The operator can switch the gate off for the chain with `AIWERKSTATT_CHAIN_REVIEW=off`; then they run like coordinator tasks.
- Own write rate limit `AIWERKSTATT_CHAIN_RATE` (default 6 per hour per token, never unlimited) answering 429 with `Retry-After`. Kill switch and audit log as for all tokens.
- New tool `scripts/chain/chain.py` (standard library only): reads a plan (tasks, tracks, dependencies, order, limits, external conditions) and after each finished task files the next one through the API. Checks the result file (known fields only), fixed ceilings of 4 per day, 1 per track and 2 in total (a plan can only lower them), kill-switch file, soft pause, atomic status file, three red results in a row block a task, optional tasks only after `approve`, human steps and external conditions confirmed with `manual-done`, self-healing for a timer (`check`: a task that finished without a result or stalled gets exactly one follow-up), and a `simulate` dry run of the whole plan. The token is read from a mode-0600 file, never from the command line.
- Docs: `docs/chain.md`, README (service tokens) and `docs/security.md` ("Task chain").
- Tests: `backend/tests/test_chain_token.py`, `scripts/chain/test_chain.py`; CI runs the chain tests.

## 0.19.0 — 2026-11-15
### Added — `reporter` service token profile for trusted reporters
- New profile `reporter` (`service_token.py create|register <name> --profile reporter`). It may only create a task, read a task and send a follow-up. Creating works in one fixed intake project, set by `AIWERKSTATT_REPORTER_PROJECT` (unset: always 403); reading and follow-ups only on tasks this same token created (403 otherwise, also for unknown ids). No file uploads, no project access.
- Reporter tasks are restricted tasks: the review gate stays fully active (snapshot, hold, admin decision). Fail closed.
- Own write rate limit `AIWERKSTATT_REPORTER_RATE` (default 8 per hour per token, never unlimited) answering 429 with `Retry-After`. Kill switch and audit log as for all tokens.
- Docs: README (service tokens) and `docs/security.md` ("Trusted reporters": verify the reporter by an immutable numeric account id in the calling service; hand suspicious content to a human).
- Tests: `backend/tests/test_reporter_token.py`.
- Fixed (tests): the self-healing tests no longer race with the background healer of the app module and the coordinator tests leave no open tasks behind (order dependent failures in the full run).

## 0.18.1 — 2026-11-14
### Fixed — one working tree per project, follow-ups never lost
- A follow-up for thread B while the same project was busy with thread A was taken off the queue and silently dropped: it was neither delivered to the running session (different thread) nor launched (project busy). It now waits in the queue, like a new order does, and starts once the project is free. Two runs never share the project's working tree.
- Architecture docs state the rule (at most one run per project; other threads wait).
- Tests: `backend/tests/test_one_run_per_workspace.py` (second new order and a follow-up of another thread wait while the project is busy and start in order afterwards; follow-up of the running thread still goes to its inbox; different projects run in parallel).

## 0.18.0 — 2026-11-14
### Added — two clocks in the live view, API-error state on screen
- **"Task since" and "run since" are separate.** Before, the header counted "running for" from the start of the latest attempt, so after a self-healing retry, a follow-up or an API-error pause an open command could look older than the task it belonged to ("command running since 10:35" under "running for 10 min"). Now `GET /api/threads/<id>/live` returns `task_since` (the first attempt of the running task — a retry never moves it) and `run_since` (when the current run began; the runner writes `run_started` into its status file). The task never starts later than the run or an open command. The header shows "task since HH:MM (n min)" and, only when the run began at least a minute later, "run since HH:MM". `started` (0.16.0) is unchanged: the start of the latest attempt.
- New column `tasks.first_started_at` (migrated automatically, idempotent). Set on the first start, kept across self-healing retries; old rows fall back to `started_at`. The "Agents at work" strip uses it, so its run time is the task's, not the latest attempt's.
- **API-error state is visible.** While the runner waits to retry after an API error, `/live` carries `api_error {attempt, max, next_attempt, gave_up, reason}` and the state `api_error` (a deliberate pause, so no "no sign of life" warning; after giving up the normal states apply again). The live header shows "🔁 API error" with its own line "retrying at HH:MM · attempt n/3 · reason" instead of a cut-off clock; the "Agents at work" tile shows "🔁 API error" over "retry HH:MM · n/3" (or "gave up") with an amber border. `/api/pool` runs carry the same `api_error` object.
- Tests: `backend/tests/test_task_timing_api_error.py` (retry does not move the task start, clamps against open command and run, old rows, first start kept on ack, API-error state and its fallback after giving up, junk status files, pool fields) and a case in `test_self_healing.py` (first start survives two retries).
### Fixed
- README screenshots re-taken for this version (version chip; the live feed shows the new "task since" line).
- `test_service_token.py` closed the process-wide database connection and left it closed for every test module that ran afterwards; it now resets it.

## 0.17.0 — 2026-11-13
### Added — knowledge actually reaches the agent, API errors heal themselves, evidence per run
- **Subagent rules block.** When the subagent guard allows an `Agent`/`Task` call it prepends a fixed English block (marker first line `[AIWerkstatt subagent]`, at most 1536 bytes) to the call's `prompt` through `updatedInput`; every other field is unchanged and the block is never added twice. Content: never print secrets or put them on a command line; no tags, releases, publishing or deploying unless the task asks; never touch other projects' running orders; no broad `pkill`/`killall`; no direct messages to people; the knowledge folder (`AIW_KNOWLEDGE_DIR`, set by the orchestrator to the project's vault folder) and the optional memory folder (`AIW_MEMORY_DIR`) are read-only; results go back to the main agent, which updates the knowledge base; name the notes you read. The guard also accepts `--knowledge` and `--memory`.
- **Context pack** (`backend/context_pack.py`, standard library only). New runs get the relevant slice of the knowledge base inserted into the first message instead of a request to go and read it: the project's own `knowledge.md`, optional master documents from `AIWERKSTATT_KNOWLEDGE_DIR` (matched by normalised file-name prefix of the project slug, else by keywords of the order title) and the best-matching `index_*.md` from `AIWERKSTATT_MEMORY_DIR` (newest `- [` lines; `MEMORY.md` itself is never inserted). From each document: the head without YAML front matter, the three newest dated `##` sections (YYYY-MM-DD or DD.MM.YYYY in the heading, newest-first or newest-last documents), and one pitfalls/gotchas section, each with path and line number. Hard cap 12000 bytes of UTF-8 with a "truncated — rest in <path> from line N" note. Sections that look like they contain a secret (GitHub/API keys, private keys, JWTs, `token: <long value>`) are omitted with a note. No match: an explicit sentence tells the agent to search itself and name the note it used. Metadata (documents, index, bytes, no-match, omitted) is logged and stored as `context-pack-<thread>.json` in the events volume. Follow-ups (resumed runs) get no new pack.
- **API-error retry** in the session driver. A result that is an error but not a real usage limit (`rate_limit`/HTTP 429 keep their own path) and carries an API-error signature (`terminal_reason: api_error`, status 401/403/408/409/529/>=500, or text such as "failed to authenticate", "overloaded", "api error", "attention required" — an edge/proxy 403 page counts) keeps the task open, waits, then sends a short "continue where you left off" message into the same live process (resumed if the process died). `AIW_API_RETRY_DELAYS` (default `120,300,900`; empty = previous behaviour) sets the pauses. The status file carries `api_error {attempt, max, next_attempt, gave_up, reason}`; the feed shows "API error (…) — retrying at HH:MM (n/3)"; after the last attempt the task fails with "API error, gave up after 3 retries". A real answer resets the counter. No stall watchdog or idle close while waiting.
- **Runlog truncation detection:** if the runlog shrinks below the last seen size the driver reads from the start again.
- **Evidence per run.** Counted from the real tool calls in the stream: was the knowledge folder read (Read/Grep/Glob on it, or a Bash read command naming it — heredoc bodies, redirect writes, `curl` and `git commit` messages do not count), was it written to, how many subagents were started. One feed line at the end ("Evidence: knowledge read ✓ · knowledge updated ✓ · subagents 2") and an `evidence` object in the status file and the session result.
- Tests: `backend/tests/test_context_pack.py`, `backend/tests/test_session_api_error.py` (fake provider stream: error, retry, success; three errors, gave up; 429 limit does not use the retry; evidence; classification) and new cases in `test_worker_pool_and_subagents.py` (rules block).
- Not included: no UI for the `api_error` state yet; the timeline already shows the progress and failure events.
### Fixed
- `AIWERKSTATT_MAX_PARALLEL_RUNS` (0.15.0) is now passed through `docker-compose.yml`; before, setting it in `.env` had no effect.
- `.env.example` lists the new settings (`AIWERKSTATT_MAX_PARALLEL_RUNS`, `AIWERKSTATT_KNOWLEDGE_DIR`, `AIWERKSTATT_MEMORY_DIR`, `AIW_API_RETRY_DELAYS`), and `docker-compose.yml` shows how to mount the knowledge folders read-only. An empty `AIW_API_RETRY_DELAYS` in `.env` really turns the retry off (compose no longer replaces the empty value with the default).
- The memory folder path is no longer handed to agent runners, which do not mount it; its excerpt reaches them through the context pack.
- CI byte-compiles every module of the agent runner (the new `evidence.py` included).
- Live feed: a wrapped line now continues under its text instead of under the timestamp (narrow screens).
- README screenshots refreshed: the live feed shows the vital-signs line and a time on every line.

## 0.16.0 — 2026-11-13
### Added — live feed with timestamps and vital signs: see at a glance whether the agent is alive
- **Header line** in the live view (card and full screen): "last activity HH:MM:SS · 12 s ago" and "running for …", counting on locally every second from the server clock. Times are shown in the viewer's own time zone.
- **State** derived from the run: *command running for 4 min (since 10:35:40)* (an open tool call without a result), *subagent working*, *thinking* (< 90 s since the last output), *quiet*, yellow *no sign of life for 14 min* (≥ 10 min without any output and without an open command) and red (≥ 30 min). A hint only — no button, no abort. An open command never triggers a stall warning (a long test run is not suspicious). Thresholds are constants in `backend/engine.py` (`THINKING_S`, `QUIET_YELLOW_S`, `QUIET_RED_S`), mirrored in the UI, with the reasoning in the comments.
- **Activity = any feed line or any byte the runner saw from the agent.** The runner now writes `last_output` into its status file, so silent thinking counts as life too. Only the tail of the feed file (512 KB) is read.
- **Every feed line carries its time** (HH:MM:SS, subtle, tabular digits).
- **API:** `GET /api/threads/<id>/live` additionally returns `last_activity`, `quiet_s`, `state`, `command_since`, `command`, `now` (server clock) and `started` (all Unix seconds). Nothing renamed.
- Tests: `backend/tests/test_agent_vitals.py` (open/finished command, silent thinking, quiet/yellow/red boundaries, subagent, plan calls, empty feed, big-file tail, API fields).

## 0.15.1 — 2026-11-12
### Added — "Agents at work" strip for admins, self-reload after an update
- **Agents at work:** admins get a compact strip at the top of the home view showing `n/5 busy` (or just `n` when the pool is unlimited), how many orders are waiting, and one tile per worker slot — project, task title, model and run time, or "free". It refreshes every 5 seconds, only while the tab is visible; other users never request it.
- **`GET /api/pool`** (admins only, `403` for everyone else): `{max, busy, waiting, runs[{project, title, started_at, model}]}`, built by the new `Orchestrator.pool_snapshot()`. It counts exactly like the pool itself — a run is busy while its container is alive, an order waits while its descriptor is in the task queue — so no extra bookkeeping was added (a run now remembers its task id and model next to the container).
- **Self-reload after an update:** the page notices a new build (the hashed `index-<hash>.js` in a freshly fetched `index.html` differs from its own bundle; checked every 60 s with `no-store`, and when the tab becomes visible again) and reloads itself. It never reloads over an unsent draft (a text field with content, a chosen file), while a field has focus, or while a writing request or upload is running. Otherwise it reloads after 15 s without input, and immediately when the tab goes to the background or comes back. The same version is never reloaded into twice (`aiw_autoreload` in `sessionStorage`). Only as a fallback, after 45 s without a reload, an info banner offers a manual reload and asks first when a draft exists. Works for every signed-in user; the release updater banner for admins is unchanged.
- README screenshots re-taken for this version (the gallery image now shows the "Agents at work" strip with sample data; all images show v0.15.1).
- Tests: `backend/tests/test_pool_snapshot.py` (busy and waiting counted correctly, dead containers and control messages ignored, unlimited mode, `/api/pool` returns 200 for an admin, 403 for a member and 401 when signed out) and `frontend/tests/updateReload.test.mjs` (`node --test frontend/tests/`: draft, focus and pending writes always block; idle time; immediate reload on hide/return; loop guard).

## 0.15.0 — 2026-11-12
### Added — fixed worker pool, subagent guard, visible progress
- **Fixed worker pool:** at most `AIWERKSTATT_MAX_PARALLEL_RUNS` agent runs at the same time across all projects (default **5**, `0` = unlimited as before). Further orders wait in the task queue and start **strictly in order** — the queue is now sorted by task id as a number (9 before 10), and once the pool is full no later order can overtake an earlier one. Follow-ups that need a fresh run wait for a free slot the same way; follow-ups for a live run still go straight into it.
- **Subagent guard** (`agent-runner/providers/subagent_guard.py`, wired by the Claude adapter via `--settings`): a PreToolUse/PostToolUse hook that enforces, in code, at most **2** subagents at the same time per run (`AIW_SUBAGENT_MAX`), **one level** only (a subagent cannot start its own), a model for every subagent (none given → `haiku`), and **never a more expensive model** than the run itself. A refused call gets a clear message so the agent continues step by step. Subagents run synchronously so counting and results stay inside the run.
- **Cheaper default for subagents:** runners get `CLAUDE_CODE_SUBAGENT_MODEL=haiku` (`AIWERKSTATT_SUBAGENT_MODEL` to change it).
- **Visible progress:** recent Claude Code CLIs offer no todo tool in headless runs unless `CLAUDE_CODE_ENABLE_TODO_TOOLS=1` is set — runners now set it, the agent rules ask for a todo list from the start, and the live feed shows a 📋 line such as "Plan: 2/4 done — now: Writing tests" from `TaskCreate`/`TaskUpdate` (or `TodoWrite`).
- Tests: `backend/tests/test_worker_pool_and_subagents.py` (5 run, 2 wait and start in order; unlimited mode; default model, cap of two, model ceiling, depth one).

## 0.14.5 — 2026-11-11
### Changed — README screenshots refreshed
- All 15 screenshots in `docs/screenshots/` were re-taken from the current interface (0.14.x): sign-in, gallery, project, task form, live feed, activity, publish panel, providers, usage, users, account, welcome dialog and a sample app built by the agent. Same file names, so every README link keeps working.
- All images are 2560 px wide and sit in the README in equal-sized pairs, so the table rows line up. Small dialogs fill the frame instead of floating in empty space. The pictures show neutral sample data only (a "Habit Tracker" project, an `admin` and a `guest` user); every image was scanned for names, addresses and hosts before it was committed.
- Release checklist (`docs/releasing.md`): refresh the screenshots when the interface changed since the last release.
- The comment block in `release.yml` that explains the pre-release step is now in English and free of personal details.

## 0.14.4 — 2026-11-06
### Added — Docker health check for the control plane
- The `Dockerfile` now declares a `HEALTHCHECK` that calls `/api/health` (every 30 s, 5 s timeout, 30 s start period, 3 retries). It uses Python itself, because the image ships no curl. `docker ps` now shows `healthy` / `unhealthy` for the container.

## 0.14.3 — 2026-11-03
### Changed — self-healing retries: at most 3, with a growing pause of 5, 15 and 45 minutes
- The default for `AIWERKSTATT_MAX_RETRIES` is now **3** (was 5) and the pause before each retry grows **5 min → 15 min → 45 min** (was 90 s up to 15 min). Every retry costs provider tokens, so a task that keeps failing stops sooner and slower: in the first hour at most two retries start.
- The pause is `AIWERKSTATT_RETRY_BASE_SEC` (300) × `AIWERKSTATT_RETRY_FACTOR` (3) ^ attempts, capped by `AIWERKSTATT_RETRY_CAP_SEC` (2700). The 12-hour window and `0` = no attempt limit are unchanged.
- After the last retry fails, the task is marked failed with the reason, shown once in the task view, and never picked up again (unchanged from 0.14.2).
- Tests: `backend/tests/test_self_healing.py` checks the defaults and the three pauses. Docs: `docs/architecture.md`, `.env.example`.

## 0.14.2 — 2026-10-31
### Fixed — self-healing retries never ran; now they run, and they are bounded
- **The bug:** the `tasks` table had no `started_at` and `error` columns, but the self-healing retry (`engine.resurrect_stale_tasks`) read and wrote both. Every call raised `no such column: t.started_at`, and the background loop swallowed the error without a trace. A run that ended without a reply (runner killed, provider stream broken off) was never retried, and a task left behind as "running" stayed that way.
- **Migration for existing databases:** `db.migrate` adds every later column only when it is missing (checked with `PRAGMA table_info`), so it is idempotent and also fixes databases that already have some of the columns. Tasks that had already failed before the upgrade are marked as given up, so an upgrade does not suddenly re-run old work. Fresh installs get the columns directly.
- **Bounded, no endless loop:** at most `AIWERKSTATT_MAX_RETRIES` automatic attempts per task (default 5, as already documented in `.env.example`; `0` = no attempt limit) and only within 12 hours of the request. Whichever comes first marks the task failed with a reason, says so once in the task view ("Automatic retries stopped: …"), and the task is never picked up again. The pause between attempts grows from 90 s to 15 min and is measured from the latest attempt; `started_at` is set when a run starts and when it is re-queued.
- **Stop** now also cancels a task that is waiting for its next automatic attempt (and removes a descriptor that was not picked up yet). Before, only queued and running tasks were cancelled, and a stopped task could have been re-queued.
- A task the self-healer gave up on shows as **failed** instead of "retrying" forever. Retry notes count the attempts ("retry (2 of 5)"). The runner's message for a run without a reply no longer asks to send the request again (that would have started a duplicate next to the automatic retry).
- Errors in the background ingest and self-healing loops are now logged once each instead of being dropped silently; the two steps no longer block each other.
- Tests: `backend/tests/test_self_healing.py` (15 cases) — migration on a database in the old layout (twice, partial schema, rows kept), a run that always fails stops after exactly `MAX_RETRIES` attempts even with no cooldown, cooldown and age window, live runner and active limit are left alone, Stop during the cooldown. CI now runs the backend test suite, as `docs/releasing.md` already stated.
- Docs: "Self-healing retries" in `docs/architecture.md`, `.env.example`.

## 0.14.1 — 2026-10-31
### Security — GitHub token no longer on a command line
- **Publish** pushed to `https://x-access-token:<token>@github.com/…`: the token was part of the `git` command line (and of the `git-remote-https` helper) for the duration of the push. A process's command line is readable by every local user, and container processes show up in the host's process list.
- Now the token reaches git only through the environment of that one process, as `http.https://github.com/.extraheader` via `GIT_CONFIG_COUNT` / `GIT_CONFIG_KEY_0` / `GIT_CONFIG_VALUE_0`. The remote URL is plain, nothing is written to `.git/config`, and git error output is redacted for both the token and the header.
- Tests: `backend/tests/test_git_credentials.py` — the token is in no `git` argv and in no URL during a full publish, it is present in the push environment, error output is redacted, and a static guard over the shipped code rejects credential URLs and `Authorization` headers on command lines (with a bait check).
- Docs: `docs/security.md` (provider keys section).

## 0.14.0 — 2026-10-30
### Added — service token profiles (restricted and coordinator)
- Every service token now has a **profile**. `restricted` is the default and is exactly the behaviour of 0.13.0; tokens created before this release stay restricted (their stored value is unchanged).
- New profile **`coordinator`** for a trusted orchestrator: list and view projects, create tasks, send follow-ups (`POST /api/threads/<id>/comment`) and read task status and history, in every project (the token blocklist does not apply). Its tasks run like those of a signed-in user: no snapshot, no review gate, normal deploys. It may choose model and effort per task like an admin.
- Still refused for every token (401): release, publish, project create (coordinator) and delete, settings, users, providers, updates, review decisions and token management.
- **Origin:** tasks carry `origin = "api:<token name>"`, set only on the server after the token check, never from the request body; follow-ups record the sending token on the task. The task list and the task view show a **via &lt;name&gt;** badge, with or without a review card.
- **Audit log:** every request with a known token (also refused or switched-off ones) is appended to `<data>/service-token-audit.jsonl`: time, token name, profile, method, route, path, project, HTTP status. Never the token, its hash or headers.
- **Rate limit:** new tasks and follow-ups of a coordinator token are limited to `AIWERKSTATT_API_WRITE_LIMIT` per hour per token (default 30, `0` = unlimited); beyond that 429 with `Retry-After`.
- **Kill switch:** the file `<data>/service-token-disabled/<name>` disables a token immediately (401), without a restart.
- **CLI** `backend/service_token.py` (run inside the web container): `list`, `create` (prints the token once), `register` (stores an externally generated token by its SHA-256, given with `--sha256` or hashed from stdin; never prints it), `disable`, `enable`, `remove`.
- Docs: service token section in `docs/security.md`, README updated.
- Tests: `backend/tests/test_coordinator_token.py` (16 cases).

### Fixed
- The version fallback in `backend/config.py` (used only when `pyproject.toml` is not bundled) had been left at 0.10.1.

## 0.13.0 — 2026-10-30
### Added — optional service access (bearer token)
- `Authorization: Bearer <token>` can replace the sign-in for exactly five endpoints: list projects, view a project, view a task, create a task, create a project. Release, publish, delete, settings, users, comments and everything else still require signing in (401 with a token). Service users act with member rights and appear by their service name as the task author.
- Tokens are stored only as a SHA-256 hash in the database; `store.api_token_create(name)` returns the plain token once. No token exists by default, so nothing changes unless you create one.
- `AIWERKSTATT_API_BLOCKLIST` (comma-separated project ids, default empty): those projects are hidden from tokens and answer 403.
- Tests: `backend/tests/test_service_token.py` (`cd backend && python3 -m unittest discover -s tests`).

### Security — restricted service tokens
- A task created with a service token is a **restricted task** and never goes live by itself. Its origin (`api:<service name>`) is bound to the token and stored on the task; no request field can set or clear it. Tasks created by signed-in users behave as before.
- Before a restricted task runs, the project workspace is copied to a snapshot under the data volume (`review-snapshots/<project>`, without `node_modules` and `.venv`; symlinks are copied, never followed). If the snapshot fails, the task is refused and nothing changes.
- While any restricted task of a project is running or awaiting review, the project is **held**: no reply deploys it (not even the reply of an ordinary task, because the workspace holds unreviewed changes), and publish and release answer 409. Follow-ups on a restricted task, by anyone, stay restricted and put it back under review.
- When the agent replies (or the task is stopped), the task shows **awaiting review**. A signed-in admin decides with `POST /api/threads/<id>/review` (`{"decision": "approve" | "reject"}`), which is never reachable with a token: approve deploys once nothing holds the project any more; reject restores the snapshot (the state before the first restricted task still under review) and deploys nothing. The task view shows a card with both choices.
- Tests: `backend/tests/test_review_gate.py`. The workspace root follows `AIWERKSTATT_WORKSPACES` on the orchestrator side too (default `/workspaces`, unchanged).

## 0.12.0 — 2026-10-25
### Added — pick the model per task, Claude 5.5 model family

**Model (and effort) per task.** Admins can choose a model for a single new task from an optional
"Model" field in the task form (default: as the project setting). A valid choice wins over both the
project setting and 🤖 Auto for exactly that task, survives self-heal retries and limit re-queues,
and is recorded in the model usage log. An invalid or empty value falls back to the previous
behaviour and never errors. `POST /api/projects/<id>/threads` and `POST /api/threads/<id>/comment`
accept optional `model` and `effort`; they are validated against the project provider's model and
effort lists and silently ignored for non-admins. The field is hidden for providers that expose
fewer than two models.

**Claude model family.** Added Claude Opus 5.5, Sonnet 5.5, Haiku 5.5 and Fable 5.1; the older IDs
stay valid (marked "older") so existing project settings keep working, and Opus 4.8 remains the
default. 🤖 Auto now runs tiny and small tasks on Haiku 5.5, ordinary work on Sonnet 5.5 and hard or
large work on Opus 5.5. Models can be flagged `in_auto=False` so they stay selectable but are never
picked by the Auto ladder.

### Changed
- The agent-runner image pins the Claude CLI to 2.1.310 instead of installing the latest release;
  the 5.5 models require claude-code 2.1.280 or newer.
  The version lives in `pyproject.toml` (`[tool.aiwerkstatt] claude_cli`); the plan-limit client
  derives its User-Agent from it, and CI fails if the Dockerfile pin drifts from it.
  The image build now fails if a provider CLI install fails or if `claude --version` differs from the
  pin, instead of silently continuing without the CLI.
- Drop-down lists (`select`) get one look in every browser: same height as the text fields, own
  chevron, readable options. WebKit used to draw them thin and without a border.
- On narrow screens the header buttons wrap instead of making the page scroll sideways.
- The "Check for updates" line lines up with the page content (it hugged the left screen edge on
  phones), and long pages no longer show a seam where the background gradient started over.

## 0.11.0 — 2026-08-24
### Fixed — reliability: dropped streams, retry runaway, misleading order status

**Resume a dropped stream instead of restarting the order.** When the provider aborts the
stream with an API error (Claude reports `subtype=error_during_execution` /
`terminal_reason=aborted_streaming`; the runlog then shows "[Request interrupted by user]"),
the session still exists on the provider's side. Previously the task was marked `failed` and
the self-healer restarted the whole order from scratch — slow, expensive, and it could redo
work that was already finished. Now the runner keeps the task open, restarts the CLI with
`--resume <session_id>` and nudges it to continue where it left off. Visible to the user as
"🔁 The stream to the agent dropped — resuming automatically (n/N)." At most
`WK_STREAM_RETRY_MAX` (default 4) resumes per answer, with a growing pause; after that the
normal self-heal path takes over. The provider adapter now reports `transient` + `reason`, so
every provider can opt into this.

**The self-healing backoff only worked for a task's first few minutes.** `resurrect_stale_tasks()`
compared the cooldown against `now - created_at`. `created_at` is deliberately immutable (it
guards the max-age window against zombie revival), but it grows monotonically — so once a task
was older than the cooldown cap, the check was permanently false and every poll re-queued it
immediately. A failing task could therefore hammer the provider indefinitely. There are now two
separate clocks: age from `created_at` (max-age window, unchanged), cooldown from
`COALESCE(finished_at, started_at, created_at)` — the last attempt. The backoff
(90 → 180 → 360 → 720 → 900 s) now holds for the whole life of a task. Retries are still
unlimited; only their rate is capped.

**A finished order could show as "stopped".** `_thread_status()` judged by the newest task and,
failing that, by the newest event. If an order completed and a duplicate follow-up run was
stopped afterwards, the thread showed "stopped" even though the work was done. Now success beats
cancellation, and only tasks belonging to the current request (since the last user message) are
considered — so an older completed task can never make a fresh request look finished either.

## 0.10.2 — 2026-08-17

### Changed — pick the model (and 🤖 Auto) right when you create a project
- The **New project** dialog now has a **model selector** next to the provider — so you can choose **🤖 Auto** (or a specific model) up front, instead of only being able to set the provider at creation and having to open the project afterwards. It defaults to the provider’s default model and resets sensibly when you switch providers; hidden for the keyless Demo (which has a single builder).
- The in-project settings bar gained a **“Model”** label so the per-project model/intensity control is easier to find, and it no longer shows a pointless single-option dropdown for the Demo provider.
- Note: **🤖 Auto and specific models require a real provider** (connect Claude/OpenAI/Gemini). The zero-key Demo only builds a small sample page, so it has no model choice.

## 0.10.1 — 2026-08-17

### Fixed — self-update no longer loops on a stale version
- The app reported its version from a hard-coded constant in `backend/config.py` that could drift from `pyproject.toml`. When it did, the update check compared the old constant against the latest release and kept offering an update that never “took” — and because installing recreates the web container mid-request, the button appeared to hang. **`config.py` now reads the version from `pyproject.toml`** (bundled into the image), the documented single source of truth, so a shipped build always reports its real version and the “update available” banner clears after updating.

## 0.10.0 — 2026-08-17

### Added — 🤖 Auto mode: the AI picks the model + intensity per task
- New model choice **🤖 Auto** (first option for the Claude provider). When a project is on Auto, the engine picks a concrete model + reasoning effort for **every** task and follow-up — cheap models for tiny tweaks, the strongest for hard work — resolved before the run container starts, so isolation/orchestrator/runner are unchanged.
- **Transparent, provider-aware heuristic** (`backend/automode.py`): scores request length, bug/analysis/refactor keywords, breadth, attachments and new-vs-follow-up, then maps onto whatever models the selected provider exposes (strongest → weakest). No second AI round — no latency, no tokens spent just to decide.
- **Effective switching across a thread:** the big first order gets the strongest model; a small "make the button blue" follow-up automatically drops to a cheaper one.
- **Visible in the live view:** a 🤖 Auto chip with the **reason** (💡 why this model) and an expandable **plan** (which model at which step). The 🧠 model / ⚡ intensity chips show the concrete pick.
- **Overview:** the Usage panel gains a **Model usage** breakdown — which model·intensity combo ran most, with the Auto share. New endpoint `GET /api/model-usage`.

### Added — 📚 Project vault: shared knowledge that survives across runs
- Every project now has a **persistent knowledge base** on a shared `vault` volume, mounted read/write into each agent run. The agent is told to read `/vault/<project>/knowledge.md` at the start of a run and append important facts, decisions and gotchas — so **future runs remember** the project instead of starting cold.
- New **📚 Project knowledge** panel in the project view shows the accumulated notes; new endpoint `GET /api/projects/<id>/vault`.
- The `web` container mounts the same volume to seed and serve it; the vault persists across redeploys.

## 0.9.0 — 2026-08-13

### Fixed — a project no longer shows as "working" after an old task is wrongly resurrected
- The self-healer measured a task's age from `COALESCE(finished_at, started_at, created_at)` —
  the **newest** timestamp, which moves forward with every retry. A long-abandoned task
  therefore looked "fresh" (its `finished_at` was today) and got resurrected forever, defeating
  the max-age window meant to stop zombie revivals — and lighting up a project as "in progress"
  when nothing real was running. Age is now taken from the **immutable `created_at`** (the
  original request time): once too old, it stays too old, so only genuinely recent tasks keep
  self-healing.

### Added — the live "What the agent is doing" view now shows model + intensity
- New chip at the top of the live feed: **🧠 model · ⚡ intensity** (e.g. "Opus 4.8 · very
  high"), so you can see which model and reasoning effort the run is actually using. The runner
  writes both into its status file (`write_status`), `read_live` returns them, and the feed
  renders a label per value.

## 0.8.0 — 2026-08-11

### Added — "What the agent is doing" now shows every last bit (full text + full screen)
- The live activity feed used to summarise as it parsed: a tool result was collapsed to its
  first line plus `… (140 lines)`, thinking/output was flattened onto one line and clipped at
  300 chars. You could see *that* something happened, but not *what*.
- **Runner (`agent-runner/providers/claude_code.py`):** every live-activity event now also
  carries a `full` field — the unclipped content with newlines preserved (the whole tool
  result, the whole thought, the whole multi-line command / input JSON). Capped only against a
  pathological dump (`_FULL_MAX` = 20 000 chars per entry). The compact one-liner (`text`) is
  unchanged for the default view.
- **Backend (`engine.read_live`):** entry cap 400 → 1500 (the detail view scrolls far back),
  plus a 3 MB per-fetch full-text budget handed out newest-first, so a fresh load of a long run
  stays light on mobile while the most recent steps keep their full detail.
- **Frontend:** a persisted **"📜 Full text"** toggle (flip on once, stays on) renders every
  line ungated; in compact mode, rows with more behind them carry a **▸** and expand
  individually on click; a **⤢ full-screen** button opens the whole log in a large scroll area
  (Esc closes). Stable per-row ids instead of array index (no wrong row expanding on reload),
  history cap 250 → 2000.

## 0.7.0 — 2026-08-11

### Changed

- **Self-healing now retries a stalled run until it succeeds, instead of giving up.** When a
  run ends without completion (runner hard-killed, or a transient provider/API error mid-turn,
  leaving no terminal event), `engine.resurrect_stale_tasks` (replacing `reap_stale_tasks`)
  automatically re-queues it — with **no cap** — until it succeeds. Mars-grade watchdog
  behaviour: never give up, but retry with a **growing cooldown** (90 s → 180 → 360 → 720 →
  900 s cap; `AIWERKSTATT_RETRY_BASE_SEC` / `_CAP_SEC`) rather than hammering, and pause
  entirely while a usage limit is active. A task ends only on **success** (`reply`) or a
  **manual stop** (`cancelled`). A sane window (`AIWERKSTATT_RETRY_MAX_AGE_SEC`, default 12 h)
  bounds "until success" so neither ancient tasks resurrect nor a genuinely broken one hammers
  forever.
- New thread status **`retrying`** in the UI + a timeline event per attempt; `_thread_status`
  reports a stalled/failed run as `retrying` (self-healing) instead of `failed`/`done`, and the
  gallery counts it as busy.

## 0.6.3 — 2026-08-11

### Fixed

- **A project no longer hangs "in progress" forever after a runner dies mid-task.** If an
  agent container was hard-killed (OOM, host restart) or a transient provider/API error
  ended a turn before any terminal event was written, its task stayed `queued`/`running`
  and both the gallery and the thread status stuck on "working"/"queued" indefinitely.
  - New self-healing sweep `engine.reap_stale_tasks` (runs in the ingest loop): finalizes a
    task that is non-terminal while no runner container is alive, its queue descriptor has
    already been claimed, and its last progress is older than 20 min
    (`AIWERKSTATT_STALE_TASK_MIN`) → marks it `failed` and posts a terminal "please send the
    request again" event. Idempotent, no auto-retry, paused while a usage limit is active.
  - `_thread_status` now reports a genuinely failed task as `failed` instead of masking it
    as `done`.

## 0.6.2 — 2026-08-10

### Fixed

- **Deleting a project now really removes everything.** A delete previously dropped only the
  database rows (and even left the per-user read markers behind), so the built code, the
  conversation transcript, the persisted session store, the per-thread event/inbox files and the
  built container image all lingered on disk and in Docker — a "deleted" project was still
  recoverable and its data stayed around. A delete now also removes the workspace, the Claude
  session store, the inbox and event/usage files, the `thread_seen`/`pubmeta` rows, and the built
  app image (the running container was already removed). Nothing survives a delete.

## 0.6.1 — 2026-08-10

### Fixed

- **Follow-ups no longer dead-end after the agent's runner has closed.** Each agent run is a
  throwaway container, and Claude's session store (`~/.claude`) lived inside it — so once the
  short idle window passed and the runner exited, the next follow-up started a fresh container
  where `--resume <session>` couldn't find the conversation and failed instantly ("The run did
  not finish cleanly. It will be retried automatically."), which made the project look stuck and
  swallowed every further request. The session store is now persisted **per thread** on the
  internal events volume (`CLAUDE_CONFIG_DIR`), so a follow-up resumes with full context across
  containers. If the stored transcript for the requested session isn't there — a conversation
  started before this fix, or a lost store — the run starts a **fresh session on the existing
  workspace** instead of dead-ending; the files carry the state. The misleading "will be retried
  automatically" wording (nothing actually retried it) is replaced with an honest message.

## 0.6.0 — 2026-08-10

### Added

- **One-click launchers — no command line needed.** Download the release zip, unzip, and
  double-click `AIWerkstatt.command` (macOS), `AIWerkstatt.bat` (Windows) or `AIWerkstatt.sh`
  (Linux). The launcher checks Docker (starting Docker Desktop if needed), builds and starts
  everything, waits for the app, and opens your browser at http://localhost:8095. Docker is
  the only thing you install yourself.
- **Active "Check for updates" button.** The admin header now has a live update check that
  asks GitHub for the latest release on demand — a plain reload uses a 1-hour cache, so a
  freshly published release no longer stays hidden until it expires. `GET /api/update?force=1`
  bypasses the cache; the button shows "✓ You're on the latest" or the one-click **Update
  now** banner.

## 0.5.0 — 2026-08-10

### Security

- **Secret gate on live deploy.** The deterministic leak scanner that guards publishing
  now also runs before a project is built into a live image. A hard-coded secret
  (provider key, token, private-key block, real credential file) **blocks the deploy** —
  the project stays not-live and the reason shows up in the live activity feed — so a
  key can no longer be baked into a running app. On by default; opt out with
  `AIWERKSTATT_DEPLOY_SECRET_SCAN=0`.
- **Deployed app containers are hardened like the runner.** The container a project runs
  in now drops all Linux capabilities (`cap_drop: ALL`) and forbids privilege escalation
  (`no-new-privileges`), matching the agent-runner. It is the most exposed container
  (it serves on a host port), holds no keys, mounts no shared volumes, and stays on the
  default bridge only — so a vulnerability in a built app is contained to that one
  throwaway container.

## 0.4.3 — 2026-08-08

### Added

- **Real parallel subagents for the Claude provider.** An agent can now fan work out to
  parallel subagents via the **Agent tool** — the subagents run **synchronously within the
  same run** (same process tree) and return their results, so the agent can reassemble,
  verify and commit before it replies. Previously agents that tried to parallelise reached
  for detached background shell jobs (`nohup … &`), whose output was lost the moment the
  run ended. The Agent tool is now enabled for the Claude adapter, and a per-run rule
  (`--append-system-prompt`) steers agents to use it — and never to background work or
  promise to "report back later". The wait ceiling for subagents is raised to 30 minutes
  (`WK_BG_WAIT_CEILING_MS`); genuine hangs are still caught by the stall watchdog. Subagent
  token usage is included in the run's totals, so the usage view accounts for it. The
  context bar ignores subagent snapshots (`parent_tool_use_id`) so it stays accurate. Other
  providers are untouched.

## 0.4.2 — 2026-08-06

### Fixed

- **A project no longer shows as "in progress" forever after an agent dies unexpectedly.**
  The gallery marked a project busy whenever any of its threads had a `running` task.
  Normally the agent writes a terminal event (reply/failed) as it finishes, which clears
  that — but if the agent container dies *hard* (out-of-memory, killed, host restart)
  before it can, the task stays `running` with no live agent, and the project stayed
  flagged busy indefinitely (and never showed a finish). The busy indicator is now
  liveness-aware: a `queued` task always counts, but a `running` task counts only when
  its agent container is actually alive. A leftover `running` row from a vanished runner
  no longer pins the project to "in progress".

## 0.4.1 — 2026-08-06

### Fixed

- **No more made-up resume time when a usage limit has no known reset.** When an agent
  hit a usage limit and the provider did **not** report a real reset time, the pause
  message and the top banner still showed a concrete clock time — actually just the
  internal retry cadence (`now + 30 min`), which reads as a bogus value. Agents here run
  on the project's own credential (typically an API key, which has no plan "session
  reset"), so that time was never authoritative. Now a clock time is shown **only** when
  the provider gives a genuine reset; otherwise the message reads "resumes automatically
  once the limit resets" and the agent still retries in the background. When a real reset
  **is** reported, it is shown exactly as before.

## 0.4.0 — 2026-08-05

### Added

- **See your real Claude plan usage in the cockpit.** Each user can optionally
  connect their own Claude account (a standard OAuth login, read-only) from the
  **📊 Usage** panel. Once connected, the panel shows your live **session** and
  **weekly** utilisation with the session reset time — the same numbers the Claude
  `/usage` dialog reports. Disconnect anytime.
- **Why a separate connect:** the usage endpoint requires the `user:profile` scope,
  which a project's inference token doesn't carry — so it uses a per-user login
  token, kept only server-side and refreshed automatically. Everything degrades
  gracefully: not connected, or any hiccup, simply shows nothing. New backend
  `planlimit.py` (+ `/api/planlimit…` routes); no change to how agents run.

## 0.3.3 — 2026-08-05

### Fixed

- **A hung agent no longer blocks its project (stall watchdog).** If the agent
  process stops producing output while tasks are still pending — for example when
  it gets stuck in an API-retry dead end or on a dead socket — the session used to
  stay open indefinitely (the idle timeout only fires when nothing is pending),
  holding the project's slot so new requests were never picked up. Now the session
  terminates a silent agent after `WK_STALL_TIMEOUT` (default 600 s) and re-queues
  its tasks for automatic retry, so the workshop self-heals. The stop control
  remains an instant manual reset.

## 0.3.2 — 2026-08-05

### Fixed

- **A transient API error no longer triggers a bogus "usage limit" pause.** When a
  streaming response was interrupted (`server_error` / "Connection closed
  mid-response", reported as `terminal_reason: "api_error"`), the Claude adapter
  treated it as a usage limit — which pauses every project and shows a false
  "usage limit reached" banner. Now only real limits pause the workshop
  (`error == "rate_limit"` / HTTP 429, plus the `rate_limit_event` with status
  `rejected`); a transient failure falls through to the normal retry path, so the
  task is simply re-run without stopping anything else.

## 0.3.1 — 2026-08-05

### Changed

- **Sessions close quickly once the agent is done.** The window a task session
  stays open for a fast follow-up is now **30 s** (was 8 minutes). When the agent
  finishes, the slot frees up right away and the "session open" indicator clears;
  a later follow-up resumes the session with full context intact. Interjecting
  while the agent is still working is unaffected. Override with `WK_IDLE_TIMEOUT`.

## 0.3.0 — 2026-08-05

### Added

- **Running version always visible** — a version chip in the header and on the
  login screen, served from `/api/health`.
- **One-click in-app updater.** When a newer release is available, admins get an
  **Update now** button; a small `updater` sidecar (shipped in the compose file
  from first install) does `git pull`, rebuilds the images, and recreates the web
  container, then the UI reloads on the new version. It reaches Docker only through
  the hardened proxy — never the raw socket. The manual `git pull && docker compose
  up -d --build` remains as a fallback.

## 0.2.0 — 2026-08-05

### Added

- **Demo retires once you connect a real provider.** As soon as any credential-based
  provider (Claude/OpenAI/Gemini) is connected, the zero-key demo is removed from the
  provider choosers and the providers panel; it returns when no credential is left.

- **Live agent feed.** Watch what the agent is doing while it works — its narration,
  the files it writes and edits, and each tool result — streamed step by step into
  the task thread. Interject at any time; it folds your note into the running task.

- **Publish & release.** Push a project's app to a GitHub repo you own (connect a
  token once), or download it as a zip — always leak-scanned first. Tag a release
  on the published repo.
- **Usage view.** Output tokens and cost per provider, today and all-time.
- **User self-management.** Change your PIN from the app, with a guided first-run
  flow that replaces the default PIN.
- **Admin user manager.** Add and remove users and set roles from the UI.
- **Live activity strip** on a project — what each thread is doing right now.
- **Unread markers.** Per-user badges highlight new agent replies on projects and tasks.
- **Rate-limit banner** and a **self-update banner** when a newer release is available.
- **Onboarding overlay** with a short getting-started guide (reopen any time via ❔).

### Changed

- License is now **source-available** (© Robert Manuwald): free to run for your own
  use; modification and redistribution require permission. The apps you build are yours.

## 0.1.0 — 2026-08-05

Initial public release.

### Added

- **Self-hosted, one-command install.** `docker compose up` brings up the whole
  workshop — runs on Windows, macOS and Linux.
- **Multi-provider support** out of the box: Anthropic Claude, OpenAI (Codex), and
  Google Gemini. Pick the provider and model **per project**.
- **Chat-style task threads** with **live streaming** of the agent's progress,
  **follow-ups** folded into a running task, **auto-compaction** so a session never
  dies on a full context, and a **stop** control.
- **File browser** for inspecting each project's workspace.
- **Deterministic leak scanner** that blocks secrets and private data before
  anything is published, with rules externalisable for private overlays.
- **Contained execution:** each task runs in an unprivileged, throwaway container;
  the control plane reaches Docker only through a hardened socket proxy.
