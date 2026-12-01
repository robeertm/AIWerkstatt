# Parity inventory — what the private control plane has that this one lacks

AIWerkstatt is the public, platform-independent sibling of a private, single-site control plane. The two codebases are
separate (container-per-agent here, host broker there), so features are mirrored by hand. This table is the checkpoint
for that work. Status as of 0.53.0 plus Unreleased. The private side was compared by its changelog, entry by entry, from 0.213.0 up to
0.230.8 (the 0.213–0.230 range, "welle 6") and again for 0.231.0–0.235.0 ("welle 7", see the rows below); the rows below for build/review split (part 1 and 2), queue priority and the
quota controller reflect what is actually on main.

Legend: **mirrored** = present here · **by design** = the architecture makes it unnecessary · **gap** = generic and missing ·
**private** = tied to one site's hardware, accounts, houses or tooling and deliberately not mirrored.

## Generic features

| Area | Feature | Status | Note |
| --- | --- | --- | --- |
| Pool | Fixed worker pool, strict order, subagent guard | mirrored | 0.15.0 |
| Pool | Switch the pool down ("only N of M slots") | mirrored | 0.34.0 |
| Pool | Idle slots are refilled, only running tasks count | mirrored | 0.38.0 |
| Pool | Ghost slot released when its session is gone | by design | a run is busy only while its container is alive |
| Pool | CPU cap per agent run | **mirrored in 0.40.0** | `AIWERKSTATT_RUN_CPUS`, default no cap |
| Pool | **Build/review split** — builder slots hand off branch + commit + test plan and are freed at once; AI-free test runners execute suites and gates; reviewer slots decide green (merge, release) or rework, which goes back to the same parked builder session with priority; switch off/probe/on | **mirrored in 0.50.0** (part 1 in 0.49.0) | part 1: AI-free review runner (containers per step instead of a host service, limits per target, green cache per commit, job phases, switch off/probe/on, default off) and the finding format; part 2: reviewer slot class in the worker pool (reserved slots, builders never use them), hand-off and finding as small files in the workspace instead of a host command, reviewer agent started automatically, rework as an urgent follow-up in the same builder thread (resumes its parked session), escalation after the round limit (event, flow view, optional notify command), flow API `review-flow/1` and a flow card; not mirrored: department board of the private control plane (quota controller, departments), merge and release by the reviewer go through the project's own workspace git instead of a release train; see [review runner](review-runner.md) |
| Pool | **Quota controller** — target curve of the plan week (90 % twelve hours before the reset), short window only when the source reports one, dead band + damping, priority reserve, emergency brake, hand limit, modes off/observe/on (default observe), usage source as an exchangeable adapter (without one: inert), control variable = build slots | **mirrored in 0.52.0** | private: 0.228.0 - 0.230.8; see [quota controller](quota-controller.md); not mirrored: per-model limits, fine steps/big pause/night pause, start lock for plan orders, token-cost model (they depend on the private plan chain) |
| Queue | Remaining time per run and per task | mirrored | 0.25.0 |
| Queue | Queues instead of wait locks | mirrored | 0.24.0 |
| Queue | **Priority in the queue** (urgent, next, move up/down, drag) | **mirrored in 0.48.0** | one rule for orchestrator and overview; deviations: no issue-watch class and no plan-chain insertion (`before` action), those belong to private services; see [queue priority](queue-priority.md) |
| Queue | Stopped task never stays in the queue | mirrored | 0.27.0 |
| Queue | **Stop with a reserved slot** — stopping a task can hand the freed slot exclusively to a named waiting task; a "now" stage stands above urgent work; a stopped plan entry is re-queued by the plan chain | gap | private: 0.216.0, 0.226.1 (two reservations at once must both hold); needs a reservation field in the pool and a stop option with a target task; the plan re-queue belongs to the plan chain here |
| Agent | Live feed, timestamps, vital signs, API-error state | mirrored | 0.16.0 – 0.18.0 |
| Agent | API errors heal themselves, bounded retries (3, 5/15/45 min) | mirrored | 0.14.3, 0.17.0 |
| Agent | Open background work is not a finished task | mirrored | 0.23.0 |
| Agent | **Stall guard**: hung runs detected on several axes, three stages, re-queue at the front | mirrored | 0.44.0, on by default (`WK_STALL_GUARD=0` turns it off); see [stall guard](stall-guard.md) for the deviations |
| Queue | Remaining time says "overdue since ..." instead of a frozen estimate | mirrored | 0.44.0 |
| Agent | **Session ends never silently without an answer** — one heads-up before the maximum duration, distinct `no_answer` result, task re-queued into the same session (private: 0.234.0) | **mirrored (Unreleased)** | `WK_MAX_SESSION_WARN`; not mirrored: front re-queue with a counter of three and the night-watch figure, which belong to the private broker |
| Release | Release train: a finished gate no longer counts as running (flock instead of file existence, private: 0.232.1) | private | fixes the private train's lock handling; the public train has no such lock file |
| Release | Gate step "service runs healthy on this version" accepts a newer live version (private: 0.231.1) | private | the check reads the operator's live instance; this product has no live instance to measure |
| Security | Key-expiry watch across VPN, home-automation and forge tokens, token helper for an OAuth client (private: 0.231.0) | private | tied to one operator's accounts and VPN; secrets never sit on a command line here either (0.14.1) |
| Review | Read-only optics session for the review agents, photo tool with login ticket (private: 0.232.0) | private | the private control plane has a PIN login; this UI has no such session; the generic layout measurement is mirrored below |
| Review | **Layout duty** — measurable checklist, layout measuring module, gate refuses green without a measurement (private: 0.233.0) | mirrored | module = `scripts/layout_check.py` (see [layout check](layout-check.md)); the gate that refuses green is part of the review runner's findings |
| Tests | Release gate aligns test-suite commit with the app commit (private: 0.235.0) | private | the product it serves is a private one |
| UI | Help-symbol tap target 44 x 44 px on the phone | gap (not applicable) | the public UI has no such help symbol; layout check covers tap targets |
| Agent | Context pack with knowledge and rule block | mirrored | 0.17.0 |
| Agent | Reading proof | mirrored | 0.29.0, opt-in |
| Agent | One working tree per project, follow-ups never lost | mirrored | 0.18.1 |
| Agent | Notes between parallel tasks | mirrored | 0.28.0 |
| Access | Service tokens (restricted, coordinator, reporter, chain, peer) | mirrored | 0.13.0 – 0.28.0 |
| Access | App feedback intake (wishes from app instances, state read-back) | mirrored | 0.42.0 |
| Access | Stop with a reason via coordinator token | mirrored | 0.27.0 |
| Release | Release train, one result per commit | mirrored | 0.26.0 |
| Release | Branch check ("waiting for release" really on main?) | mirrored | 0.31.0, 0.36.0 |
| Release | Roll out and measure after each release (plans) | mirrored | 0.37.0 |
| Release | Release only a commit the gate has seen | mirrored | `scripts/chain`, release commit field |
| Tests | Remote test runner, green stays green, image environment | mirrored | 0.22.0 – 0.33.0 |
| Plans | Task chain and multi-project plans, credit limit | mirrored | 0.20.0 – 0.38.0 |
| Plans | **Early warning "the plans run dry"** (plan hours x pace against the slots, one event below 6 h) | **mirrored in 0.46.0** | `AIWERKSTATT_PLAN_PACE_FACTOR`, optional `AIWERKSTATT_PLAN_NOTIFY`; see [chain](chain.md) |
| Plans | **Dependency on an entry of another plan** (`<plan>:<project>/<ID>`; private: 0.227.0) | **mirrored in 0.47.0** | form checked on save, state read at run time, simulation treats it as met; see [chain](chain.md) |
| Plans | **Plan pace measured per model** (real start of the slot per entry, median per model as the pace factor; only a manual switch overrides it) | **mirrored** (scripts 0.51.0; in the app: Unreleased) | private: 0.219.0; the scripts measure through `started` of the task API, the app's plans read the same value from the task system; see [chain](chain.md) and [plans in the app](firm-plans.md) |
| Plans | **Runway warning at a configurable horizon** (private default 24 h; running entries count only their remaining part) | **mirrored in the app** (Unreleased) | private: 0.230.0; plans in the app: horizon 1-240 h, default 24 h, a running entry counts with what is left of it; the scripts keep the fixed 6 h; waiting non-plan work does not count here (no quota controller link yet), see [plans in the app](firm-plans.md) |
| Tests | **Queue classes**: release gate runs before probe runs, aged probe runs catch up (private: gate traffic light, 0.205.0) | **mirrored in 0.46.0** | `--queue-class`, `AIWERKSTATT_TEST_RUNNER_CLASS`; no deadline, nothing aborted; see [test runner](test-runner.md) |
| Tests | Gate traffic light with a protocol and weekly wait report | private | the report reads one site's gate service; the generic part (order of the queue) is the row above |
| Tests | Browser-test virtual environment tool (shared browsers, pinned test tools) | private | tooling of one host; the containerised test runner here brings its own images |
| Release | Default branch read per repo (origin default, fallback main) | mirrored | `publish.py` reads the default branch from the forge; the commit checker itself is private (private: 0.213.1) |
| Quota | Reset time rounded to whole seconds, same-week check with a tolerance of one hour for the pace | mirrored | `pick_reset` and `measure_pace` in `quota_controller.py` (private: 0.230.6) |
| Pool | Heavy test runs wait while the host is short of memory (memory pressure check, bounded wait, never on urgent or release work) | private | the thresholds come from one host's load log and its systemd slice; this container-per-run setup does not share a host with other services (private: 0.218.0) |
| Release | Per-product release gate profiles with a mandatory security stage | private | the profiles name the operator's own products; the generic gate and its dependency and history scans are mirrored (see the security rows above) (private: 0.214.0–0.215.0) |
| Release | One delivery way for small services without a release manifest, commit checker without release target | by design | every repo here is released by the release train or has no release target at all; the branch check (0.31.0, 0.36.0) already covers "is it on main" |
| Overlap guard | Reply draft for an already finished issue case (follow-up draft) | gap (with I2) | the issue watch core has drafts per case; the follow-up draft for a finished case comes with the final reply flow (plan entry I2) |
| Wishes | Wish list status derived from the claim book and published tags | private | reads the claim book of the private issue watcher; the public intake (`app_feedback.py`) has no such list |
| Ops | Load fingerprint (top consumers per slot/service when the load spikes) | private | reads the host's per-slot accounting and the night watch; a container-per-run setup has neither |
| Security | Dependency audit and history secret scan | mirrored | 0.39.0 |
| Security | No secret on any command line | mirrored | 0.14.1 |
| Ops | Docker health check | mirrored | 0.14.4 |
| UI | Agents-at-work strip, self-reload after update | mirrored | 0.15.1 |
| UI | Languages (English + German, browser language with a switch, plural and `Intl` formats, checker in CI), hash router with a navigation shell behind `AIWERKSTATT_FIRM` | **public first** (Unreleased) | `frontend/src/i18n`, `frontend/src/router.ts`, see [i18n](i18n.md) and [navigation](navigation.md); generic, public first |
| Updater | Updater standard: published tag as target, checksum-verified archive path for installs without git, no update while tasks run (wait for the drain), release notes in the dialog, compose changes (new services, variables, mounts) applied with check and rollback, user `.env`/override kept | **mirrored** (Unreleased) | `scripts/self-update.sh`, `backend/update_guard.py`, see `docs/updater.md`; generic, public first |
| UI | Mobile and desktop visual tour over every tab | **gap** (process, not code) | re-run the browser tour against the current UI before each release |
| Quota | **Provider accounts and token metering** — one account per credential (plan, API key, local), usage per account from the runners' usage files in a ledger, budget windows day/week/month, optional user price table, projects choose their account | **mirrored generically (Unreleased)** | public first (blueprint AD-12): the private side meters per plan and model with its own sources; here the model is generic and sits behind `AIWERKSTATT_FIRM`; see [provider accounts](provider-accounts.md); controller per account and tier policy: next row |
| Quota | **Controller per provider account + tier policy** — one target-curve controller per account (plan week or API budget window), build slots per account as control variable (orders of a braked account wait, others run on), reserve for urgent and issue work, emergency brake, budget spent = cap 0, hand limit per account, observe never limits; tier policy task class → model + effort per provider, used by auto mode, per-task override wins; card per account + tier table | **mirrored generically (Unreleased)** | public first (blueprint AD-12): the private controller regulates one plan; here every account kind has its own measurement; see [quota per account](quota-accounts.md); not yet: fallback to another account (option Q3), use by the Chief (C1) |
| Reports | **Night report + notifier** — one report at a set time from registered sections (a missing source leaves its section out), kept as a knowledge document and shown with tickable items; notifier with levels A (now), B (bundled), C (report only), D (counted), quiet hours, webhook / push service / mail, washed text, write-only credentials, old command hooks kept | **mirrored generically (Unreleased)** | public first (blueprint AD-12): the private side has its own message routing; here the channels are adapters and every source registers its own section; see [notifications](notify.md); the issue watch registers its section (overdue answers first); not yet: the Chief's section |
| Registry | Service register (every service announces itself) | **mirrored generically** (Unreleased) | the private side registers host services; here an internal register in `backend/firm/register.py` with kill switch files, behind `AIWERKSTATT_FIRM` (docs/firm-core.md) |
| Company view | Org chart with Chief, Build and Review slots, services from the register, live feed side sheet, emergency stop | **mirrored generically (Unreleased)** | the private side draws its own site map and agent charts; here `#/company` is built from the pool snapshot and the internal register, behind `AIWERKSTATT_FIRM`; emergency stop needs the admin's own PIN (docs/firm-view.md) |
| Company core | Event bus with exactly-once delivery and ack, audit log as hash chain, long-lived worker container for schedulers, master and area switches | **public first** (Unreleased) | `backend/firm/` (standard library), container `firm`; plan entry K1 of firm-blueprint.md; `import app` without background threads via `AIWERKSTATT_BACKGROUND=off` |
| Updates | **Update watch** — opt-in containers (label or registered compose project), registry check of the same tag plus newer version tags (report only), maturity time, maintenance window, mode observe/apply per item, before/after check (health, HTTP probe, restarts, log error rate), apply and rollback through a fixed executor, kill switch | **public first** (Unreleased) | the private side watches two specific houses with host tooling; here generic for the operator's own host: `backend/firm/update_watch.py`, `registry.py`, executor `scripts/watch-apply.sh` in the updater, area switch `AIWERKSTATT_FIRM_UPDATE_WATCH`; OS packages report-only is option U2, the page is U3; see [update watch](update-watch.md) |
| Release | **Release train per repo as a service** — repo register (release kind none/tag/release/image, delivery forms), gate definition per repo (branch check, version, leak scan, review-runner checks, security-gate preset), one train per repo pinned to a commit, version assigned at merge (Unreleased → version + changelog section in a fast-forward version commit), tag exactly the gated commit through the forge API, pre-release → verify the published archive (checksum, version, leak scan of the unpacked files, delivery forms) → latest, stall and red-gate events with a proposed fix task, approval by an admin with a fresh confirmation | **public first** (Unreleased) | `backend/firm/release_train.py`, `forge.py`, `mirror.py`, `backend/release_api.py`, behind `AIWERKSTATT_FIRM`; see [release train](release-train.md). The private side runs its train as host scripts with a release broker; here the train is a service of the app with forge adapters. Not yet: releases view (R2), automatic start after a quiet period |
| Decision register + request book | decisions with state and source, requests with acceptance proof, deadline watch with bundled reminders | **public first** (Unreleased) | `backend/firm/book.py`, tables `decisions`, `requests`, `book_proposals`, views `#/company/decisions` and `#/company/requests`; plan entry D1 of firm-blueprint.md; docs/firm-book.md |
| Plans | **Plans in the app** (draft to approval with frozen hash, who and when; pause, withdraw, plan priority, options, waves; the worker files ready entries without a chain token; the Chief writes drafts, never approves) | **public first** (Unreleased) | `backend/firm/plans.py` on the `projectplan/2` engine (library use, command line unchanged); tables `plans`, `plan_entry_state`; token profile `chief`; plan entry P1 of firm-blueprint.md; see [firm-plans.md](firm-plans.md) |
| Company | **Flow and capacity pages** (requests through seven stations with the reason when stuck and who is on it; slots per department with remaining time, queue with priority buttons, quota state per account, department switch with the admin's PIN) | **public first** (Unreleased) | `backend/firm/flow.py`, `backend/firm/capacity.py`, `frontend/src/views/FirmFlow.tsx`, `FirmCapacity.tsx`; area switch `AIWERKSTATT_FIRM_FLOW`; entry F2 of firm-blueprint.md; see [firm-flow.md](firm-flow.md) |
| Security | Roles admin/member/guest from one table, passkeys + authenticator codes + recovery codes, fresh confirmation per critical write, CSRF double submit, rate limits, TLS sidecar profile | **public first** (Unreleased) | the private side protects its dashboard with its own gate and passkeys; here `backend/firm/access.py`, `firm/auth.py`, `firm/webauthn.py`, `security_api.py` behind `AIWERKSTATT_FIRM` (area `security`), plan entry S1 (docs/sign-in-security.md) |
| Project book | Per-project status API for a site map | private | feeds one site's dashboard; see `docs/architecture.md` for the public pool API |
| Overlap guard | At most one open task per issue / duplicate protection | **closed (Unreleased)** | the issue watch core keeps at most one open task per `repo#number` (partial unique index); a second attempt becomes a follow-up note on the open task; see [issue watch](issue-watch.md) |
| Issue watch | **Issue watch core** — forge adapter (GitHub-compatible, polling with `If-None-Match`, rate-limit pause), one case per issue/PR, reporters by numeric id (trusted, runs alone; both off by default), ledger of every contribution with a daily reconcile, stages analysis → task → build → release → reply → close with an approval level per stage (default: every post needs a click), first-answer deadline with one escalation then one event, untrusted text fenced, odd cases always to a person | **public first** (Unreleased) | `backend/firm/issue_watch.py`, tables `issue_repos`, `issue_cases`, `reporters`, `reporter_ledger`, `issue_tasks`, `issue_drafts`, `issue_policy`; plan entry I1 of firm-blueprint.md; not yet: sandboxed analysis and the final reply with proof (I2), the view (I3), webhook |

## Public first

Company features (Chief agent, company view, knowledge, plans, issue and update watch) are designed and built in this public
product first; no private code is extracted. The plan and decisions are in [firm-blueprint.md](firm-blueprint.md).

## Deliberately private

Mac bridge and its waiting list, notification gateway (messaging agent), claim book and decision register, issue watcher
and trusted-reporter care, night watch and morning report, update watch, firewall/UniFi/Home Assistant brokers, mail-order
service, license tooling, site-map collectors and their signing, per-site token profiles (`oberboss`, `pi-slots`),
Pi/NAS load cards and load guard, host systemd units, vault bridge. Master-doc condensing for the vault, night report and mail-order flow (0.213.0, 0.226.0, 0.230.x), link register for service endpoints (0.217.0), release-train waits for a host's deploy (0.225.0), project book fields for the operator's projects (0.219.0–0.220.0). They depend on one operator's houses, hardware and
accounts; mirroring them would add personal infrastructure to a public, generic product.

## How to keep this current

On every change to the private side: add or update the row, mirror the generic part (translate the architecture, do not
copy), and run `python3 backend/scrub/scan.py .` before pushing.

| Related apps (`firm/related.py`, `/api/firm/related`, tile on `#/company`) | generic, no private counterpart | `docs/related-apps.md` |
