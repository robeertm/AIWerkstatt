"""Stand-in for the GitHub Copilot CLI (tests only; never shipped). Prints what the real CLI prints for the parts the app
uses, following the CLI's documented behaviour and its shipped event schema (session-events.schema.json):

  copilot login --device-code [--host H]   device code lines, then success (writes a token into $COPILOT_HOME, as the
                                            documented `storeTokenPlaintext` setting does) or a failure text
  copilot -p PROMPT --output-format json …  JSONL events (session.start, assistant.message, assistant.usage,
                                            session.usage_info, session.quota_observation or session.error) and the
                                            --usage-output-file JSON (totalNanoAiu, totalPremiumRequestCost)

Behaviour switches (environment, else the file fake_copilot.json next to the executable - the sign-in helper starts
the CLI with a clean environment):
  FAKE_COPILOT_LOGIN        ok (default) | expired | denied | notoken | hang
  FAKE_COPILOT_LOGIN_DELAY  seconds between showing the code and the end (default 0.3)
  FAKE_COPILOT_MODE         ok (default) | policy | sso | auth | seat | quota | rate | crash | network
  FAKE_COPILOT_ARGV_LOG     file to append one JSON line per call: {"argv": [...], "has_token": bool, ...}
The token is assembled at run time so that no line of this file looks like a secret.
"""
import json
import os
import sys
import time

TOKEN = "".join(["gh", "o_"]) + "Fk" * 18          # 40 chars after the prefix, like a real OAuth app token


def setting(name, default=""):
    if os.environ.get(name):
        return os.environ[name]
    try:
        with open(os.path.join(os.path.dirname(os.path.abspath(sys.argv[0])), "fake_copilot.json"), encoding="utf-8") as f:
            return str(json.load(f).get(name) or default)
    except (OSError, ValueError):
        return default


def log_call(argv):
    path = setting("FAKE_COPILOT_ARGV_LOG")
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps({"argv": argv, "has_token": bool(os.environ.get("COPILOT_GITHUB_TOKEN")),
                                "home": os.environ.get("COPILOT_HOME", ""),
                                "ca": os.environ.get("NODE_EXTRA_CA_CERTS", ""),
                                "proxy": os.environ.get("HTTPS_PROXY", "")}) + "\n")


def out(obj):
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()


def ev(t, data, **extra):
    d = {"id": "e-%d" % int(time.time() * 1e6), "timestamp": "2026-12-04T10:00:00Z", "parentId": None, "type": t,
         "data": data}
    d.update(extra)
    return d


def login(argv):
    host = "https://github.com"
    if "--host" in argv:
        host = argv[argv.index("--host") + 1]
    mode = setting("FAKE_COPILOT_LOGIN", "ok")
    print("To authenticate, visit %s/login/device and enter code WDJB-MJHT" % host, flush=True)
    print("Waiting for authorization...", flush=True)
    if mode == "hang":
        time.sleep(60)
        return 1
    time.sleep(float(setting("FAKE_COPILOT_LOGIN_DELAY", "0.3")))
    if mode == "expired":
        print("Error: the device code has expired. Please run copilot login again.", flush=True)
        return 1
    if mode == "denied":
        print("Error: access_denied - the authorization request was denied.", flush=True)
        return 1
    home = os.environ.get("COPILOT_HOME") or os.path.join(os.environ.get("HOME", "/tmp"), ".copilot")
    os.makedirs(home, exist_ok=True)
    settings = {}
    try:
        with open(os.path.join(home, "settings.json"), encoding="utf-8") as f:
            settings = json.load(f)
    except (OSError, ValueError):
        pass
    if mode != "notoken" and settings.get("storeTokenPlaintext"):
        with open(os.path.join(home, "config.json"), "w", encoding="utf-8") as f:
            json.dump({"loggedInUsers": [{"host": host, "login": "someone"}],
                       "copilotTokens": {"%s:someone" % host: TOKEN}}, f)
    print("Signed in successfully as someone.", flush=True)
    return 0


