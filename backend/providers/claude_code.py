"""Anthropic Claude — via the Claude Code CLI (`claude`).

Auth: an Anthropic API key (`ANTHROPIC_API_KEY`) OR a Claude subscription token
(`CLAUDE_CODE_OAUTH_TOKEN`, from `claude setup-token` — the guided sign-in in provider_signin.py runs it for you). The run adapter lives in
``agent-runner/providers/claude_code.py``.
"""
from .base import ModelChoice, ProviderSpec, register

register(ProviderSpec(
    id="claude",
    label="Anthropic Claude",
    cli="claude",
    models=(
        ModelChoice("auto", "🤖 Auto (AI picks model + intensity)", 1_000_000),
        ModelChoice("claude-opus-5-6", "Claude Opus 5.6 (most capable)", 1_000_000),
        ModelChoice("claude-sonnet-5-6", "Claude Sonnet 5.6 (balanced)", 200_000),
        ModelChoice("claude-haiku-5-5", "Claude Haiku 5.5 (fast & cheap)", 200_000),
        ModelChoice("claude-fable-5-1", "Claude Fable 5.1", 200_000, in_auto=False),
        # Older IDs stay valid so existing project settings keep working. The 5.5 ones also stay usable for chain
        # tokens (chain_ok), so plans written for them keep running. Tasks still queued from before the switch start
        # with the successor (replaced_by).
        ModelChoice("claude-opus-5-5", "Claude Opus 5.5 (older)", 1_000_000, in_auto=False, chain_ok=True,
                    replaced_by="claude-opus-5-6"),
        ModelChoice("claude-sonnet-5-5", "Claude Sonnet 5.5 (older)", 200_000, in_auto=False, chain_ok=True,
                    replaced_by="claude-sonnet-5-6"),
        ModelChoice("claude-opus-4-8", "Claude Opus 4.8 (older)", 1_000_000, in_auto=False),
        ModelChoice("claude-sonnet-5", "Claude Sonnet 5 (older)", 200_000, in_auto=False),
        ModelChoice("claude-haiku-4-5", "Claude Haiku 4.5 (older)", 200_000, in_auto=False),
    ),
    default_model="claude-opus-5-6",
    efforts=("low", "medium", "high", "xhigh", "max"),
    auth_modes=("api_key", "oauth"),
    key_env="ANTHROPIC_API_KEY",
    key_prefix="sk-ant-",
    key_help_url="https://console.anthropic.com/settings/keys",
    key_help="API keys come from console.anthropic.com and are billed per use. A Claude "
             "subscription connects with the guided sign-in instead.",
))
