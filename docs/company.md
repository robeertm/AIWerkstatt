# Your AI company: overview

AIWerkstatt started as a workshop (projects, tasks, agents in containers). With the company switch on it also behaves like a
small self-hosted AI company: a **Chief** you talk to, **Build** and **Review** departments, **watchers** for your repositories
and containers, a shared **knowledge** folder, **plans** that carry work across several tasks, a **night report** and a
**quota controller** per provider account. This page is the map; each part has its own page.

Everything is behind switches with safe defaults. With `AIWERKSTATT_FIRM=off` the app behaves exactly as before.

## What you get

| Part | What it does | Page |
| --- | --- | --- |
| Chief | One chat that turns a sentence into distributed work; observes and proposes, or leads within a daily budget | [chief.md](chief.md) |
| Company view | Org chart: Chief, departments with their slots, watchers with their state, emergency stop per service | [firm-view.md](firm-view.md) |
| Knowledge | Plain markdown files (memory, lessons, handovers, project documents) with search, history and restore | [knowledge.md](knowledge.md) |
| Plans | Larger goals split into tasks with dependencies, a runway and a release task | [firm-plans.md](firm-plans.md), [chain.md](chain.md) |
| Issue watch | Cases for issues of your repositories, trusted reporters, analysis, drafts, every post needs a click by default | [issue-watch.md](issue-watch.md) |
| Release train | Gate, tag, pre-release, verification of the published archive, then the latest marker | [release-train.md](release-train.md) |
| Update watch | Keeps containers you opted in current, with a before/after check and rollback | [update-watch.md](update-watch.md) |
| Night report | One report per day from every part, tickable in the app | [night-report.md](night-report.md) |
| Accounts and quota | Every credential is an account with a budget window; a controller keeps the spend on a target curve | [quota-controller.md](quota-controller.md), [quota-accounts.md](quota-accounts.md) |
| Sign-in security | Roles (admin, member, guest), passkeys, authenticator codes, fresh confirmation for critical changes | [sign-in-security.md](sign-in-security.md) |

## Setting it up

Admins open the **setup wizard** (and later the switch page under *Settings*). It offers three modes: `off`, `simple` (company
on, the Chief observes, watchers stay off until switched on) and `full` (everything on, still nothing acts without a click).
A demo company can be loaded to look around. Details, the safe defaults and the emergency stop are in
[firm-setup.md](firm-setup.md); the switches themselves in [firm-core.md](firm-core.md).

## Limits, stated plainly

* The Chief **never** releases, publishes, approves a plan, changes settings, users, providers or secrets, or installs an
  update. Those actions do not even exist for it as proposals. Releases go through the release train and a person's approval.
* The update watch only touches your own AIWerkstatt stack (shown, never applied), containers with the label
  `aiwerkstatt.watch=1` and compose projects an admin registered. Every other container is invisible to it.
* The issue watch never posts without the approval level you set per stage (default: every post needs a click). Issue text is
  fenced as outside text and analysed read-only, without a forge token or shell.
* The quota controller starts in `observe` and only logs what it would do.
* Passkeys need a secure context (HTTPS or localhost); the optional TLS sidecar covers a LAN address.

The threat model and the findings table are in [security.md](security.md), section "Company features". What exists on the
private side and what is built here first is tracked in [parity-inventory.md](parity-inventory.md).