def prompt(argv):
    text = argv[argv.index("-p") + 1]
    sid = argv[argv.index("--session-id") + 1] if "--session-id" in argv else "s-1"
    model = argv[argv.index("--model") + 1] if "--model" in argv else "auto"
    usage = argv[argv.index("--usage-output-file") + 1] if "--usage-output-file" in argv else ""
    mode = setting("FAKE_COPILOT_MODE", "ok")
    if mode == "network":
        sys.stderr.write("Authentication token found but could not be validated: error sending request for url\n")
        return 1
    if mode == "crash":
        sys.stderr.write("internal failure\n")
        return 3
    real_model = "gpt-test-mini" if model == "auto" else model
    out(ev("session.start", {"sessionId": sid, "version": 1, "producer": "copilot-agent", "copilotVersion": "1.0.120",
                             "startTime": "2026-12-04T10:00:00Z", "selectedModel": model}))
    errors = {"policy": ("policy", "Copilot CLI is disabled by your organization's policy.", 403),
              "sso": ("authorization", "Resource protected by organization SAML enforcement. Authorize the token.", 403),
              "auth": ("authentication", "Bad credentials", 401),
              "seat": ("authorization", "You do not have access to GitHub Copilot.", 403),
              "quota": ("quota", "You have used your monthly AI credits.", 402),
              "rate": ("rate_limit", "You've hit the rate limit for this model.", 429)}
    if mode in errors:
        et, msg, code = errors[mode]
        if mode == "quota":
            out(ev("session.quota_observation", {"observation": quota(100.0, 100.0)}, ephemeral=True))
        out(ev("session.error", {"errorType": et, "message": msg, "statusCode": code}))
        return 1
    out(ev("session.usage_info", {"tokenLimit": 128000, "currentTokens": 4200, "messagesLength": 2}))
    out(ev("tool.execution_start", {"toolCallId": "t1", "toolName": "bash", "arguments": {"command": "ls"},
                                    "shellToolInfo": {"possiblePaths": [], "hasWriteFileRedirection": False,
                                                      "displayCommand": "ls"}}))
    out(ev("assistant.message", {"messageId": "m1", "content": "Done: " + text[:40], "model": real_model}))
    out(ev("assistant.usage", {"model": real_model, "inputTokens": 1200, "outputTokens": 80}, ephemeral=True))
    out(ev("session.quota_observation", {"observation": quota(1000.0, 250.5)}, ephemeral=True))
    if usage:
        with open(usage, "w", encoding="utf-8") as f:
            json.dump({"totalNanoAiu": 2_500_000_000, "totalPremiumRequestCost": 0, "modelMetrics": {}}, f)
    return 0


def quota(entitlement, consumed):
    return {"provider": {"id": "copilot", "label": "GitHub Copilot", "kind": "copilot"}, "quotaId": "ai_credits",
            "unit": "ai_credits", "accessState": "allowed",
            "capacityState": "exhausted" if consumed >= entitlement else "available",
            "observationKind": "account_snapshot", "quantityKind": "authoritative_budget",
            "budgetMetadata": {"unlimited": False, "entitlement": entitlement, "consumed": consumed,
                               "remainingPercentage": max(0.0, 100.0 - consumed * 100.0 / entitlement),
                               "overageAllowedWhenExhausted": False, "resetAtEpochMs": 4102444800000},
            "monthlyUsage": {"state": "available", "unit": "ai_credits", "scope": "user", "consumedQuantity": consumed,
                             "cycleStart": "2026-12-01T00:00:00Z", "resetOn": "2100-01-01T00:00:00Z"}}


def main():
    argv = sys.argv[1:]
    log_call(argv)
    if argv[:1] == ["login"]:
        return login(argv)
    if "-p" in argv:
        return prompt(argv)
    if argv[:1] in (["--version"], ["version"]):
        print("GitHub Copilot CLI 1.0.120.")
        return 0
    print("unsupported in the stand-in", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
