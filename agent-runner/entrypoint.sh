#!/usr/bin/env sh
# Agent-runner entrypoint. The orchestrator starts this container with:
#   WK_SLUG, WK_THREAD_ID, PROVIDER, MODEL, EFFORT (optional)
#   /workspace  (named volume, the project working tree)
#   /events     (named volume, typed event JSONs read by the web ingester)
#   /inbox      (named volume, follow-ups / compact / stop from the UI)
#   /run/secrets/provider.env  (0600, provider credentials — sourced, never in argv)
# It sources the secret file into the environment and hands off to the
# provider-neutral session driver. Credentials never appear on the command line.
set -eu

SECRET_FILE="${WK_SECRET_FILE:-/run/secrets/provider.env}"
if [ -f "$SECRET_FILE" ]; then
  set -a
  # shellcheck disable=SC1090
  . "$SECRET_FILE"
  set +a
fi

# Company proxy with its own root certificate (docs/providers-copilot.md "Behind a company proxy"): the web app hands
# the PEM text over as WK_EXTRA_CA_PEM; Node-based CLIs read extra roots from NODE_EXTRA_CA_CERTS.
if [ -n "${WK_EXTRA_CA_PEM:-}" ]; then
  umask 077
  printf '%s\n' "$WK_EXTRA_CA_PEM" > /tmp/aiw-extra-ca.pem
  export NODE_EXTRA_CA_CERTS=/tmp/aiw-extra-ca.pem
  unset WK_EXTRA_CA_PEM
  umask 022
fi

cd /workspace 2>/dev/null || true
exec python3 /runner/session.py
