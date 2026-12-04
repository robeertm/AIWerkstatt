# Provider accounts and token metering

Part of the company core ([firm-core.md](firm-core.md), blueprint [firm-blueprint.md](firm-blueprint.md) 4.2, plan entry Q1).
Everything here sits behind `AIWERKSTATT_FIRM=on` and the area switch `AIWERKSTATT_FIRM_ACCOUNTS` (default on). With the master
switch off the routes answer 404, the orchestrator hook does nothing and no table is created: the app behaves as before.

## What an account is

Every credential source is one **account** (`provider_accounts`):

| Kind | Meaning | Consumption comes from | Budget |
| --- | --- | --- | --- |
| `subscription` | a plan (sign-in token) | the existing usage sources of the quota controller (`planlimit`, `file`; field `source`) | the plan's own percent and reset; GitHub Copilot counts per calendar month (`plan_window: month`) and may get an own monthly budget `budget_credits` |
| `api_key` | a key billed per token | the runners' usage files, counted here | optional token budget per `day`, `week` or `month` |
| `local` | a model on your own machine | nothing is counted against a budget | none, only `max_concurrent` (optional) |

An account stores **where** its credential sits (`secret_ref`), never the credential: `legacy` = the provider-wide key or token
of the provider page (what the app has always used), `own` = a secret kept for this account (`account:<id>:key|oauth` in the
secret store, never returned by any route, never written to the audit chain). Fields that do not apply to a kind are dropped on
save (a plan has no token budget, a local model no source).

`budget_credits` (whole number, 1 to 10^9, or empty) is the monthly budget of a plan that counts per month (GitHub
Copilot), in the plan's own unit (AI credits, or premium requests on the legacy billing). Use it when the company shares
one pool and GitHub reports no personal budget: *left this month* is then this budget minus the person's monthly
consumption the CLI reports. It is dropped for every other kind and provider ([providers-copilot.md](providers-copilot.md)).

## How a Chief run uses the account

Three more fields decide how a run of the Chief works on this account (builders always use the agent CLI):

| Field | Values | Meaning |
| --- | --- | --- |
| `runtime` | `cli` (default), `api` | `cli` = the provider's agent CLI, as before; `api` = the native tool loop over the provider's HTTP API ([chief-runtime.md](chief-runtime.md#without-an-agent-cli)) |
| `api_form` | `auto` (default), `messages`, `chat`, `responses`, `gemini` | the API shape; `auto` = the provider's own (claude: messages, codex: chat, gemini: gemini) |
| `endpoint` | empty (default) or an `http(s)` address | your own endpoint, for example a local model server; no user name, password, query or fragment; at most 300 characters |

`runtime=api` is refused for a `subscription` account (a plan sign-in works only with the agent CLI) and for a provider without
a natural form unless `api_form` is set. The key of a `local` account is never sent to its endpoint. Existing accounts keep
`cli` after the update.

## Migration (no change of behaviour)

On the first `GET /api/firm/accounts` every connected provider becomes one account with `secret_ref=legacy` and no budget:
sign-in token → `subscription`, key only → `api_key`, no credentials needed (demo, local) → `local`. A provider that already has an
account is skipped, so running it again changes nothing. Projects that have chosen nothing run on the first enabled account of
their provider, which carries the legacy credentials: the run gets exactly the environment it got before.

## Metering

A runner writes one usage file per finished session (`provider`, `model`, `input_tokens`, `output_tokens`, `account`, `at`). The
web app folds each file exactly once into `usage_ledger` (the file name is the unique key), so reading twice never counts twice and
the history stays when files are removed. Input tokens are fresh input plus cache writes; cache reads are not new tokens and are
left out. A session is counted when it ends.

Which account a run is booked on: the account named in the file (set from the environment `WK_ACCOUNT` that the orchestrator gives
the runner) if it still exists, else the project's choice, else the first enabled account of the provider, else none.

Windows are calendar windows in UTC: `day` from 00:00, `week` from Monday 00:00, `month` from the 1st. A new window counts from zero by
itself; nothing is deleted or reset. `pct` = tokens of the window / budget, shown past 100 as well (state `over`).

**Currency.** Only from the optional price table (`PUT /api/firm/prices`: model name or prefix, price per million input and output
tokens, currency). It is empty by default, nothing is built in, and the cost a provider tool reports is never used. A model without a
price makes the figure `partial`; mixed currencies are never added.

## Projects choose their account

`PUT /api/firm/projects/<id>/account` with `{"account": "<id>"}` (or `null` for the default). The account must belong to the project's
provider. A disabled or deleted account falls back to the default. An account with `secret_ref=own` but no stored credential falls
back to the provider-wide credential (the run never fails because of a missing own secret); the listing shows `has_secret`.

## API (admin only; no token profile reaches it)

| Route | Purpose |
| --- | --- |
| `GET /api/firm/accounts` | accounts with usage of the current window, percent, state, cost (if priced), `has_secret` (yes/no), price table, project choices; migrates and counts new runs first |
| `POST /api/firm/accounts` | create `{provider, name, kind, window?, source?, budget_tokens?, budget_credits?, max_concurrent?, runtime?, api_form?, endpoint?}` |
| `PATCH /api/firm/accounts/<id>` | change name, kind, budget, budget_credits, window, source, max_concurrent, enabled, runtime, api_form, endpoint |
| `DELETE /api/firm/accounts/<id>` | remove (its ledger rows stay) |
| `PUT` / `DELETE /api/firm/accounts/<id>/secret` | store or remove the account's own credential (`{mode, value}`, same format check as the provider page) |
| `PUT /api/firm/projects/<id>/account` | choose the account of a project |
| `PUT` / `DELETE /api/firm/prices` | price table |

Every change is one line in the audit chain (the actor name is reduced to the characters the chain accepts). Code:
`backend/firm/accounts.py` (standard library only), routes and the orchestrator hook in `backend/app.py`,
`Orchestrator.account_fn` in `backend/orchestrator.py`. Tests: `python3 -m unittest tests.test_provider_accounts`.

The controller per account, the tier policy and the card per account are described in [quota per account](quota-accounts.md)
(plan entry Q2).
