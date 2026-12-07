# Blueprint: AIWerkstatt becomes a company

> **Status: blueprint with decisions taken (2026-12-01). Implementation follows the plan entries below; built so far: K1 company core ([firm-core.md](firm-core.md)), Q1 provider accounts ([provider-accounts.md](provider-accounts.md)), F1 company view ([firm-view.md](firm-view.md)), D1 decision register and request book ([firm-book.md](firm-book.md)), Q2 controller per account and tier policy ([quota-accounts.md](quota-accounts.md)), P1 plans in the app and P2 plans view ([firm-plans.md](firm-plans.md)), N1 night report and notifier ([notify.md](notify.md)), I1 issue watch core ([issue-watch.md](issue-watch.md)), E1 setup wizard, switch page and demo company ([firm-setup.md](firm-setup.md)), behind the master switch.**
> Plan draft: `aiwerkstatt-firma` (format `projectplan/2`), 39 entries (3 of them options), 226.5 plan hours (+ 11 h options).
> Baseline: AIWerkstatt 0.54.1.

## 1. Goal in one picture

AIWerkstatt today is a capable workshop: projects, a worker pool, a review flow, a quota controller, release and test
tooling. What it lacks is the *organisation around it*: someone who coordinates, remembers, watches and reports. The
goal is a **self-hosted AI company that anyone can set up in minutes**:

- A **Company view** shows the org chart: a **Chief** agent (the coordinator), the **Build** and **Review** departments
  with their slots, and the **watchers** (issue watch, update watch, release train, stall guard, quota controller,
  night report). Every running agent is clickable and opens its live feed.
- The Chief is **talked to in a chat**. It is driven by **events, not polling**, asks questions with **buttons**, and
  runs in one of three **modes**: off, observer (proposes, a human clicks), leading (acts within hard limits).
- **Quota per provider account**: subscription plans, API keys and local models each get a budget, a target curve,
  an emergency brake and a reserve; the Chief picks **model + effort per task** from an editable tier policy.
- **Knowledge**: markdown files with an index, lessons, a daily handover, searchable and editable in the UI, fed into
  every run as a bounded context pack.
- **Plans** (draft → approval, priority, waves), an **issue watch** for the operator's own repositories (trusted
  reporters, approval levels, a final reply only after the fix is released, 24-hour answer window), a **release train
  and gate per repo** (nothing unverified is published), an **update watch** for the operator's own host and containers
  (before/after check, maturity time, rollback) and a **night report**.
- **Safe by default**: secret washing everywhere, roles (admin, member, guest), passkey or TOTP as a second factor for
  write paths, no token on a command line, every feature switchable, a setup wizard with sensible defaults.
- AIWerkstatt stays **its own application**. The network map is the job of the separate sibling app; at most a link
  tile connects the two when both are installed.

## 2. Current state and gaps

"Private reference" means the maintainer's single-site control plane (host broker, fixed slots) and its private
dashboard; they are described generically here and are not part of this repository.

