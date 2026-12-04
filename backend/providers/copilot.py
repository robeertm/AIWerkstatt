"""GitHub Copilot - via the official GitHub Copilot CLI (``copilot``). Docs: docs/providers-copilot.md.

Who it is for: people whose employer gives them GitHub Copilot (Business or Enterprise, often a company account with
single sign-on) or who have a personal Copilot plan. Runs use the plan's monthly allowance (AI credits, or premium
requests on the legacy billing), never a separate per-use key.

Credential: the OAuth token the CLI itself obtains with ``copilot login --device-code`` (the guided sign-in in
provider_signin.py runs it in a helper container), or a fine-grained personal access token with the "Copilot Requests"
permission. Both reach the CLI only through its documented variable ``COPILOT_GITHUB_TOKEN``. Classic tokens (ghp_)
are rejected because the CLI does not support them.

Models: which models a company allows is decided by its admins and changes over time, so the list is not built in.
``copilot-auto`` (GitHub picks the model) always works; an admin can add the model ids the organization allows
(``set_models``), and models the account really ran on are learned from the runs. The run adapter lives in
``agent-runner/providers/copilot.py``.
"""
import dataclasses
import re

from .base import ModelChoice, ProviderSpec, register

PROVIDER_ID = "copilot"
COPILOT_AUTO = "copilot-auto"
MODEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:\-]{0,79}$")
MAX_MODELS = 40
# GitHub Enterprise Cloud with data residency lives on its own host (https://<name>.ghe.com); github.com is the default.
HOST_RE = re.compile(r"^https://[A-Za-z0-9-]{1,63}\.ghe\.com$")

STATIC_MODELS = (
    ModelChoice("auto", "\U0001F916 Auto (AI picks model + intensity)", 200_000),
    ModelChoice(COPILOT_AUTO, "Copilot Auto (GitHub picks the model)", 200_000),
)

BASE = ProviderSpec(
    id=PROVIDER_ID,
    label="GitHub Copilot",
    cli="copilot",
    models=STATIC_MODELS,
    default_model=COPILOT_AUTO,
    efforts=("low", "medium", "high"),
    auth_modes=("oauth",),
    key_env="COPILOT_GITHUB_TOKEN",
    key_prefix="",
    key_help_url="https://github.com/settings/personal-access-tokens/new",
    key_help="Sign in with GitHub (recommended). Alternative: a fine-grained personal access token with the "
             "“Copilot Requests” permission. Classic tokens (ghp_) do not work.",
)


def clean_models(ids) -> list:
    """Valid, unique model ids (order kept, at most MAX_MODELS). The app's own ``auto`` and ``copilot-auto`` are
    always offered and never stored."""
    out = []
    for m in ids or []:
        m = str(m or "").strip()
        if m and MODEL_RE.match(m) and m not in out and m not in ("auto", COPILOT_AUTO):
            out.append(m)
    return out[:MAX_MODELS]


def set_models(ids) -> list:
    """Offer ``copilot-auto`` plus these model ids (what the organization allows). The extra models are not ranked
    by the app's auto mode (``in_auto=False``): their order says nothing about strength. Returns the stored list."""
    extra = clean_models(ids)
    register(dataclasses.replace(BASE, models=STATIC_MODELS + tuple(
        ModelChoice(m, m, 200_000, in_auto=False) for m in extra)))
    return extra


def host_ok(host) -> bool:
    return host in ("", None) or bool(isinstance(host, str) and HOST_RE.match(host))


register(BASE)
