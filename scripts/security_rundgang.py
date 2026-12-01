"""Walk-through of the sign-in security (entry S1) against a REAL backend, not a fixture.

Starts the web app (Flask development server, throwaway data directory, AIWERKSTATT_FIRM=on) with the built UI and
walks through: PIN sign-in, the security dialog, authenticator-app setup with QR code and recovery codes, sign-in with
the second step, the fresh-confirmation dialog (PIN for a user without factor, authenticator code with one), the
admin user list with the guest role, and the read-only guest view. In Chromium a virtual authenticator (DevTools
protocol) also adds a passkey, confirms a critical change with it and signs in with it. WebKit has no virtual
authenticator: there the passkey part is skipped and said so.

Every scene is photographed and measured with scripts/layout_check.py. Exit 1 on a failed step, raw text or open
layout findings.

Run (after `cd frontend && npm run build`; the backend needs Flask, the browser part Playwright):
  python3 scripts/security_rundgang.py --out OUT [--breiten 390,1512] [--farben hell,dunkel] [--engine webkit|chromium]
          [--python /usr/bin/python3]
"""
import argparse
import base64
import hashlib
import hmac
import json
import os
import re
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = next((r for r in (os.environ.get("REPO"), os.getcwd(), os.path.dirname(HERE))
             if r and os.path.isfile(os.path.join(r, "scripts", "layout_check.py"))), os.path.dirname(HERE))
sys.path[:0] = [HERE, os.path.join(ROOT, "scripts")]
import layout_check  # noqa: E402

BACKEND = os.path.join(ROOT, "backend")
ADMIN, MEMBER, GUEST, PIN = "chief", "maker", "visitor", "2468"

SEED = r"""
import store
store.ensure_seed()
for u in store.list_users():
    store.remove_user(u["name"]) if u["name"] != "admin" else None
store.add_user("%(a)s", "%(p)s", role="admin")
store.add_user("%(m)s", "%(p)s", role="member")
store.add_user("%(g)s", "%(p)s", role="guest", allow_guest=True)
store.remove_user("admin")
import engine
engine.create_project("Weather board", "\U0001F326", "A small weather dashboard", "%(a)s", provider="demo")
""" % {"a": ADMIN, "m": MEMBER, "g": GUEST, "p": PIN}


