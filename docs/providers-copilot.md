# GitHub Copilot as a provider

For people whose employer gives them **GitHub Copilot Business or Enterprise** (often a company account with single
sign-on, no password of its own) or who have a personal Copilot plan. Runs use the plan's **monthly allowance**; there
is no separate per-use key and nothing is billed through AIWerkstatt.

- **CLI:** `copilot` (GitHub Copilot CLI, pinned in the agent-runner image, never updates itself inside a run).
- **Sign in:** ⚙️ Providers → GitHub Copilot → **Sign in with GitHub**. Alternative: a fine-grained personal access token
  with the *Copilot Requests* permission.
- **Models:** *Copilot Auto* (GitHub picks the model) always works; the models your organization allows can be added by
  an admin, and models runs really used are offered on their own.
- **Allowance:** *left this month* from the numbers the CLI itself reports, a monthly curve in the quota controller and a
  hard stop before the allowance is used up.

## Which way and why

| Way | Verdict |
|---|---|
| **Copilot CLI** (`copilot -p`, documented programmatic mode) with its own **device-code sign-in** | ✅ **Used.** Official, documented, works headless, signs in through the company's normal single sign-on on GitHub's own page, counts against the person's normal Copilot allowance. |
| Fine-grained personal access token with *Copilot Requests* | ✅ Offered as the alternative (documented token type of the CLI). Some companies with managed accounts do not allow personal tokens; then the sign-in above is the way. |
| GitHub Models (inference API) | ❌ Retired by GitHub (July 2026). |
| The editor's token, the keychain, or Copilot's internal chat endpoints | ❌ **Never.** Not documented for third parties, against the terms, and it would act as another client. AIWerkstatt does not read tokens from editors or keychains and does not call Copilot endpoints itself. |

How the parts fit:

1. **Sign-in.** The app starts the unmodified CLI (`copilot login --device-code`, documented for machines without a
   browser) in a short-lived helper container with a throw-away home folder. The CLI prints GitHub's verification page
   and a one-time code; the app shows both. The person opens the page, enters the code and confirms; the company's
   single sign-on runs there, on GitHub, as it always does. When the CLI reports success, the token it stored in its
   throw-away folder (documented setting `storeTokenPlaintext`; a container has no keychain) travels to the app
   one-time-pad encrypted, is stored encrypted like every other credential (`secret_box`) and the folder is deleted.
2. **Check.** Right after signing in the app sends one tiny prompt (`Reply with the single word OK.`, no tools,
   `--max-ai-credits 30`). Its answer tells apart: works, sign-in invalid or expired, single sign-on not authorized for
   the token, no Copilot seat, organization policy blocks the CLI, allowance used up, network or certificate problem.
3. **Runs.** Each message of a run is one `copilot -p … --output-format json` call with a stable `--session-id`, so the
   conversation continues across messages and across runs. The token reaches the CLI only through its documented
   variable `COPILOT_GITHUB_TOKEN` (never in argv, never in a log) and `--secret-env-vars` removes it from the
   environment of every shell command the agent runs. The CLI's built-in GitHub MCP server (which would act on GitHub as
   the signed-in person) stays off unless `AIWERKSTATT_COPILOT_GITHUB_MCP=1`.

## Sign in (no terminal)

1. **⚙️ Providers → GitHub Copilot → Sign in with GitHub.**
2. A large code appears, with **Copy** and **Open GitHub ↗**. Open the page, paste the code, confirm.
   If your company uses single sign-on, GitHub asks you to sign in there first; if it lists your organization with an
   **Authorize** button, press it.
3. Nothing else to do: the window notices the sign-in by itself, runs the check and shows the result in plain words.

| You see | What it means, what to do |
|---|---|
| *The code has expired* | Codes last a few minutes. Press *Try again*. |
| *The sign-in was cancelled on GitHub* | You (or the page) declined. Press *Try again*. |
| *Single sign-on is not authorized for this sign-in* | Sign in again and press *Authorize* next to your organization on GitHub's page (or grant it later under GitHub → Settings → Applications → *Authorized OAuth Apps*). |
| *Your organization does not allow the Copilot CLI* | The admin enables the policy *Copilot CLI* (see below). |
| *No Copilot seat on this account* | The account has no Copilot licence (yet); ask the admin. |
| *The monthly allowance is used up* | It resets on the 1st of the month (00:00 UTC), or the admin allows paid additional usage. |
| *GitHub cannot be reached* | Network, proxy or certificate: see *Behind a company proxy*. |
| *Signed in, but the CLI kept no token* | Use the alternative: a fine-grained token (below). |

