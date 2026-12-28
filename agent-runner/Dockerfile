# Agent-runner image — one ephemeral container per agent run. Ships every
# supported provider CLI plus the provider-neutral session driver. Launched by
# the orchestrator (never long-lived), runs UNPRIVILEGED with no Docker access.
FROM node:22-bookworm-slim

# Python (session driver) + git + a small toolbox so agents can build projects.
RUN apt-get update && apt-get install -y --no-install-recommends \
      python3 git ca-certificates curl \
    && rm -rf /var/lib/apt/lists/*

# Provider CLIs. Each is optional at runtime — only the selected provider is used.
# The Claude CLI is pinned: the 5.6 models need a newer claude-code than 2.1.332.
# A failed install or a wrong version fails the build (no `|| echo` fallback).
RUN set -eu; \
    npm install -g \
      @anthropic-ai/claude-code@2.1.358 \
      @openai/codex \
      @google/gemini-cli \
      @github/copilot@1.0.120; \
    got="$(claude --version | cut -d' ' -f1)"; \
    [ "$got" = "2.1.358" ] || { echo "claude CLI version mismatch: got '$got', expected 2.1.358" >&2; exit 1; }

# GitHub Copilot CLI (docs/providers-copilot.md): pinned, never updates itself inside a run, and its runtime is unpacked
# once at build time (otherwise every ephemeral run would unpack ~300 MB first).
ENV COPILOT_CACHE_HOME=/opt/copilot-cache \
    COPILOT_AUTO_UPDATE=false

WORKDIR /runner
COPY . /runner
RUN chmod +x /runner/entrypoint.sh \
    && install -m 0755 /runner/aiw.py /usr/local/bin/aiw \
    && install -m 0755 /runner/machine.py /usr/local/bin/aiw-machine
# `aiw` is the Chief's command line (docs/chief-runtime.md): standard library only, it reads its token from a 0600
# file the orchestrator writes into a Chief run before it starts; other runs have no token and the command refuses.

# Non-root: the run is contained by the container, not by host users.
RUN useradd -m -u 10001 runner \
    && mkdir -p /workspace /events /inbox /opt/copilot-cache \
    && chown -R runner:runner /runner /workspace /events /inbox /opt/copilot-cache
USER runner
RUN set -eu; got="$(HOME=/tmp copilot --version 2>&1)"; \
    case "$got" in *"CLI 1.0.120"*) ;; *) echo "copilot CLI version mismatch: got '$got', expected 1.0.120" >&2; exit 1;; esac

ENTRYPOINT ["/runner/entrypoint.sh"]