def totp(secret, ts):
    key = base64.b32decode(secret + "=" * (-len(secret) % 8))
    mac = hmac.new(key, struct.pack(">Q", int(ts) // 30), hashlib.sha1).digest()
    off = mac[-1] & 0x0F
    return str((struct.unpack(">I", mac[off:off + 4])[0] & 0x7FFFFFFF) % 1000000).zfill(6)


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def python_with_flask(wanted):
    for cand in (wanted, sys.executable, shutil.which("python3")):
        if cand and subprocess.run([cand, "-c", "import flask, requests"], capture_output=True).returncode == 0:
            return cand
    sys.exit("no Python with Flask and requests found (pass --python)")


def start_backend(py, dist):
    data = tempfile.mkdtemp(prefix="aiw-sec-rundgang-")
    env = dict(os.environ, AIWERKSTATT_DATA=data, AIWERKSTATT_WORKSPACES=os.path.join(data, "ws"),
               AIWERKSTATT_BACKGROUND="off", AIWERKSTATT_UPDATE_CHECK="off", AIWERKSTATT_FIRM="on", AIWERKSTATT_FIRM_SECURITY="on",
               AIWERKSTATT_DIST=dist, PYTHONPATH=BACKEND)
    subprocess.run([py, "-c", SEED], cwd=BACKEND, env=env, check=True, capture_output=True)
    port = free_port()
    proc = subprocess.Popen([py, "-c", "import app; app.app.run(host='127.0.0.1', port=%d, threaded=True)" % port],
                            cwd=BACKEND, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(120):
        try:
            urllib.request.urlopen("http://127.0.0.1:%d/api/health" % port, timeout=2)
            return proc, port, data
        except OSError:
            time.sleep(0.5)
    proc.kill()
    sys.exit("backend did not start")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=os.environ.get("RUNDGANG_OUT"), required=not os.environ.get("RUNDGANG_OUT"))
    ap.add_argument("--dist", default="")
    ap.add_argument("--breiten", default="390,1512")
    ap.add_argument("--farben", default="hell,dunkel")
    ap.add_argument("--engine", default="")
    ap.add_argument("--python", default="")
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    dist = a.dist or os.path.join(ROOT, "frontend", "dist")
    if not os.path.isfile(os.path.join(dist, "index.html")):
        sys.exit("no built UI found: run `cd frontend && npm run build` or pass --dist")
    from playwright.sync_api import sync_playwright
    problems, findings, browsers, notes = [], [], set(), []
    widths = [int(x) for x in a.breiten.split(",")]
    schemes = a.farben.split(",")
    py = python_with_flask(a.python)
    with sync_playwright() as pw:
        for farbe in schemes:
            for b in widths:
                proc, port, data = start_backend(py, dist)       # fresh accounts per round
                root = "http://localhost:%d" % port               # localhost: a secure context for passkeys
                eng_name = a.engine or ("webkit" if b <= 500 else "chromium")
                browsers.add(eng_name)
                br = None
                try:
                    br = getattr(pw, eng_name).launch()
                    run_round(br, eng_name, root, b, farbe, a.out, problems, findings, notes)
                except Exception as e:   # one failed round (or a browser that does not start) must not hide the others
                    problems.append("%s %d %s: %s" % (eng_name, b, farbe, (str(e).splitlines() or ["error"])[0][:300]))
                finally:
                    if br is not None:
                        br.close()
                    proc.terminate()   # the backend of this round never outlives it
                    proc.wait(timeout=20)
                    shutil.rmtree(data, True)
    data = layout_check.report(findings, [], widths, ["light" if s == "hell" else "dark" for s in schemes],
                               sorted(browsers), "sign-in security (real backend)")
    layout_check.write(data, a.out)
    print(data["line"])
    for n in sorted(set(notes)):
        print("NOTE:", n)
    print("PROBLEMS:", problems or "none")
    return 1 if problems or data["open"] else 0


def run_round(br, eng, root, b, farbe, out, problems, findings, notes):
    opts = dict(viewport={"width": b, "height": 844 if b <= 500 else 900},
                color_scheme="dark" if farbe == "dunkel" else "light", reduced_motion="reduce")
    if b <= 500:
        opts.update(is_mobile=True, has_touch=True, device_scale_factor=2)
    tag = "%d-%s" % (b, farbe)

    def shot(p, name):
        p.wait_for_timeout(600)
        p.evaluate("document.getAnimations().forEach(a => { try { if (a.effect && a.effect.getTiming().iterations "
                   "!== Infinity) a.finish() } catch (e) {} })")
        p.wait_for_timeout(100)
        p.screenshot(path=os.path.join(out, "%s-%s.png" % (name, tag)), full_page=False)
        txt = p.inner_text("body")
        for bad in ("Failed to fetch", "undefined", "NaN", "[object", '{"', "Unknown"):
            if bad in txt:
                problems.append("%s %s: raw text %r" % (name, tag, bad))
        # untranslated catalog keys look like "security.totp.title" (a sentence ending in "account." is fine)
        for key in re.findall(r"\b(?:security|confirm|login|account|guest|err|project)\.[a-zA-Z][\w.]*", txt):
            problems.append("%s %s: raw key %r" % (name, tag, key))
        for f in layout_check.measure(p, b, eng, farbe):
            f["element"] = "%s: %s" % (name, f.get("element", ""))
            findings.append(f)

    def new_page():
        cx = br.new_context(**opts)
        cx.add_init_script("localStorage.setItem('aiw_onboarded','1'); localStorage.setItem('aiw_lang','en')")
        return cx, cx.new_page()

    def pin_sign_in(p, name):
        p.goto(root + "/")
        p.get_by_role("button", name=name).first.click()
        for d in PIN:
            p.locator(".pinpad").get_by_role("button", name=d, exact=True).click()
        p.locator(".pinpad .primary").click()

    def wait_signed_in(p):
        p.wait_for_selector(".hdr", timeout=20000)

    def header(p, label):
        """A header button; on a phone the header keeps only help and the menu, the rest sits in the menu sheet."""
        wide = p.locator(".hdrwide").get_by_role("button", name=label)
        if wide.count() and wide.first.is_visible():
            wide.first.click()
            return
        p.locator("[data-hdr=menu]").click()
        p.locator(".hdrsheet").get_by_role("button", name=label).first.click()

    # ---- 1. admin: sign in with PIN, open the security dialog
    cx, p = new_page()
    virt = None
    if eng == "chromium":
        cdp = cx.new_cdp_session(p)
        cdp.send("WebAuthn.enable")
        virt = cdp.send("WebAuthn.addVirtualAuthenticator", {"options": {
            "protocol": "ctap2", "transport": "internal", "hasResidentKey": True, "hasUserVerification": True,
            "isUserVerified": True, "automaticPresenceSimulation": True}})
    else:
        notes.append("%s: no virtual authenticator, passkey steps skipped" % eng)
    p.goto(root + "/")
    p.wait_for_selector(".tiles")
    shot(p, "01-login-users")
    pin_sign_in(p, ADMIN)
    wait_signed_in(p)
    header(p, ADMIN)
    p.get_by_role("button", name="Sign-in security").click()
    p.wait_for_selector("text=Authenticator app")
    shot(p, "02-security-dialog")

    # ---- 2. authenticator app with QR code, recovery codes
    with p.expect_response(lambda r: r.url.endswith("/api/me/factors/totp/begin")) as resp:
        p.get_by_role("button", name="Set up authenticator app").click()
    secret = resp.value.json()["secret"]
    p.wait_for_selector("svg[aria-label], .qr, [data-qr]", timeout=10000)
    shot(p, "03-totp-setup")
    p.get_by_placeholder("6-digit code").fill(totp(secret, time.time()))
    p.get_by_role("button", name="Turn on").click()
    p.wait_for_selector("text=Save your recovery codes")
    shot(p, "04-recovery-codes")
    p.get_by_role("button", name="I saved them").click()

    # ---- 3. passkey (Chromium): add one
    if virt:
        p.get_by_placeholder("Name, for example Laptop").fill("Desk key")
        p.get_by_role("button", name="Add passkey").click()
        p.wait_for_selector("text=Desk key")
        shot(p, "05-passkey-added")

    # ---- 4. a critical change: add a user -> confirmation dialog
    p.keyboard.press("Escape")
    for _ in range(3):
        if not p.locator(".scrim").count():
            break
        close = p.locator(".scrim button:has-text('close'), .scrim button:has-text('Close'), .scrim button:has-text('×')")
        if close.count():
            close.first.click()
        else:
            p.keyboard.press("Escape")
        p.wait_for_timeout(300)
    header(p, "Users")
    p.wait_for_selector("text=Add a user")
    shot(p, "06-users-admin")
    p.get_by_placeholder("Name").last.fill("helper")
    p.get_by_placeholder("PIN (4–12 digits)").fill("1357")
    p.get_by_role("button", name="Add user").click()
    p.wait_for_selector("text=Confirm it's you")
    shot(p, "07-confirm-dialog")
    if virt:
        p.get_by_role("button", name="Confirm with passkey").click()
    else:
        p.get_by_role("button", name="Authenticator code").click() if p.get_by_role(
            "button", name="Authenticator code").count() else None
        p.get_by_placeholder("6-digit code").last.fill(totp(secret, time.time() + 30))
        p.get_by_role("button", name="Confirm", exact=True).click()
    p.wait_for_selector("text=helper", timeout=15000)
    if p.locator("text=Confirm it's you").count():
        problems.append("confirm %s: dialog still open after confirming" % tag)
    shot(p, "08-user-added")
    for _ in range(3):
        if not p.locator(".scrim").count():
            break
        p.keyboard.press("Escape")
        close = p.locator(".scrim button:has-text('close'), .scrim button:has-text('Close')")
        if close.count():
            close.first.click()
        p.wait_for_timeout(300)

    # ---- 5. sign out and in again in the same page (the virtual authenticator keeps the passkey): second step
    header(p, "Sign out")
    pin_sign_in(p, ADMIN)
    p.wait_for_selector("text=Second step")
    shot(p, "09-second-step")
    if virt:
        p.get_by_role("button", name="Use passkey").click()
    else:
        p.get_by_placeholder("6-digit code").fill(totp(secret, time.time() + 30))
        p.get_by_role("button", name="Verify").click()
    wait_signed_in(p)
    shot(p, "10-signed-in")
    cx.close()

    # ---- 6. a member without a factor confirms with the PIN
    cx, p = new_page()
    pin_sign_in(p, MEMBER)
    wait_signed_in(p)
    status = p.evaluate("""async () => {
        const tok = document.cookie.split('; ').find(c => c.startsWith('aiw_csrf=')).split('=')[1]
        const r = await fetch('/api/me/password', {method: 'POST', headers: {'Content-Type': 'application/json',
            'X-CSRF-Token': tok}, body: JSON.stringify({password: 'x'})})
        return r.status }""")
    if status != 403:
        problems.append("member %s: password change without confirmation answered %s" % (tag, status))
    header(p, MEMBER)
    p.get_by_role("button", name="Sign-in security").click()
    p.wait_for_selector("text=Password")
    pw = p.locator("input[type=password]")
    pw.nth(0).fill("a long passphrase")
    pw.nth(1).fill("a long passphrase")
    p.get_by_role("button", name="Set password").click()
    p.wait_for_selector("text=Confirm it's you")
    shot(p, "11-confirm-with-pin")
    p.get_by_placeholder("PIN or password").fill(PIN)
    p.get_by_role("button", name="Confirm", exact=True).click()
    p.wait_for_selector("text=A password is set", timeout=15000)
    shot(p, "12-password-set")
    cx.close()

    # ---- 7. guest: read only
    cx, p = new_page()
    pin_sign_in(p, GUEST)
    wait_signed_in(p)
    p.wait_for_selector(".guestchip")
    p.wait_for_selector("text=Weather board")
    for label in ("New project", "Providers", "Users"):
        if p.get_by_role("button", name=label).count():
            problems.append("guest %s: button %r visible" % (tag, label))
    shot(p, "13-guest-gallery")
    if p.locator("[data-hdr=menu]").is_visible():          # phone: the menu sheet must not offer providers either
        p.locator("[data-hdr=menu]").click()
        if p.locator(".hdrsheet").get_by_role("button", name="Providers").count():
            problems.append("guest %s: providers in the phone menu" % tag)
        p.keyboard.press("Escape")
        p.wait_for_timeout(300)
    p.get_by_text("Weather board").first.click()
    p.wait_for_timeout(1200)
    for label in ("Delete", "Settings", "Files", "Publish"):
        if p.get_by_role("button", name=label).count():
            problems.append("guest project %s: button %r visible" % (tag, label))
    shot(p, "14-guest-project")
    cx.close()



if __name__ == "__main__":
    sys.exit(main())