| Capability | Private reference | AIWerkstatt 0.54.1 | Gap |
| --- | --- | --- | --- |
| Build/review slots, rework to the parked session | build/review departments, AI-free runners | mirrored (0.49–0.50) | org chart view only |
| Worker pool, queue priority, remaining time | fixed slots, priority, ETA | mirrored (0.15–0.48) | none |
| Quota controller | weekly target curve, brake, reserve, credit limit for plan chains | one source, controls build slots (0.52) | **per provider account**, API-key budgets, tier policy, UI per provider |
| Model + effort per task | chosen by the coordinator per task | rule-based auto mode (0.10) | editable tier policy used by the Chief |
| Project plans | draft → approval, brakes, priority, waves, options, runway | CLI scripts `scripts/chain` (0.20–0.51) | **plans inside the app** (UI, approval, Chief drafts); pace per model, runway horizon (parity gaps) |
| Release train + gate | one train per repo, fixed commit, gate, stall watch, completeness | scripts (release check, branch check, security gate), publish button | **release train as a service + UI** for the operator's repos |
| Issue watch | analysis, approval levels, trusted reporters, ledger, deadlines, final reply after release, duplicate guard | app feedback intake only (0.42) | **missing** |
| Self-healing, stall guard | bounded retries, multi-axis stall guard | mirrored (0.14–0.44) | none |
| Decision register + request book | decisions, requests with acceptance proof | none | **missing** |
| Chief agent (permanent session) | long-running coordinator session, events, modes, handover, watchdog | external coordinator token only (0.14) | **missing** (runtime, chat, events, modes) |
| Chat with the chief | chat with buttons, state per message, model chip | none | **missing** |
| Knowledge / memory | memory files + topic index, master docs, handover, context pack, reading proof | per-project `knowledge.md`, read-only knowledge dirs, context pack, reading proof (0.17–0.29) | **store with index, revisions, UI editing, handover** |
| Update watch | collector, decision, fixed executor, before/after, maturity, kill switch | own one-click updater | **host/container update watch missing**; updater gaps (below) |
| Night report + notifications | nightly report, levels A–D | notify hooks via stdin only | **missing** |
| Service register | services announce themselves | none | internal register for the org chart |
| Security | passkeys for write paths, fresh confirmation, CSRF, audit chain | name + PIN, admin/member, leak scan, security gate, no secrets in argv | **second factor, guest role, fresh confirmation, audit chain, washing of new outputs** |
| Setup | — | one-click launcher, onboarding overlay | **wizard** for the company features |
| Languages | — | English only | **i18n** (en + de first) |
| Updater | standard: notice, one click, check before swap, backup, restart without data loss, switchable check, test bench | notice, one click, backup ref, health check, rollback, switchable check, 14 tests | **updates to branch head instead of the released tag; zip installs cannot update; no guard for running tasks** |

### Updater findings (to fix first, entry UP1)

1. `scripts/self-update.sh` fast-forwards to `origin/<branch>` (the branch head), not to the released tag. A user can
   receive commits that never passed the release gate. Target must be the latest **released tag**, verified like
   `promote.yml` verifies the archive.
2. The README's main install path is the release zip, which has no `.git`; the script aborts with "no git checkout".
   Zip installs need a git-free path (download the release archive, verify checksum and version, swap with backup).
3. The install starts while tasks run ("briefly interrupts running work"). It must wait for a drain or refuse.

## 3. Boundary: what moves from the private dashboard and what does not

