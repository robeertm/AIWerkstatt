#!/usr/bin/env python3
"""Stand-in for the provider CLI in the sign-in tests (tests/test_provider_signin.py). Never used in production.

``setup-token`` prints what the real CLI prints (escape sequences, cursor moves, a hyperlinked sign-in link, the
paste prompt) and reads one pasted line. The code ``good#state`` yields a token assembled at run time, ``nosub#x``
the subscription error, anything else the "code wasn't accepted" error; after an error it waits for Enter like the
real CLI. ``-p`` answers like ``claude -p --output-format json``: the token suffix picks the outcome.
"""
import json
import os
import sys
import time

TOKEN = "".join(["sk-", "ant-", "oat01-"]) + "Tk" * 45 + "_-end"
LINK = "https://claude.ai/oauth/authorize?TESTLINK0123456789abcdef"


def out(s):
    sys.stdout.write(s)
    sys.stdout.flush()


def setup_token():
    out("\x1b[?25l\x1b[38;5;231mWelcome\x1b[9Gto\x1b[12GClaude\x1b[19GCode\x1b[39m\r\n\r\n")
    out("\x1b]11;?\x07\x1b[>0q")
    for spin in "✶✻✽✢·":
        out("\x1b[1A%s\r\n" % spin)
        time.sleep(0.02)
    out("Browser didn't open?\x1b[23GUse the URL\x1b[35Gbelow (c to copy)\r\n\r\n")
    out("\x1b]8;id=ab12;%s\x07\x1b[38;5;246m%s\x1b[39m\x1b]8;;\x07\r\n\r\n" % (LINK, LINK))
    out("\x1b[2GPaste\x1b[8Gcode\x1b[13Ghere\x1b[18Gif\x1b[21Gprompted\r\n\x1b[2G╭────╮\r\n│ │\r\n╰────╯\r\n")
    line = sys.stdin.buffer.readline().decode("utf-8", "replace")
    code = line.replace("\x1b[200~", "").replace("\x1b[201~", "").strip()
    out("✶ Finishing sign-in…\r\n")
    if code == "good#state":
        out("\x1b[32m✓\x1b[39m Long-lived\x1b[14Gauthentication token created successfully!\r\n\r\n")
        out("Your OAuth token (valid for 1 year):\r\n\r\n\x1b[1m%s\x1b[22m\r\n\r\n" % TOKEN)
        out("Store\x1b[7Gthis token securely. You won't be able to see it again.\r\n")
        return 0
    if code == "nosub#x":
        out("✘OAuth error: A Claude subscription is required to create a token.\r\n\r\nPressEnter toretry\r\n")
    else:
        out("✘OAuth error: That code wasn't accepted. It may be incomplete, expired, already used, or from an "
            "earlier sign-in attempt.\r\n\r\nPressEnter toretry\r\n")
    sys.stdin.buffer.readline()
    time.sleep(60)
    return 1


def probe():
    tok = os.environ.get("CLAUDE_CODE_OAUTH_TOKEN") or os.environ.get("ANTHROPIC_API_KEY") or ""
    base = {"type": "result", "subtype": "success", "num_turns": 1}
    if tok.endswith("EXPIRED"):
        base.update(is_error=True, api_error_status=401, api_error_type="authentication_error",
                    result="Failed to authenticate. API Error: 401 OAuth token has expired. %s" % tok)
    elif tok.endswith("BROKEN"):
        base.update(is_error=True, api_error_status=401, api_error_type="authentication_error",
                    result="Failed to authenticate. API Error: 401 OAuth access token is invalid.")
    elif tok.endswith("DENIED"):
        base.update(is_error=True, api_error_status=403, api_error_type="permission_error",
                    result="This organization does not have access to Claude Code.")
    elif tok.endswith("LIMIT"):
        base.update(is_error=True, api_error_status=429, api_error_type="rate_limit_error",
                    result="Claude usage limit reached.")
    elif not tok:
        base.update(is_error=True, result="Not logged in · Please run /login")
    else:
        base.update(is_error=False, result="OK")
    out(json.dumps(base) + "\n")
    return 0


if __name__ == "__main__":
    args = sys.argv[1:]
    if args[:1] == ["setup-token"]:
        sys.exit(setup_token())
    if "-p" in args:
        sys.exit(probe())
    sys.exit(2)
