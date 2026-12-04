# Quota per provider account and the tier policy

Part of the company core ([firm-core.md](firm-core.md), blueprint [firm-blueprint.md](firm-blueprint.md) 4.2, plan entry Q2).
Builds on [provider accounts](provider-accounts.md) and on the rules of the [quota controller](quota-controller.md).

| Switch | Values | Default | What it turns on |
| --- | --- | --- | --- |
| `AIWERKSTATT_FIRM` | `on`, `off` | `off` | the company core as a whole |
| `AIWERKSTATT_FIRM_ACCOUNTS` | `on`, `off` | `on` | provider accounts (needed by the controllers) |
| `AIWERKSTATT_FIRM_QUOTA` | `on`, `off` | `on` | one controller per account instead of the single controller |
| `AIWERKSTATT_FIRM_TIERS` | `on`, `off` | `on` | the editable tier policy used by auto mode |

With the master switch off (the default) nothing of this runs: the single controller regulates the pool exactly as before,
auto mode uses its built-in ladder, the new routes answer 404 and no order ever waits on an account.

## One controller per account

With `AIWERKSTATT_FIRM_QUOTA` on, every provider account gets its own controller and the single controller stops
(`GET /api/quota` then reports `per_account: true`; the pool's slot switch is no longer moved by a controller). Every
controller uses the same rules as the single one: a target curve, a dead band of ±3 points with damping (one slot per step, a
fresh measurement and five minutes of rest), the priority reserve, the emergency brake at 95 %, a hand limit and the modes
`off` / `observe` / `on` (default `observe`, or the environment `QUOTA_CONTROLLER`). The kill file `quota-controller-OFF` in
the data folder switches every controller off at once.

**What is measured, per kind of account**

| Kind | Measurement | Curve |
| --- | --- | --- |
| `subscription` | the account's usage source (percent of the plan week and its reset), same adapters as the single controller | the plan week up to the reset reported by the source; 90 % twelve hours before it |
| `subscription` that counts per month (GitHub Copilot) | percent of the monthly budget as the CLI reported it: GitHub's budget for the person, or the account's `budget_credits` against the person's monthly consumption ([providers-copilot.md](providers-copilot.md#monthly-allowance)) | the calendar month (UTC) up to the reported reset, else the 1st of the next month; the goal lead scales like an API budget window |
| `api_key` | tokens of the current budget window from the usage ledger, in percent of the token budget (may pass 100) | the budget window (day, week or month, UTC); the goal lead scales with the window (12 h of a week = about 7 % of any window) |
| `local` | nothing | none; only its fixed `max_concurrent` applies |

An API key without a budget (`no_budget`), a plan without a readable source (`no_source`), a disabled account and an unlimited
pool without `max_build` are left alone: nothing is limited.

**Control variable: build slots of the account.** The controller sets a cap = how many build runs on this account may run at
the same time (between `min_build`, default 1, and the pool's build slots). Before the orchestrator starts a build order it asks
for the account's limit; an order whose account is at its limit waits in the queue, while the orders of every other account
keep starting. Running work is never stopped. Reviewer orders never wait on an account (review work has its own reserved
slots). The fixed `max_concurrent` of a local account and the controller's cap both apply; the smaller one wins.

**Priority reserve.** Urgent orders and issue work (a descriptor with `issue`) of the account that have waited at least 90 s
while every slot of the account is busy get one extra slot - never while the account runs ahead of plan; then the next slot
that frees up goes to them.

**Emergency brake and budget.** At 95 % the cap drops to the minimum. An API key at 100 % of its budget gets cap 0
(`budget_spent`): nothing new starts on that key, not even reserve work, until the next window begins. The same holds for a
monthly plan (Copilot) at 100 % of its budget, unless GitHub reports that paid additional usage is allowed (then the curve
still brakes, but the account is not stopped). Its card shows *left this month* in the plan's unit (`credits` in the view).

**Hand limit.** `PUT /api/firm/quota/<id>` with `hand_cap` sets an upper limit for the account's build slots. It stays until
the mode is set again (or `hand_cap: null`). The controller never regulates against the operator.

**observe never switches.** In `observe` the controller computes and logs what it would do (`observed_only` in its log, the
card shows the would-be cap) but no order ever waits because of it. Only `on` limits.

**Safety.** A source that stays unreadable longer than `max_age_s` (30 minutes) releases the cap instead of holding an old
one without any measurement; a state older than `max_age_s` (the loop stopped) is never enforced.

Files per account under `<data>/quota-accounts/<id>/`: `setting.json`, `state.json`, `history.jsonl` (one point every
10 minutes, 14 days), `log.jsonl` (switches, setting and hand-limit changes, tail of 400).

### API (admin only; no token profile reaches it)

| Route | Purpose |
| --- | --- |
| `GET /api/firm/quota` | every account: mode, state, curve, used/target/gap, cap/target/max, busy, waiting, reserve, hand limit, tokens of an API key, recent events (format `account-quota/1`) |
| `PUT /api/firm/quota/<id>` | `{mode?, hand_cap?, param?, reason?}`; every change is logged per account and as one audit line |

Interface: **Company › Quota per account** (`#/company/quota`): one card per account (curve, actual, state, mode, hand limit)
and the tier policy table. With the per-account controllers on, the single controller's card on the projects page is replaced
by a link.

## Tier policy

A task falls into one of five classes - `trivial`, `light`, `standard`, `hard`, `critical` - and the policy says which model
and effort each class gets, per provider. The defaults are auto mode's ladder (strongest to weakest model of the provider's
list; auto mode calls its top class `max` in the live view, the policy names it `critical`). The table `tier_policy` stores
only what an admin changed; removing a row returns the class to the default, and a stored model the provider no longer offers
falls back to the default instead of starting a run with a model that is gone.

Auto mode reads the policy for every task (new orders and follow-ups); the decision then says `(tier policy)` in its reason.
A model and effort chosen per task by the requester always win. The Chief (plan entry C1) will pick model and effort through
the same policy (`firm.tiers.pick`).

| Route | Purpose |
| --- | --- |
| `GET /api/firm/tiers` | classes and, per provider, its models, efforts and the effective rule per class (`source`: `default` or `policy`) |
| `PUT /api/firm/tiers` | `{provider, class, model, effort}`; the model and effort must be offered by the provider |
| `DELETE /api/firm/tiers` | `{provider, class}`: back to the default |

Every change is one line in the audit chain.

## Code and tests

`backend/quota_accounts.py` (controllers per account, reusing the pure rules of `quota_controller.py`), `backend/firm/tiers.py`
(policy, standard library only), `automode.policy_fn` / `automode.default_policy`, `Orchestrator.account_gate` /
`account_plant`, routes and the loop in `backend/app.py`, view `frontend/src/views/QuotaAccounts.tsx`.

- `cd backend && python3 -m unittest tests.test_quota_controller tests.test_tier_policy` - besides the single controller:
  parameters per kind, setting and hand limit, kill file, local accounts, idle states, reserve, budget spent, unreadable source,
  stale state, switch off, the orchestrator gate (only the braked account waits, reviewers never wait, a broken lookup lets the
  order through), the API, and a **two-account simulation**: two accounts share six build slots; the plan account that would run
  away is braked to its minimum while the API key behind its curve keeps running all its orders; in `observe` nothing is ever
  limited.
- `scripts/quota_rundgang.py` - walk-through of `#/company/quota` with fixtures (phone and wide, light and dark, layout check).