**Alternative: fine-grained token.** github.com → Settings → Developer settings → *Fine-grained tokens* → new token,
permission **Copilot Requests** (account permissions), resource owner = your account. Paste it under *Use a token
instead*. Classic tokens (`ghp_…`) do not work with the CLI and are refused with that reason.

**GitHub Enterprise Cloud with data residency** (`https://<name>.ghe.com`): set the address under *Company settings*
before signing in; sign-in, check and runs then go to that host (`--host`, `COPILOT_GH_HOST`).

## Models

GitHub decides which models a company may use, and that list changes, so it is not built into the app.

- **Copilot Auto** (`copilot-auto`, the CLI's `--model auto`) always works and is the default.
- An admin lists the model ids the organization allows under *Company settings → Models* (comma or space separated, as
  shown by `copilot` → `/model` or in the organization's Copilot settings). They are offered in the model choice; the
  app's own *Auto* does not rank them.
- Models runs really ran on (reported by the CLI) are added by themselves.

A model the organization does not allow fails the run with the CLI's policy message; the check tells it in plain words.

## Monthly allowance

What counts: every prompt of a run, including the agent's tool steps and background work, uses the plan's allowance —
**AI credits** on GitHub's current billing (tokens priced per model; a Business seat includes 1,900, an Enterprise seat
3,900 credits per month, pooled at the company), or **premium requests** on the legacy billing (one prompt × the model's
multiplier). The allowance resets on the **1st of the month, 00:00 UTC**.

Where the numbers come from: **only from the CLI.** Each prompt reports the account's quota (`session.quota_observation`
of the CLI's documented event schema) and its own consumption (`--usage-output-file`). AIWerkstatt never asks GitHub's
billing API and never estimates credits from tokens. The card *Left this month* and the controller use one of three
bases:

| Basis | When | *Left this month* |
|---|---|---|
| **plan** | GitHub reports a personal budget for this person (entitlement, consumed, reset) | entitlement − consumed, in percent of the entitlement |
| **own budget** | Only the person's monthly consumption is known (the company shares one pool) and an admin set **Monthly budget** on the account | budget − consumed |
| **usage only** | Only consumption is known, no budget set | consumption only, no percent; the controller has nothing to brake on |

**Brake before the end.** A Copilot account (company mode, `docs/quota-accounts.md`) runs the controller's curve over the
calendar month instead of a week: ahead of the curve it starts fewer runs, behind it more. At 100 % of the budget the
account goes to *budget spent* and nothing new starts until the reset — unless GitHub reports that paid additional usage
is allowed (then the curve still brakes, but work may go on). On top, every run gets an AI-credit cap
(`--max-ai-credits`): what is left of the month (at least 30, the CLI's smallest cap), or
`AIWERKSTATT_COPILOT_MAX_CREDITS_PER_RUN` if that is lower. The CLI's cap is soft: one reply in progress may pass it.

Each run's credits also land in the usage file of the run (`ai_credits`, `premium_requests`).

## Behind a company proxy

The provider CLIs inside the runner containers understand the usual proxy variables, and a proxy that inspects HTTPS
needs the company's root certificate. Set them for the **web** container (`.env`, see `docker-compose.yml`); the app
passes them on to every agent run and every sign-in or check helper:

| Variable | Meaning |
|---|---|
| `HTTPS_PROXY`, `HTTP_PROXY` | Proxy address, e.g. `http://proxy.example:3128` (user and password in the address stay in the environment, never in argv or a log). |
| `NO_PROXY` | Hosts reached directly. `docker-compose.yml` always adds `dockerproxy,localhost,127.0.0.1`. |
| `AIWERKSTATT_EXTRA_CA_FILE` | Path **inside the web container** of a PEM file with the company root certificate(s); mount it read-only (example in `docker-compose.yml`). It is added to the system roots (`NODE_EXTRA_CA_CERTS`), never instead of them. |

*Company settings → Network* shows whether a proxy and a certificate are set and whether the certificate file is a
readable PEM file (no addresses, no certificate text). If the check says *GitHub cannot be reached* although the
internet works, the certificate is the usual cause (the CLI's own wording is *Authentication token found but could not
be validated*).

Hosts the CLI needs (for the proxy allow list): at least `github.com` (or your `*.ghe.com`), `api.github.com` and
`*.githubcopilot.com`; the CLI's own `copilot help network` and GitHub's network documentation have the current list.

## For the company's GitHub admin

Nothing unusual has to be enabled — these are the normal switches for using the Copilot CLI:

1. **A Copilot Business or Enterprise seat** for the person.
2. **Policy *Copilot CLI* enabled** for the organization (organization settings → Copilot → Policies / AI controls →
   *Copilot CLI*); on Enterprise also allowed at the enterprise level.
3. **Models** the organization allows (Copilot → Models). The app lists them; *Copilot Auto* works with any selection.
4. **Paid additional usage** (*AI credits paid usage* / premium request overage policy) and budgets, as the company
   wants. Off = runs stop when the allowance is used up.
5. **Single sign-on:** nothing to change; the person authorizes the sign-in for the organization once.
6. **Only if personal tokens are wanted:** fine-grained tokens with *Copilot Requests* allowed by the organization's
   personal access token policy. Not needed for the sign-in with the code.
7. **Proxy allow list** for the hosts above, if the network restricts outgoing traffic.

## Settings

| Setting | Where | Default |
|---|---|---|
| Company address (`https://<name>.ghe.com`) | Providers → GitHub Copilot → Company settings | empty = github.com |
| Allowed models | same | none (Copilot Auto only) |
| Monthly budget (credits) of the account | same (company mode with accounts), or the account's `budget_credits` | empty |
| `AIWERKSTATT_COPILOT_MAX_CREDITS_PER_RUN` | `.env` | empty |
| `AIWERKSTATT_COPILOT_GITHUB_MCP` | `.env` | empty = off |
| `HTTPS_PROXY`, `HTTP_PROXY`, `NO_PROXY`, `AIWERKSTATT_EXTRA_CA_FILE` | `.env` | empty |

API (admin only): `PUT /api/providers/copilot/settings` `{"host": "", "models": ["…"]}`; the provider list
(`GET /api/providers`) carries a `copilot` block with host, models, learned models, the month and the network state.
Sign-in and check use the same routes as the Claude subscription (`/api/providers/copilot/signin…`, `/probe`).

## Limits and risks

- **Read-only issue analysis** is not offered with Copilot (the CLI's read-only mode is not proven here); the issue watch
  refuses to start it on this provider.
- The check prompt and every run use credits from the person's allowance (the check: a few credits at most, capped at 30).
- The CLI's JSON output and quota events are taken from its documented schema; if GitHub changes them, *left this
  month* shows *not reported yet* and runs keep working.
- The runner image grows by the CLI (about 230 MB download, about 300 MB unpacked, done once at image build).
- If GitHub stops writing the token into the throw-away folder, the sign-in ends with *Signed in, but the CLI kept no
  token*; the fine-grained token still works.

## Sources

- Copilot CLI authentication (device code, token types, `COPILOT_GITHUB_TOKEN`, `storeTokenPlaintext`):
  https://docs.github.com/en/copilot/how-tos/copilot-cli/set-up-copilot-cli/authenticate-copilot-cli
- Copilot CLI command and programmatic reference (`-p`, `--output-format json`, `--session-id`, `--max-ai-credits`,
  `--usage-output-file`, `--secret-env-vars`, environment variables):
  https://docs.github.com/en/copilot/reference/copilot-cli-reference/cli-command-reference ·
  https://docs.github.com/en/copilot/reference/copilot-cli-reference/cli-programmatic-reference
- Administering the Copilot CLI (policies): https://docs.github.com/en/copilot/how-tos/copilot-cli/administer-copilot-cli-for-your-enterprise ·
  https://docs.github.com/en/copilot/concepts/policies
- Plans and included allowance: https://docs.github.com/en/copilot/get-started/plans
- Usage-based billing (AI credits, pooling, reset, paid usage): https://docs.github.com/en/copilot/concepts/billing/usage-based-billing-for-organizations-and-enterprises ·
  https://docs.github.com/en/copilot/reference/copilot-billing/models-and-pricing
- Premium requests (legacy billing): https://docs.github.com/en/enterprise-cloud@latest/copilot/concepts/copilot-billing/understanding-and-managing-requests-in-copilot
- Monitoring usage: https://docs.github.com/en/copilot/how-tos/manage-and-track-spending/monitor-ai-usage ·
  https://docs.github.com/en/rest/billing/usage
- GitHub Models retirement: https://docs.github.com/en/billing/concepts/product-billing/github-models
- Enabling models for an organization: https://docs.github.com/en/copilot/how-tos/administer-copilot/manage-for-organization/enable-custom-models

## Code and tests

`backend/providers/copilot.py` (provider spec, models, host), `agent-runner/providers/copilot.py` (run adapter and
bridge), `agent-runner/copilot_signin.py` (sign-in and check in the helper container), `backend/provider_signin.py`
(flows, format check), `backend/planlimit.py` (month), `backend/quota_accounts.py` (monthly window), `backend/firm/accounts.py`
(`budget_credits`), `backend/runner_network.py` (proxy and certificate), `frontend/src/dialogs/CopilotSignin.tsx`.
Tests: `backend/tests/test_copilot_provider.py` with the stand-in CLI `backend/tests/fixtures/fake_copilot_cli.py`, and
`frontend/tests/copilot.test.mjs`.
