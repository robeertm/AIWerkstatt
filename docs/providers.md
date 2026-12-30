# Connecting AI providers

AIWerkstatt drives a coding-agent **CLI** behind each provider. On first run it
asks you to connect at least one. Your key is stored in the app's **private data
volume** (its database file, readable only by the app) — never in the repo, never
in a container image, never in a log, and only ever handed to the provider's own
CLI. You pick **which provider and model per project**.

## Bundled providers

### Anthropic Claude

- **CLI:** `claude` (Claude Code).
- **Auth:** a Claude **subscription** (Pro, Max, Team or Enterprise) with the guided
  sign-in below — no terminal needed — **or** an Anthropic **API key**
  (`ANTHROPIC_API_KEY`, billed per use).
- **Get a key:** [console.anthropic.com/settings/keys](https://console.anthropic.com/settings/keys)
- **Models:** Opus 5.6 (most capable, default), Sonnet 5.6 (balanced), Haiku 5.5 (fast & cheap), Fable 5.1 (older IDs stay valid; a task still queued from before a model switch starts with the newer model of the same family, and later starts of that thread stay on it; a resumed session otherwise keeps its model; needs claude-code >= 2.1.358), with
  selectable reasoning effort.

### Subscription sign-in (one click, no terminal)

**⚙️ Providers → Connect my Claude subscription** walks you through three steps:

1. **Open the sign-in page.** A button opens Claude's own sign-in page. Sign in
   with the account that has your plan and click *Authorize*.
2. **Paste the code.** The page shows a code. Copy it, paste it into the box
   (or press *Paste*) and press *Connect*.
3. **Done.** The card shows *Connected with your subscription*, the end date and
   the result of a short test call.

![Step 1: open Claude's sign-in page](screenshots/signin-step1.png)
![Connected: end date and test result](screenshots/signin-connected.png)

**How it works.** AIWerkstatt never builds a sign-in link and never sees your
password. It starts the unmodified Claude Code CLI (`claude setup-token`) in a
short-lived agent-runner container, shows the link the CLI prints, types the code
you paste back into the CLI and keeps the long-lived token the CLI prints. The
token travels from that container to the app one-time-pad encrypted, is stored
like every other provider credential and never reaches the browser, a log, a
task or the live feed. Only an admin can connect a provider, and a sign-in that
one admin started is invisible to everybody else. This is the CLI's own,
documented way to sign in for scripts and CI.

**How long it lasts.** The CLI's token is valid for **one year**. The card shows
the end date; two weeks before, admins see a banner with a *Renew* button that
starts the same three steps. A pasted token (see below) shows its end date as an
estimate, because the day it was made is unknown.

**The test call.** After connecting (and on *Test again*) AIWerkstatt runs one
tiny request through the CLI and says in plain words what happened: it worked;
the usage limit of your plan is reached right now; the sign-in has ended; the
code doesn't work; or this account may not use Claude Code. API keys are tested
with the provider's free model list instead.

**Something went wrong?**

| You see | What to do |
|---|---|
| *The code was not accepted* | Press *Try again* and copy the **whole** code. Codes work once and only for a few minutes. |
| *This account has no plan that includes Claude Code* | You signed in with an account without Pro, Max, Team or Enterprise — or the wrong account. Sign out on claude.ai and start again. |
| *No connection to Claude* | The computer running AIWerkstatt has no internet. |
| *This installation can't open the sign-in by itself* | AIWerkstatt runs without Docker access. Run `claude setup-token` on any computer with Claude Code and paste the long code under *I already have a code*. |

**Already have a code or an API key?** Open *I already have a code or an API
key* and paste it. AIWerkstatt tells you right away what it is: a subscription
code (no extra cost), an **API key (costs extra for every use — you have to say
yes once)**, a renewal code or browser cookie (wrong thing), or a key of another
provider. Copy mistakes such as a whole `export NAME=…` line, quotes or line breaks
are forgiven. Each provider keeps exactly one credential: connecting
a subscription replaces a stored API key (the CLI would otherwise prefer the key
and bill it).

> A subscription is for your own use. If other people use your AIWerkstatt,
> connect an API key instead.

Claude is the **reference implementation** — the adapter the others are modelled
on. If you're writing a new provider, read it first.

### OpenAI (Codex)

- **CLI:** `codex`.
- **Auth:** an OpenAI **API key** (`OPENAI_API_KEY`) **or** a **ChatGPT sign-in**
  (OAuth).
- **Get a key:** [platform.openai.com/api-keys](https://platform.openai.com/api-keys)
- **Models:** GPT-5.1 Codex (coding), GPT-5.1 (general), o4-mini (fast reasoning),
  with selectable reasoning effort.

### Google Gemini

- **CLI:** `gemini`.
- **Auth:** a Google AI Studio **API key** (`GEMINI_API_KEY`) **or** a **Google
  sign-in** (OAuth).
- **Get a key:** [aistudio.google.com/apikey](https://aistudio.google.com/apikey)
- **Models:** Gemini 2.5 Pro (most capable), Gemini 2.5 Flash (fast & cheap).

### GitHub Copilot

- **CLI:** `copilot` (GitHub Copilot CLI, pinned).
- **Auth:** **Sign in with GitHub** — a one-time code shown large, confirmed on GitHub's own page, so company single
  sign-on works as usual — **or** a fine-grained personal access token with the *Copilot Requests* permission
  (`COPILOT_GITHUB_TOKEN`). Classic tokens do not work with the CLI.
- **Models:** *Copilot Auto* (GitHub picks) plus the model ids your organization allows (set by an admin) and the
  models runs really used.
- **Allowance:** the plan's monthly AI credits (or premium requests), shown as *left this month* and braked by the quota
  controller over the calendar month. Works behind a company proxy with its own root certificate.
- Details, admin checklist and sources: [providers-copilot.md](providers-copilot.md).

> The Claude adapter is validated end to end. The **Codex** and **Gemini** adapters
> are **validated on first connect** — when you connect one, AIWerkstatt exercises
> the CLI so you find out immediately if the tool or auth needs attention.

## How model / effort selection works

Each project stores its own **provider + model** choice (and, where the provider
supports it, a **reasoning effort** step such as low / medium / high). When a task
runs, the orchestrator passes that choice through to the run adapter, which turns it
into the right CLI flags. This is the main cost/quality lever: output tokens
dominate spend, so a heavier model or higher effort costs more per turn. Set it per
project to match the work — a quick script and a large refactor don't need the same
setting.

Not every provider exposes an effort control; when it doesn't, only the model
choice applies.

## Own endpoint (API tool loop for the Chief)

The Chief of the company part can run without an agent CLI, directly on a provider's HTTP API (see
[chief-runtime.md](chief-runtime.md#without-an-agent-cli)). That is also the way to use **your own endpoint**: a local model
server or any service that speaks one of these shapes:

| `api_form` | Speaks | Typical endpoint |
| --- | --- | --- |
| `messages` | the messages API with tool use | the provider's public API |
| `chat` | OpenAI-compatible chat completions with function calling | the provider's public API, or a local server such as `http://host.docker.internal:11434/v1` |
| `responses` | OpenAI-compatible responses API with function calling | the provider's public API |
| `gemini` | Gemini `streamGenerateContent` with function declarations | the provider's public API |

Set it on the Chief's account: `PATCH /api/firm/accounts/<id>` with `{"runtime": "api", "api_form": "chat", "endpoint":
"http://host.docker.internal:11434/v1"}` (admins; the endpoint must be `http(s)` without user name, password, query or
fragment). An account of kind `local` never sends a key to its endpoint; for a hosted endpoint store the key on the account
(`PUT /api/firm/accounts/<id>/secret`). The model must support tool or function calling. Plan sign-ins work only with the
agent CLI. Builders always run on the agent CLI of their provider.

## Adding your own provider

Bringing another coding-agent CLI is a small, well-defined change — a `ProviderSpec`
on the control-plane side and an `AgentAdapter` on the runner side. Step-by-step
instructions are in [../CONTRIBUTING.md](../CONTRIBUTING.md#adding-a-new-ai-provider).
**PRs for new provider adapters are especially welcome.**