The private dashboard combines a network/house map and a company part. Only the **company part** is rebuilt here,
generically and from scratch (no code copy: the private code is bound to one site's hosts, users and brokers).

| Moves into AIWerkstatt (rebuilt generically) | Stays out |
| --- | --- |
| Org chart, departments, services from a register | network topology, 3D, data paths, radio cell, firewall |
| Agents clickable with live feed | devices, rooms, home automation, energy, power outages |
| Request flow through stations, capacity, priority, slots on/off | site collectors and their signing, multi-house separation |
| Chat with the chief: questions with buttons, state per message, model/effort chip | voice input via a separate assistant (possible later with local speech recognition) |
| Updates view (generic: own host and opted-in containers) | update watch of two specific houses |
| Secret entry mask (write-only, fingerprint) | end-to-end secret chain to a specific host helper |
| Projects with timeline, plans, night reports | messaging gateway, one operator's notification chain |
| Issue watch view, decisions, requests | remote desktop of a specific computer |
| Knowledge viewer → knowledge with editing | vulnerability feed for network devices (sibling app) |
| Small attachments in the chat (images, text) | virus scanner on a specific storage host (optional later) |

**Sibling network-map app:** independent install, no shared login, no shared code, no dependency. Optional loose
link (entry E2): a "related apps" setting with name + URL shows a tile; the existing app feedback intake can receive
wishes from a sibling instance with an `app` token.

## 4. Target picture per area

### 4.1 Company view
- Route `#/company`: org chart (desktop tree, phone stacked list), Chief card (mode, model, last wake, open questions),
  departments Build and Review with slot tiles, watchers from the internal service register (name, purpose, state,
  last/next run, kill switch). Click on an agent → side sheet with the live feed (existing `/api/threads/<id>/live`).
- `#/company/flow`: each request moves through request → plan → build → review → release → live → accepted; red with
  reason and "who is on it".
- `#/company/capacity`: slots per department, quota per provider account, queue with priority buttons.

### 4.2 Quota per provider account
- Every credential becomes an **account**: `subscription` (usage source with percent + reset), `api_key` (token
  metering from runner usage events, budget per day/week/month; currency only from an optional user price table),
  `local` (no budget, concurrency only).
- Controller per account (generalised `quota_controller.py`): target curve, dead band, emergency brake, priority
  reserve (urgent, issue and review work), hand limit, modes off/observe/on, default observe.
- **Tier policy** (editable table): task class (trivial, light, standard, hard, critical) → model + effort per
  provider. The Chief and auto mode use it; the per-task override stays.
- Option Q3: fall back to another provider account when one is braked (default off).

### 4.3 Knowledge
- Source of truth: markdown files in a `knowledge` volume (portable, editable outside, compatible with the common
  agent memory format: front matter `name`, `description`, `metadata.type`).
- Kinds: `memory`, `lesson` (rule + why + how to apply), `handover` (daily), `project` (master document per
  project), `note`. An auto-maintained `INDEX.md` (≤ 150 lines) plus topic indexes.
- DB only as index: FTS5 search, links (`[[name]]`), backlinks; revisions as append-only copies; secret washing on
  every save (scrub rules; a finding blocks the save with a reason, never stores the value).
- UI: browse, search, read, edit, diff and restore revisions; admins edit, members read, guests no access.
- Context pack 2.0: per task the index, the project document and matching memories (≤ 12 KB, paths cited);
  reading proof per project (opt-in becomes a project setting).

### 4.4 Chief agent and chat
- The Chief is a system project `chief` with one perpetual thread. It **wakes per event batch** (debounced), resumes
  its session, handles the batch, sleeps. No permanent process, no polling by the model.
- Modes: `off`, `observer` (default: every write becomes a proposal card a human approves), `leading` (may file
  tasks, follow-ups and priority changes within budget). **Never**, in any mode: release, publish, plan approval,
  settings, users, providers, secrets, update install.
- Chat: messages with state (sent, seen, answered); each human message gets its own answer; question cards with
  option buttons; proposal cards; mode and model/effort chip; small attachments; phone first.
- Events: task done/failed/rework/escalated, review result, release gate, issue case, update result, quota
  thresholds, runway, stall, night report, human message. Exactly-once delivery with ack.
- Daily handover written by the Chief into knowledge; nightly compaction starts a fresh session seeded by the
  handover and the index. Lessons are proposed, an admin accepts them.

### 4.5 Plans
- The `projectplan/2` engine moves into the worker (CLI stays). Drafts → approval (admin + fresh confirmation),
  pause, withdraw, priority, waves (cross-plan dependencies exist), options, runway with a configurable horizon,
  pace per model (closes two parity gaps). The Chief writes drafts; humans approve.

### 4.6 Issue watch (own repositories)
- Forge adapter (GitHub-compatible API first; polling with ETag and rate-limit awareness, webhook optional).
- Case per issue/PR; **one open task per issue** (parity gap); reporters identified by **numeric id**; trusted flag
  per reporter; ledger of every contribution; deadlines (first answer, 24 h for trusted reporters).
- Stages: analyse → task → build → release → reply → close; approval level per stage (default: drafts only, every
  post needs a click; "trusted reporter runs alone" is a per-reporter switch).
- Issue text is untrusted data: fenced in prompts, analysis runs in a sandbox (read-only clone, no write token),
  "odd" cases (injection, money, legal, credentials, security reports) always go to a human.
- Final reply only with proof: the published version contains the fix (tag + file pattern check). AI footer.

### 4.7 Release train and gate per repo
- Repo register (project ↔ repo, kind none/tag/release/image), gate definition (review-runner steps, leak scan,
  security gate, branch check), one train per repo pinned to a commit, version assigned at merge (`Unreleased` →
  version), tag exactly the gated commit, pre-release → verify the published asset → promote to latest, completeness
  of announced delivery forms, stall event after 2 h. Nothing is published without a green gate on that commit.

### 4.8 Update watch (own host)
- Inventory: the AIWerkstatt stack plus containers the operator opts in (label `aiwerkstatt.watch=1` or a registered
  compose project). Registry check: newer digest of the same tag or newer semver tag.
- Maturity time (default 3 days), maintenance window, mode per item: observe (default) or apply.
- Before/after check: health status, HTTP probe, restart count, log error rate. Apply through the updater sidecar
  (pull, recreate in the same compose project); rollback to the previous digest; kill switch.
- Option U2: OS packages report-only via a small host helper that writes a JSON report into a drop folder.

### 4.9 Night report and notifications
- Scheduled report: tasks, releases, issues (overdue first), updates, quota, heals/stalls, open questions, decisions
  due. Stored as a knowledge document and shown in the UI. Each source registers a section (no hard coupling).
- Notifier adapter (webhook, push service, SMTP, none) with levels A (immediately), B (bundled in daytime), C (report
  only), D (counted), quiet hours.

### 4.10 Security
- Roles admin, member, guest (read-only). Passkeys (WebAuthn) when served over HTTPS or localhost; TOTP as fallback.
- Fresh confirmation for critical writes (bound to action and body hash, single use, 120 s).
- CSRF, rate limits, audit log as an append-only hash chain. Optional TLS sidecar profile for LAN use.
- Secret washing for every new output (chat, live feed, knowledge, notifications, reports). Write-only entry mask for
  credentials (fingerprint only, never echoed). Static "no secret in argv" guard extended to new code.

### 4.11 Setup
- First-run wizard: admin + second factor, providers, company mode, quota defaults, forge account, repositories,
  notifications. Every feature has a switch; defaults are safe (Chief observer, issue drafts only, update observe,
  quota observe). Demo mode shows the company with demo data and no key.

## 5. Architecture decisions (recommendations)

| # | Decision | Recommendation |
| --- | --- | --- |
| AD-1 | Rewrite or evolve | **Evolve in place.** Pool, runner, providers, review flow and quota are solid and tested (516 backend tests). Rebuild only the frontend shell (one 1700-line component today). |
| AD-2 | Where the company logic lives | New package `backend/firm/` (standard library, English, adapters for source, notifier, forge, executor). |
| AD-3 | Background work | New long-lived container `firm` (same image, own entrypoint) runs schedulers (plans, issue poll, update check, night report, event dispatch). Loops move out of `import app`, which also ends the known test flakiness from background threads. SQLite stays (WAL, busy timeout). |
| AD-4 | Chief runtime | Reuse the agent-runner session driver: system project `chief`, wake per event batch, resume via the persisted session store, nightly compaction from the handover. Scoped token profile `chief` delivered as a file, plus a small in-runner CLI `aiw`. |
| AD-5 | Chief without an agent CLI | Native tool loop in the runner for plain provider APIs (messages API, OpenAI-compatible chat, Gemini; local models via OpenAI-compatible endpoints). Tools = the Chief API, no shell. Builders keep the agent CLIs. |
| AD-6 | Knowledge source of truth | Markdown files; DB only as index. Portable, backup-friendly, compatible with existing knowledge dirs. |
| AD-7 | Quota model | Account per credential; controller per account; slots routed by the project's account. |
| AD-8 | Plans | Engine into the worker; CLI stays for scripting; approval only by humans. |
| AD-9 | Issue watch | Polling first (works behind NAT); drafts by default; posting only through the watcher with the forge token. |
| AD-10 | Update watch | Opt-in containers only, observe by default; apply through the existing updater sidecar; no new socket surface beyond pull/recreate that the proxy already allows. OS packages report-only. |
| AD-11 | Rollout | Everything behind `AIWERKSTATT_FIRM` (default off) and per-feature switches until the full acceptance; then default "on, observer". Each entry still ships through the release train. |
| AD-12 | Parity private ↔ public | **Public first for company features**: new generic logic lands here; the private side may later vendor pinned `backend/firm/` modules behind its own adapters (separate plan). Parity stays in `docs/parity-inventory.md`, plus shared contract fixtures for pure logic (quota curve, plan validation). |
| AD-13 | Languages | i18n with English source and German first; four more languages as an option. |

## 6. Data model (new tables)

`firm_events` (id, kind, payload, created, delivered_at, acked_at) · `service_register` (name, title, purpose, state,
last_run, next_run, switch) · `audit_log` (id, ts, actor, action, target, hash, prev_hash) · `chat_messages` (id,
author human|chief|system, body, reply_to, state, attachments, created) · `chief_questions` (id, message_id, options,
answer, answered_by, expires) · `chief_proposals` (id, action, payload, state, decided_by) · `decisions` (id, topic,
key, state, text, source, author) · `requests` (id, quote, project, state, acceptance_proof) · `knowledge_index`
(uid, path, kind, title, rev, updated_by, fts) + `knowledge_links` · `plans` (name, json, state, sha, approved_by) +
`plan_entry_state` · `provider_accounts` (id, provider, kind, budget, window, source) + `usage_ledger` ·
`tier_policy` · `repos` (project, remote, release_kind, gate) + `release_trains` · `issue_cases`, `reporters`,
`reporter_ledger` · `watch_items` (container, image, digest, candidate, mature_at, mode, state) + `watch_runs` ·
`night_reports` · `user_factors` (passkeys, totp).

## 7. Containers and rights

| Container | Role | Rights |
| --- | --- | --- |
| `web` | UI, API, DB | unchanged; Docker only via the proxy |
| `firm` (new) | schedulers, event dispatch | same image and data volume; no Docker access except through the proxy for update checks |
| `agent-runner` (per run) | builders, reviewers, Chief wakes | unprivileged; the Chief gets only the `chief` token file |
| `updater` | own updates, update-watch apply | proxy only; compose projects mounted read-only on opt-in |
| `dockerproxy` | minimal Docker API | unchanged surface |
| `tls` (optional profile) | HTTPS for passkeys on the LAN | none |

Token profiles: new `chief` (read all, file tasks/follow-ups, priority, plan drafts, questions/proposals; never
release, publish, approve, settings, users, providers, secrets, update). Forge token: issues read/write and contents
read only for watched repos.

## 8. Milestones and release steps

1. **M0 Foundation:** UP1, B0, G1, K1, S1, S2, D1.
2. **M1 Company MVP:** F1, Q1, Q2, M1–M3, C1, C3, C4 → Z1 interim acceptance.
3. **M2 Watchers:** P1–P2, R1–R2, I1–I3, U1, U3, N1, F2, C2.
4. **M3 Ready for everyone:** E1, E2, A1 security review, A2 docs, A3 screenshots, A4 full acceptance, A5 release with
   the default switch flipped (only after the maintainer's decision).

Every entry: English, no host or personal names, leak scan clean, CHANGELOG under `Unreleased` (the release train
assigns the version), layout duty for visible changes, tests for every new path, parity row.

## 9. Plan entries

| ID | Title | Model / effort | h | Depends on |
| --- | --- | --- | --- | --- |
| UP1 | Updater to the updater standard (released tag, zip installs, drain) | opus / high | 6 | — |
| B0 | Blueprint into the repo after the maintainer's decisions | sonnet / low | 1 | — |
| G1 | Frontend shell: split, hash router, navigation, i18n en+de, language checker | sonnet / high | 8 | B0 |
| K1 | Company core: event bus, service register, audit chain, `firm` worker, master switch | opus / high | 8 | B0 |
| S1 | Roles + second factor (passkey, TOTP), fresh confirmation, CSRF, TLS profile | opus / high | 10 | K1 |
| S2 | Secret washing for new outputs, write-only credential mask, argv guard | sonnet / high | 4 | S1 |
| D1 | Decision register + request book | sonnet / high | 6 | K1 |
| Q1 | Provider accounts, usage sources, token metering, budget windows | sonnet / high | 8 | K1 |
| Q2 | Controller per account, tier policy, reserve, card per provider | opus / high | 8 | Q1, G1 |
| Q3 | Option: fallback to another provider account | sonnet / medium | 4 | Q2 |
| M1 | Knowledge store: files, kinds, index, FTS5, revisions, washing, import/export | opus / high | 8 | K1, S2 |
| M2 | Knowledge view: search, read, edit, diff/restore, backlinks | sonnet / high | 6 | M1, G1 |
| M3 | Context pack 2.0 + reading proof per project | sonnet / medium | 4 | M1 |
| F1 | Company view: org chart, agents with live feed, services | sonnet / high | 8 | G1, K1 |
| C1 | Chief runtime: wake per event batch, resume, compaction, modes, `chief` token, `aiw` CLI | opus / high | 10 | K1, D1, M1, Q2 |
| C2 | Chief without an agent CLI: native tool loop | opus / high | 8 | C1 |
| C3 | Chat with the chief: state per message, question buttons, proposals | sonnet / high | 8 | C1, G1, S1 |
| C4 | Events to the chief, daily handover, lesson proposals | sonnet / high | 6 | C1 |
| F2 | Flow and capacity views | sonnet / high | 6 | F1, D1, Q2 |
| P1 | Plans in the app: engine in the worker, approval, pace per model, runway horizon | sonnet / high | 8 | K1 |
| P2 | Plans view: drafts, dependencies, timeline, simulation, approval | sonnet / high | 6 | P1, G1, S1 |
| P3 | Option: stop with a reserved slot, stage "now" | sonnet / medium | 3 | P1 |
| R1 | Release train per repo as a service | opus / high | 10 | K1 |
| R2 | Releases view | sonnet / high | 5 | R1, G1, S1 |
| I1 | Issue watch core: forge adapter, cases, duplicate guard, reporters, ledger, deadlines, stages | opus / high | 10 | K1, D1 |
| I2 | Issue watch flow: sandboxed analysis, urgent task, proven final reply, close | opus / high | 8 | I1, R1, C1 |
| I3 | Issue watch view | sonnet / high | 6 | I1, G1, S1 |
| U1 | Update watch core: inventory, registry check, maturity, before/after, apply, rollback | opus / high | 10 | K1, UP1 |
| U2 | Option: OS packages report-only | sonnet / medium | 4 | U1 |
| U3 | Updates view | sonnet / high | 5 | U1, G1, S1 |
| N1 | Night report + notifier with levels A–D | sonnet / high | 6 | K1, D1 |
| E2 | Loose link to the sibling network-map app | sonnet / low | 1.5 | F1 |
| Z1 | Interim acceptance M1 | sonnet / high | 3 | F1, C3, C4, M2, Q2, S2 |
| E1 | Setup wizard, switches, defaults, demo company | sonnet / high | 6 | Z1, F2, P2, R2, I3, U3, N1, E2 |
| A1 | Security review against the code | opus / high | 5 | C2, I2, U1, R2, P2, E1 |
| A2 | Docs, README, parity inventory | sonnet / medium | 4 | E1 |
| A3 | README screenshots | sonnet / medium | 4 | A2 |
| A4 | Full acceptance | sonnet / high | 4 | A1, A3 |
| A5 | Release, default switch (after decision), update probe from the previous version | sonnet / medium | 2 | A4 |

Sum: 226.5 plan hours (mandatory), 11 h options (Q3, P3, U2); validated with the plan checker (dry run: 126.5 h with 5 slots).

## 11. Risks

- Scope: 225 h is a large plan; milestones keep it shippable, everything stays behind switches.
- The Chief can burn quota: per-day budget, observer default, its own account in the controller.
- Issue text injection: untrusted fencing, sandboxed analysis, human for odd cases, drafts by default.
- Update watch can break foreign containers: opt-in, observe default, before/after check, rollback.
- Passkeys need a secure context: TOTP fallback, TLS profile, documented.

## 12. Decisions

Decided on 2026-12-01. The maintainer delegated the eleven open questions; all recommendations were accepted, with one refinement (item 10).

1. Dark launch behind `AIWERKSTATT_FIRM` until A4, then default "on, observer": **yes**.
2. Public first, no extraction of private code in this plan: **yes**.
3. Leading mode files tasks and sets priority, never approves plans, releases or publishes: **yes**.
4. Languages en + de now, four more as an option: **yes** (every user-facing string through i18n from day one).
5. Cost display in tokens and percent of budget, currency only from an optional user price table: **yes**.
6. Update watch: opt-in containers, observe by default, OS packages report-only: **yes**.
7. Issue watch: drafts by default, per-reporter "runs alone": **yes**.
8. Second factor: passkey (HTTPS or localhost) with TOTP fallback and optional TLS sidecar: **yes**.
9. Sibling network-map app: link tile plus existing feedback intake only: **yes**.
10. Naming: "Company" and "Chief" in English; **German UI uses "Firma" and "Chef"**.
11. UP1 first: **yes**. It is entry 1 of the plan with priority 1 and runs as soon as the plan is approved.
