"""Interim acceptance of milestone 1 (plan entry Z1) against REAL backends, no fixtures, no intercepted answers.

Milestone 1 is the company base: core, company view, chat with the Chief, knowledge and the quota accounts.
Each round starts a fresh instance (throwaway data directory, demo provider, ``AIWERKSTATT_FIRM=on``, sign-in
security on) and walks it like a person:

* **Sign-in with a second factor**: PIN, authenticator app set up in the security dialog, sign out, sign in again with
  the second step.
* **Tabs and links**: every entry of the navigation opens its page (no raw text, no raw catalog key, no failed request,
  console without errors), the links of the company page lead to flow and capacity.
* **Chat**: a question answered by button, a proposal approved with the fresh confirmation, a message sent.
* **Knowledge**: search, edit, history, restore.
* **Capacity and accounts**: slots, queue and the account cards, the quota page.
* **Two languages**: the same pages in English and German.
* **Role matrix** admin / member / guest: what each role sees in the navigation, what the API answers to the same
  calls (browser session, CSRF token), a write that is refused, no write control in the page.
* **Switch off = the old app**: a second instance without the switch is photographed on the scenes of the README (gallery,
  project, usage) and compared pixel by pixel with the old UI (``--basis-dist``, a build of the last tag before the
  company part, run against the same backend); the navigation is absent, every firm route answers 404, the page makes no
  request to ``/api/firm``, a firm hash shows the gallery.

Every scene is photographed and measured with scripts/layout_check.py. Exit 1 on a failed step, raw text, a console error
or open layout findings. Probes whose engine cannot do them (a virtual authenticator needs Chromium) say so with NOTE.

Run (after `cd frontend && npm run build`; the backend needs Flask, the browser part Playwright). The review runner's image
has no Flask: run it on the Pi (``nas_rundgang.py --lokal``: system python3 for the backend, the shared UI venv for the browsers).
  python3 scripts/acceptance_rundgang.py --out OUT [--breiten 390,1512] [--farben hell,dunkel] [--engine webkit|chromium]
          [--basis-dist DIR | --basis-ref v0.54.1] [--python /usr/bin/python3]
On the review runner (no node, no built UI): pack the build next to the script (``dist.tgz``, optional ``basis.tgz`` for the
old UI) and pass it as a supplement: tar -C frontend/dist -czf /tmp/dist.tgz . && nas_rundgang.py . --skript ... --bei /tmp/dist.tgz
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
import tarfile
import tempfile
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = next((r for r in (os.environ.get("REPO"), os.getcwd(), os.path.dirname(HERE))
             if r and os.path.isfile(os.path.join(r, "scripts", "layout_check.py"))), os.path.dirname(HERE))
sys.path[:0] = [HERE, os.path.join(ROOT, "scripts")]
import layout_check  # noqa: E402

BACKEND = os.path.join(ROOT, "backend")
ADMIN, OWNER, MEMBER, GUEST, PIN = "chief", "owner", "maker", "visitor", "2468"

SEED = r"""
import store
store.ensure_seed()
for u in store.list_users():
    if u["name"] != "admin":
        store.remove_user(u["name"])
store.add_user("%(a)s", "%(p)s", role="admin")
store.add_user("owner", "%(p)s", role="admin")
store.add_user("robin", "%(p)s", role="member")
store.add_user("sam", "%(p)s", role="member")
store.add_user("%(m)s", "%(p)s", role="member")
store.add_user("%(g)s", "%(p)s", role="guest", allow_guest=True)
store.remove_user("admin")
import engine, time
engine.create_project("Weather board", "\U0001F326", "A small weather dashboard", "%(a)s", provider="demo")
time.sleep(1.2)     # the gallery sorts by creation second: a tie would order the two cards differently in two instances
engine.create_project("Team blog", "✍", "Posts of the team", "%(a)s", provider="demo")
""" % {"a": ADMIN, "m": MEMBER, "g": GUEST, "p": PIN}

# Seeded after the first start (needs the company core): a conversation with a question and a proposal
SEED_CHAT = r"""
from firm import chat, chief
chief.set_mode("observer", "%(a)s", daily=20, setup=True)
chat.post("Please add a dark theme to the weather board.", "%(m)s")
chief.ask("Which project should get the dark theme first?", ["Weather board", "Team blog"])
chief.propose("task", {"project": "weather-board", "title": "Add a dark theme",
                       "text": "Add a dark theme that follows the system setting."}, reason="Dark theme for the board")
""" % {"a": ADMIN, "m": MEMBER}


# The review machines are shared and often busy: every wait is stretched by this factor (RUNDGANG_ZEIT, default 3)
FACTOR = float(os.environ.get("RUNDGANG_ZEIT", "3"))


def slow(ms):
    return int(ms * FACTOR)


def totp(secret, ts):
    key = base64.b32decode(secret + "=" * (-len(secret) % 8))
    mac = hmac.new(key, struct.pack(">Q", int(ts) // 30), hashlib.sha1).digest()
    off = mac[-1] & 0x0F
    return str((struct.unpack(">I", mac[off:off + 4])[0] & 0x7FFFFFFF) % 1000000).zfill(6)


NAVIGATION_NOISE = ("due to access control checks", "Frame load interrupted")
NAVIGATION_WINDOW_S = 5.0


def is_navigation_noise(text, seconds_since_navigation):
    """The engine reports requests that a page change cancelled as an error; that is tool noise, not an app error.

    Only when the page navigated within the last few seconds; the same text long after a navigation stays an error."""
    if seconds_since_navigation is None or seconds_since_navigation > NAVIGATION_WINDOW_S:
        return False
    return any(n in (text or "") for n in NAVIGATION_NOISE)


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


def unpack(name):
    """``<name>.tgz`` next to this script (supplement of the review runner) unpacked into a temporary directory."""
    tgz = os.path.join(HERE, name)
    if not os.path.isfile(tgz):
        return ""
    out = tempfile.mkdtemp(prefix="aiw-z1-dist-")
    with tarfile.open(tgz) as t:
        for m in t.getmembers():
            if not (m.isfile() or m.isdir()) or m.name.startswith("/") or ".." in m.name.split("/"):
                continue
            t.extract(m, out, filter="data") if hasattr(tarfile, "data_filter") else t.extract(m, out)
    return out if os.path.isfile(os.path.join(out, "index.html")) else ""


def build_basis(ref):
    """The UI of an older tag, built next to the repo's own (``git archive`` of ``frontend`` at ``ref``, the node modules of
    the working tree linked in; the old package list is a subset of the current one). Returns the ``dist`` folder."""
    src = tempfile.mkdtemp(prefix="aiw-z1-basis-")
    archive = subprocess.run(["git", "-C", ROOT, "archive", ref, "frontend"], capture_output=True, check=True).stdout
    subprocess.run(["tar", "-x", "-C", src], input=archive, check=True)
    modules = os.path.join(ROOT, "frontend", "node_modules")
    if not os.path.isdir(modules):
        sys.exit("--basis-ref needs `npm ci` in frontend/ first (node_modules missing)")
    os.symlink(modules, os.path.join(src, "frontend", "node_modules"))
    subprocess.run(["npm", "run", "build"], cwd=os.path.join(src, "frontend"), check=True, capture_output=True)
    return os.path.join(src, "frontend", "dist")


def start_backend(py, dist, firm):
    """A fresh instance. ``firm`` True = company part on, False = switch not set (the old app)."""
    data = tempfile.mkdtemp(prefix="aiw-z1-rundgang-")
    env = dict(os.environ, AIWERKSTATT_DATA=data, AIWERKSTATT_WORKSPACES=os.path.join(data, "ws"),
               AIWERKSTATT_BACKGROUND="off", AIWERKSTATT_UPDATE_CHECK="off", AIWERKSTATT_DIST=dist, PYTHONPATH=BACKEND)
    for k in [k for k in env if k.startswith("AIWERKSTATT_FIRM")]:
        del env[k]
    if firm:
        env.update(AIWERKSTATT_FIRM="on", AIWERKSTATT_FIRM_SECURITY="on")
    subprocess.run([py, "-c", SEED], cwd=BACKEND, env=dict(env, PYTHONHASHSEED="0"), check=True, capture_output=True)   # same accents
    if firm:
        subprocess.run([py, "-c", SEED_CHAT], cwd=BACKEND, env=env, check=True, capture_output=True)
    port = free_port()
    proc = subprocess.Popen([py, "-c", "import app; app.app.run(host='127.0.0.1', port=%d, threaded=True)" % port],
                            cwd=BACKEND, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(int(120 * max(1.0, FACTOR))):
        try:
            urllib.request.urlopen("http://127.0.0.1:%d/api/health" % port, timeout=2)
            return proc, port, data
        except OSError:
            time.sleep(0.5)
    proc.kill()
    sys.exit("backend did not start")


def stop_backend(proc, data):
    proc.terminate()
    try:
        proc.wait(timeout=20)
    except subprocess.TimeoutExpired:
        proc.kill()
    shutil.rmtree(data, True)


class Round:
    """One browser round: engine, width, colour scheme; collects problems, console errors and layout findings."""

    def __init__(self, br, eng, b, farbe, out, problems, findings, notes):
        self.br, self.eng, self.b, self.farbe, self.out = br, eng, b, farbe, out
        self.problems, self.findings, self.notes = problems, findings, notes
        self.tag = "%d-%s" % (b, farbe)
        self.pages = []
        self.opts = dict(viewport={"width": b, "height": 844 if b <= 500 else 900},
                         color_scheme="dark" if farbe == "dunkel" else "light", reduced_motion="reduce")
        if b <= 500:
            self.opts.update(is_mobile=True, has_touch=True, device_scale_factor=2)

    def dump_failure(self):
        """Photograph every page still open when a round broke off (what the person would have seen)."""
        for i, p in enumerate(self.pages):
            try:
                p.screenshot(path=os.path.join(self.out, "fail-page%d-%s.png" % (i, self.tag)))
            except Exception:
                pass

    def bad(self, scene, what):
        self.problems.append("%s %s: %s" % (scene, self.tag, what))

    def new_page(self, lang="en"):
        cx = self.br.new_context(**self.opts)
        cx.set_default_timeout(slow(30000))
        cx.add_init_script("localStorage.setItem('aiw_onboarded','1'); localStorage.setItem('aiw_lang','%s')" % lang)
        p = cx.new_page()
        p.aiw_errors, p.aiw_firm_calls = [], []
        nav = {"at": None}
        p.on("framenavigated", lambda f: nav.update(at=time.monotonic()) if f == p.main_frame else None)
        self.pages.append(p)

        def on_console(m):
            t = m.text or ""
            # Playwright's own screenshots make the engine report the page's style policy; that is no app error
            # a refused write (403 asking for the fresh confirmation) is logged by the engine as a failed resource; the
            # response watcher below judges HTTP answers
            if m.type == "error" and "Refused to apply" not in t and "Content Security Policy" not in t \
                    and "Failed to load resource" not in t \
                    and not is_navigation_noise(t, None if nav["at"] is None else time.monotonic() - nav["at"]):
                p.aiw_errors.append("console: " + t[:200])
        p.on("console", on_console)
        p.on("pageerror", lambda e: p.aiw_errors.append("pageerror: %s" % str(e)[:200])
             if not is_navigation_noise(str(e), None if nav["at"] is None else time.monotonic() - nav["at"]) else None)

        def on_response(r):
            if "/api/" not in r.url:
                return
            where = r.url.split("/api/", 1)[1][:80]
            if r.status >= 500:
                p.aiw_errors.append("HTTP %d %s" % (r.status, where))
            elif r.status >= 400 and r.request.method == "GET" and r.status != 401 and not getattr(p, "aiw_probe", False):
                p.aiw_errors.append("HTTP %d on a read: %s" % (r.status, where))   # a read of a page must never be refused (a walk sets p.aiw_probe around a probe that expects a refusal)
        p.on("response", on_response)
        p.on("request", lambda r: p.aiw_firm_calls.append(r.url) if "/api/firm" in r.url else None)
        return cx, p

    def shot(self, p, name, keys=r"\b(?:security|confirm|login|account|guest|err|project|chat|nav|firm|knowledge|quota|flow|capacity|company)\.[a-zA-Z][\w.]*"):
        p.wait_for_timeout(600)
        for _ in range(3):      # finite animations are finished, then the page must hold still (a fade-in mid-way is no photo)
            p.evaluate("document.getAnimations().forEach(a => { try { if (a.effect && a.effect.getTiming().iterations "
                       "!== Infinity) a.finish() } catch (e) {} })")
            p.wait_for_timeout(250)
        path = os.path.join(self.out, "%s-%s.png" % (name, self.tag))
        p.screenshot(path=path, full_page=False)
        txt = p.inner_text("body")
        for bad in ("Failed to fetch", "undefined", "NaN", "[object", '{"', "Unknown", "Traceback"):
            if bad in txt:
                self.bad(name, "raw text %r" % bad)
        for key in re.findall(keys, txt):
            if not re.match(r"^\w+\.(com|org|net|io|md|json|txt)\b", key):
                self.bad(name, "raw catalog key %r" % key)
        for f in layout_check.measure(p, self.b, self.eng, self.farbe):
            f["element"] = "%s: %s" % (name, f.get("element", ""))
            self.findings.append(f)
        return path

    def check_errors(self, p, scene):
        for e in p.aiw_errors:
            self.bad(scene, e)
        p.aiw_errors.clear()

    # ---- helpers every step uses
    def pin_sign_in(self, p, root, name):
        p.goto(root + "/")
        try:
            p.get_by_role("button", name=name).first.click(timeout=slow(45000))
            for d in PIN:
                p.locator(".pinpad").get_by_role("button", name=d, exact=True).click(timeout=slow(45000))
        except Exception:
            p.screenshot(path=os.path.join(self.out, "fail-pin-%s-%s.png" % (name, self.tag)))
            raise
        p.locator(".pinpad .primary").click()

    def header(self, p, label):
        """A header button; on a phone the header keeps only help and the menu, the rest sits in the menu sheet."""
        for scope in (".hdrwide", "header", ".hdr"):       # the old UI (no company part) has no .hdrwide
            wide = p.locator(scope).get_by_role("button", name=label)
            if wide.count() and wide.first.is_visible():
                wide.first.click()
                return
        p.locator("[data-hdr=menu]").click()
        p.locator(".hdrsheet").get_by_role("button", name=label).first.click()

    def set_language(self, p, lang):
        """The language switch of the header (on a phone in the menu sheet), then wait for the page to redraw."""
        if self.b <= 500:
            p.locator("[data-hdr=menu]").click()
            p.select_option(".hdrsheet select.langsel", lang)
            p.keyboard.press("Escape")
        else:
            p.select_option("select.langsel", lang)
        p.wait_for_timeout(500)
        self.close_dialogs(p)

    def close_dialogs(self, p):
        for _ in range(4):
            if not p.locator(".scrim").count():
                break
            close = p.locator(".scrim button:has-text('close'), .scrim button:has-text('Close'), .scrim button:has-text('×')")
            if close.count():
                close.first.click()
            else:
                p.keyboard.press("Escape")
            p.wait_for_timeout(300)

    def api(self, p, method, path, body=None):
        """A call from inside the signed-in page (cookie + CSRF double submit). Returns (status, json or None)."""
        return p.evaluate("""async ([m, u, b]) => {
            const c = document.cookie.split('; ').find(x => x.startsWith('aiw_csrf='))
            const h = {'Content-Type': 'application/json'}
            if (c) h['X-CSRF-Token'] = c.split('=')[1]
            const r = await fetch(u, {method: m, headers: h, body: b === null ? undefined : JSON.stringify(b)})
            let j = null
            try { j = await r.json() } catch (e) {}
            return [r.status, j] }""", [method, path, body])

    def nav_labels(self, p):
        """The navigation entries drawn at this width (side bar or bottom bar + More sheet): href list."""
        hrefs = p.evaluate("""() => [...document.querySelectorAll('nav a[href^="#/"], nav [data-nav], [data-nav-id]')]
            .map(e => e.getAttribute('href') || e.getAttribute('data-nav') || e.getAttribute('data-nav-id'))""")
        return sorted({h for h in hrefs if h})


# --------------------------------------------------------------------------------------------- the walk (switch on)

# Pages of the navigation: hash, a selector that proves the page is drawn, English and German title text
TABS = [("chat", "#/chat", ".chatcomposer, .chatreadonly, .chatempty"),
        ("gallery", "#/gallery", ".tiles, .gallery, [data-view=gallery], .card"),
        ("company", "#/company", "[data-view=company]"),
        ("knowledge", "#/knowledge", "[data-view=knowledge]"),
        ("plans", "#/plans", "[data-view=plans]"),
        ("issues", "#/issues", "[data-view=issues]"),
        ("releases", "#/releases", "[data-view=releases]"),
        ("updates", "#/updates", "[data-view=updates]"),
        ("reports", "#/reports", "[data-testid=reports-empty], [data-testid=report-list], [data-testid=report-detail]")]
# What each role must see in the navigation (ids), and what the API answers to the same call
NAV_BY_ROLE = {"admin": {"chat", "gallery", "company", "knowledge", "plans", "issues", "releases", "updates", "reports"},
               "member": {"chat", "gallery", "company", "knowledge", "plans", "releases", "updates"},
               "guest": {"gallery", "company", "plans", "releases", "updates"}}
# (method, path, body) -> status per role. 401 = anonymous only; a write is refused for a member and a guest.
MATRIX = [("GET", "/api/firm", {"admin": 200, "member": 200, "guest": 200}),
          ("GET", "/api/firm/chat", {"admin": 200, "member": 200, "guest": 403}),
          ("GET", "/api/firm/knowledge", {"admin": 200, "member": 200, "guest": 403}),
          ("GET", "/api/firm/reports", {"admin": 200, "member": 403, "guest": 403}),
          ("GET", "/api/firm/capacity", {"admin": 200, "member": 200, "guest": 200}),
          ("GET", "/api/firm/flow", {"admin": 200, "member": 200, "guest": 200}),
          ("POST", "/api/firm/chat/messages", {"admin": 400, "member": 400, "guest": 403}),
          ("PUT", "/api/firm/knowledge/doc", {"admin": 400, "member": 403, "guest": 403}),
          ("GET", "/api/firm/issues", {"admin": 200, "member": 403, "guest": 403}),
          ("PUT", "/api/firm/chief/mode", {"admin": 400, "member": 403, "guest": 403}),
          ("POST", "/api/firm/capacity/departments/build/off", {"admin": 403, "member": 403, "guest": 403})]


# Findings that are the design of the page and unchanged since the old build (the old UI is measured as well)
EXCEPTIONS = [{"kind": "hole_in_grid", "pattern": "project: div.row",
               "reason": "project page: the provider chooser sits left and the Files button right on purpose, as in the old UI"}]


def tabs_visible(r, p):
    """Ids of the navigation entries the page offers at this width: side bar, or bottom bar plus the More sheet."""
    ids = set()
    side = p.locator("nav.sidenav")
    if side.count() and side.first.is_visible():
        hrefs = side.first.locator("a").evaluate_all("els => els.map(e => e.getAttribute('href'))")
    else:
        hrefs = p.locator("nav.bottomnav a").evaluate_all("els => els.map(e => e.getAttribute('href'))")
        more = p.locator("nav.bottomnav button")
        if more.count():
            more.first.click()
            p.wait_for_selector(".moresheet")
            hrefs += p.locator(".moresheet a").evaluate_all("els => els.map(e => e.getAttribute('href'))")
            p.keyboard.press("Escape")
            p.wait_for_timeout(300)
            if p.locator(".moresheet").count():
                p.locator(".moresheet .chip").first.click()
                p.wait_for_timeout(300)
    for h in hrefs:
        ids.add((h or "").replace("#/", "").split("/")[0])
    return ids


def walk_on(r, root):
    # ---- 1. login screen; a second administrator sets up the authenticator app, signs out and in with the second step
    #         (the passkey part of the second factor is walked by scripts/security_rundgang.py)
    cx, p = r.new_page()
    p.goto(root + "/")
    p.wait_for_selector(".tiles")
    r.shot(p, "01-login")
    r.pin_sign_in(p, root, OWNER)
    p.wait_for_selector(".hdr", timeout=slow(60000))
    r.header(p, OWNER)
    p.get_by_role("button", name="Sign-in security").click()
    p.wait_for_selector("text=Authenticator app")
    with p.expect_response(lambda x: x.url.endswith("/api/me/factors/totp/begin")) as resp:
        p.get_by_role("button", name="Set up authenticator app").click()
    secret = resp.value.json()["secret"]
    p.wait_for_selector("svg[aria-label], .qr, [data-qr]", timeout=slow(10000))
    step = [int(time.time()) // 30]                  # a code is accepted once, and only for a newer step than the last
    # On a busy machine the page needs longer than one 30-second step between the fill and the click: take a fresh
    # code for every attempt (a code is only accepted for a newer step than the last one used)
    for attempt in range(6):
        step[0] = max(step[0] + (1 if attempt else 0), int(time.time()) // 30)
        p.get_by_placeholder("6-digit code").fill(totp(secret, step[0] * 30))
        p.get_by_role("button", name="Turn on").click()
        try:
            p.wait_for_selector("text=Save your recovery codes", timeout=slow(8000))
            break
        except Exception:
            if attempt == 5:
                raise
    p.wait_for_selector("text=Save your recovery codes")
    r.shot(p, "02-recovery-codes")
    p.get_by_role("button", name="I saved them").click()
    r.close_dialogs(p)

    def next_code():
        """The code of the next unused 30-second step (the server accepts one step ahead; wait for the clock when needed)."""
        want = max(step[0] + 1, int(time.time()) // 30)      # not behind the clock (a slow machine), never a used step
        while int(time.time()) // 30 + 1 < want:
            time.sleep(1)
        step[0] = want
        return totp(secret, want * 30)

    r.header(p, "Sign out")
    r.pin_sign_in(p, root, OWNER)
    p.wait_for_selector("text=Second step")
    r.shot(p, "03-second-step")
    p.get_by_placeholder("6-digit code").fill("000000")        # a wrong code is refused with a visible message, then the right one
    p.get_by_role("button", name="Verify").click()
    p.wait_for_selector("[role=alert]", timeout=slow(15000))
    p.get_by_placeholder("6-digit code").fill(next_code())
    p.get_by_role("button", name="Verify").click()
    p.wait_for_selector(".hdr", timeout=slow(60000))
    # a critical write of a user with a factor asks for the code
    r.header(p, "Users")
    p.wait_for_selector("text=Add a user")
    p.get_by_placeholder("Name").last.fill("helper")
    p.get_by_placeholder("PIN (4–12 digits)").fill("1357")
    p.get_by_role("button", name="Add user").click()
    p.wait_for_selector("text=Confirm it's you")
    if p.get_by_role("button", name="Authenticator code").count():
        p.get_by_role("button", name="Authenticator code").click()
    r.shot(p, "04-confirm-with-code")
    p.get_by_placeholder("6-digit code").last.fill(next_code())
    p.get_by_role("button", name="Confirm", exact=True).click()
    p.wait_for_selector("text=helper", timeout=slow(20000))
    p.wait_for_selector("text=Confirm it's you", state="detached", timeout=slow(15000))
    r.check_errors(p, "second-factor")
    cx.close()

    # ---- the administrator without a factor does the rest; a critical write asks for the PIN
    cx, p = r.new_page()
    r.pin_sign_in(p, root, ADMIN)
    p.wait_for_selector(".hdr", timeout=slow(60000))

    def confirm_if_asked(timeout=slow(3000)):
        """The fresh confirmation dialog (PIN) when a critical write asks for it."""
        try:
            p.wait_for_selector("text=Confirm it's you", timeout=timeout)
        except Exception:
            # a miss is only believable when the dialog is really absent: say what the page shows (a slow page is not "no dialog")
            if p.locator("text=Confirm it's you").count():
                print("NOTE confirm dialog present but not seen as visible in %d ms (count %d)" % (timeout, p.locator("text=Confirm it's you").count()), file=sys.stderr)
            return False
        p.get_by_placeholder("PIN or password").fill(PIN)
        p.get_by_role("button", name="Confirm", exact=True).click()
        try:
            p.wait_for_selector("text=Confirm it's you", state="detached", timeout=slow(20000))
        except Exception:
            p.screenshot(path=os.path.join(r.out, "fail-confirm-%s.png" % r.tag))
            raise
        return True

    # ---- 2. every tab by the navigation, then the links of the company page
    for name, h, marker in TABS:
        p.goto(root + "/" + h)
        try:
            p.wait_for_selector(marker, timeout=slow(20000))
        except Exception:
            r.bad("tab-" + name, "page not drawn (%s)" % marker)
        p.wait_for_timeout(500)
        r.shot(p, "04-tab-%s" % name)
        if name == "gallery" and p.locator("[data-testid=quota-moved]").count():
            # a one-line notice must not be inflated (found by eye in the A4 walk-through: a column flex with a 16 rem basis
            # made it 340 px tall); three wrapped lines plus a button row stay well below 220 px even at 390
            h = p.locator("[data-testid=quota-moved]").bounding_box()["height"]
            if h > 220:
                r.bad("tab-gallery", "the quota notice card is %d px tall (inflated)" % h)
        r.check_errors(p, "tab-" + name)
    shown = tabs_visible(r, p)
    if shown != NAV_BY_ROLE["admin"]:
        r.bad("navigation", "admin sees %s, expected %s" % (sorted(shown), sorted(NAV_BY_ROLE["admin"])))
    p.goto(root + "/#/company")
    p.wait_for_selector("[data-view=company]")
    for link, marker in (("flow", "[data-request], .flowempty, [data-view=flow], .flowtabs"), ("capacity", "[data-dept]"),
                         ("quota", "[data-testid=quota-account]")):
        p.goto(root + "/#/company")
        p.wait_for_selector("a[data-link=%s]" % link)
        p.locator("a[data-link=%s]" % link).first.click()
        try:
            p.wait_for_selector(marker, timeout=slow(15000))
        except Exception:
            r.bad("company-" + link, "page behind the link not drawn (%s)" % marker)
        if ("/" + link) not in p.url:
            r.bad("company-" + link, "link led to %s" % p.url)
        r.shot(p, "05-company-%s" % link)
        r.check_errors(p, "company-" + link)

    # ---- 3. chat: the seeded conversation, a question answered by button, a proposal approved, a message sent
    p.goto(root + "/#/chat")
    p.wait_for_selector(".chatlist [data-id]")
    p.wait_for_selector("[data-card=question]")
    p.wait_for_selector("[data-card=proposal]")
    r.shot(p, "06-chat")
    p.locator("[data-card=question] .btn", has_text="Weather board").first.click()
    p.wait_for_function("document.querySelectorAll('[data-card=question] .btn').length === 0", timeout=slow(15000))
    confirm_if_asked(1500)
    p.locator("[data-card=proposal] .btn.primary").first.click()
    confirm_if_asked(5000)
    p.wait_for_function("document.querySelectorAll('[data-card=proposal] .btn.primary').length === 0", timeout=slow(20000))
    p.fill(".chatcomposer textarea", "Thanks, please keep me posted.")
    p.locator(".chatcomposer button[type=submit]").click()
    p.wait_for_selector("text=Thanks, please keep me posted.", timeout=slow(15000))
    r.shot(p, "07-chat-after")
    r.check_errors(p, "chat")

    # ---- 4. knowledge: new, search, edit, history, restore
    p.goto(root + "/#/knowledge/new/lesson")
    p.wait_for_selector("[data-testid=kn-name]")
    p.locator("[data-testid=kn-name]").fill("dark-theme-rule")
    p.locator("[data-testid=kn-desc]").fill("Keep both themes in step")
    p.locator("[data-testid=kn-body]").fill("# Dark theme\n\nBoth themes are measured in every change.\n")
    p.locator("[data-action=save]").click()
    confirm_if_asked(3000)
    p.wait_for_selector("[data-testid=knowledge-md]", timeout=slow(20000))
    r.shot(p, "08-knowledge-doc")
    p.locator("[data-action=edit]").click()
    p.wait_for_selector("[data-testid=kn-body]")
    p.locator("[data-testid=kn-body]").fill("# Dark theme\n\nBoth themes are measured in every change.\n\nAdded after the first review.\n")
    p.locator("[data-action=save]").click()
    confirm_if_asked(3000)
    p.wait_for_selector("[data-testid=knowledge-md]", timeout=slow(20000))
    p.goto(root + "/#/knowledge")
    p.wait_for_selector("[data-testid=knowledge-search]")
    p.locator("[data-testid=knowledge-search]").fill("themes")
    p.wait_for_selector(".kn-esnip mark", timeout=slow(15000))
    r.shot(p, "09-knowledge-search")
    p.locator("[data-testid=knowledge-search]").fill("zzzzqq")
    p.wait_for_selector("[data-testid=knowledge-nohits]", timeout=slow(15000))
    p.locator("[data-testid=knowledge-search]").fill("")
    p.goto(root + "/#/knowledge/history/lessons/dark-theme-rule.md")
    p.wait_for_selector("[data-testid=knowledge-revs] [data-rev]", timeout=slow(15000))
    if p.locator("[data-testid=knowledge-revs] [data-rev]").count() < 2:
        r.bad("knowledge-history", "two revisions expected after two saves")
    p.locator("[data-rev='1']").click()
    p.wait_for_selector("[data-testid=knowledge-diff]")
    r.shot(p, "10-knowledge-history")
    p.locator("[data-action=restore]").click()
    confirm_if_asked(3000)
    p.wait_for_selector("[role=status]", timeout=slow(15000))
    p.goto(root + "/#/knowledge/doc/lessons/dark-theme-rule.md")
    p.wait_for_selector("[data-testid=knowledge-md]")
    if "Added after the first review" in p.inner_text("[data-testid=knowledge-md]"):
        r.bad("knowledge-restore", "the restored revision still shows the later line")
    r.check_errors(p, "knowledge")

    # ---- 5. capacity and accounts are already walked above; the demo account shows up on the quota page
    p.goto(root + "/#/company/quota")
    p.wait_for_selector("[data-testid=quota-account]")
    r.shot(p, "11-quota")

    # ---- 6. two languages: the same pages in German
    for h, marker, need in (("#/chat", ".chatlist [data-id]", "Dein Chef"), ("#/company", "[data-view=company]", "Firma"),
                            ("#/knowledge", "[data-view=knowledge]", "Wissen")):
        p.goto(root + "/" + h)
        p.wait_for_selector(marker)
        r.set_language(p, "de")
        txt = p.inner_text("body")
        if need not in txt:
            r.bad("german-" + h[2:], "%r missing" % need)
        for en in ("Waiting for a reply", "Your Chief", "Search", "Projects", "Company", "Knowledge"):
            if re.search(r"\b%s\b" % re.escape(en), txt):
                r.bad("german-" + h[2:], "English text %r" % en)
        r.shot(p, "12-de-%s" % h[2:])
        r.set_language(p, "en")
    r.check_errors(p, "german")
    cx.close()

    # ---- 7. role matrix: member and guest see less, and the API says the same
    for role, who in (("member", MEMBER), ("guest", GUEST)):
        cx, p = r.new_page()
        r.pin_sign_in(p, root, who)
        p.wait_for_selector(".hdr", timeout=slow(60000))
        p.goto(root + "/#/company")
        p.wait_for_selector("[data-view=company]")
        r.shot(p, "13-%s-company" % role)
        shown = tabs_visible(r, p)
        if shown != NAV_BY_ROLE[role]:
            r.bad("matrix-" + role, "navigation shows %s, expected %s" % (sorted(shown), sorted(NAV_BY_ROLE[role])))
        for method, path, want in MATRIX:
            status, _ = r.api(p, method, path, {} if method != "GET" else None)
            if status != want[role]:
                r.bad("matrix-" + role, "%s %s answered %s, expected %s" % (method, path, status, want[role]))
        p.aiw_errors[:] = [e for e in p.aiw_errors if not e.startswith("HTTP 403 on a read")]   # the matrix calls above ask for them
        r.check_errors(p, "matrix-" + role)
        forbidden = ["#/reports", "#/issues"] + (["#/chat", "#/knowledge"] if role == "guest" else [])
        for route in forbidden:       # typed by hand: a page that says so, no raw text; the reads behind it answer 403
            p.goto(root + "/" + route)
            p.wait_for_timeout(1000)
            if p.locator(".chatcomposer, [data-testid=report-run], .iscase [data-action], [data-action=edit]").count():
                r.bad("matrix-" + role, "%s offers controls to a %s" % (route, role))
            r.shot(p, "15-%s-%s" % (role, route[2:]))
            p.aiw_errors[:] = [e for e in p.aiw_errors if not e.startswith("HTTP 403 on a read")]
        if role == "guest":
            pass
        else:
            p.goto(root + "/#/company")
            for sel in ("[data-action=off]", "[data-dept] [data-action]"):
                if p.locator(sel).count():
                    r.bad("matrix-member", "department switch %s shown to a member" % sel)
            p.goto(root + "/#/knowledge")
            p.wait_for_selector("[data-view=knowledge]")
            r.shot(p, "14-member-knowledge")
        r.check_errors(p, "matrix-" + role)
        cx.close()
    # anonymous: every firm route is 401 (the page is not signed in)
    cx, p = r.new_page()
    p.goto(root + "/")
    p.wait_for_selector(".tiles")
    for method, path, _ in MATRIX:
        status, _ = r.api(p, method, path, {} if method != "GET" else None)
        if status not in (401, 403):
            r.bad("matrix-anonymous", "%s %s answered %s" % (method, path, status))
    cx.close()


# --------------------------------------------------------------------------------- the walk (switch off = the old app)

# The Providers dialog gained the guided Claude sign-in and a Copilot entry since the old build, independent of the company
# switch (CHANGELOG 0.56 - 0.68): it is photographed and checked for company parts, but not compared pixel by pixel.
SCENES_OFF = ("gallery", "providers", "project")
COMPARED = ("gallery", "project")


COLOUR_LIMIT = 64      # summed channel difference that counts as "another pixel": ignores a tweaked tint, not moved or new elements

# The header is left out and each page is compared from its "Check for updates" button down: the language switch is not behind
# the company switch (public first, docs/i18n.md) and the phone header became a menu sheet since the old build, also
# independent of the switch. Only what is below the header must be the old app.
DIFF_JS = """async ([a, b, limit, topA, topB]) => {
    const load = (src) => new Promise((ok, no) => { const i = new Image(); i.onload = () => ok(i); i.onerror = no; i.src = src })
    const [ia, ib] = [await load(a), await load(b)]
    if (ia.width !== ib.width) return {size: [ia.width, ia.height, ib.width, ib.height]}
    const w = ia.width, h = Math.min(ia.height - topA, ib.height - topB)
    const grab = (i, top) => { const c = document.createElement('canvas'); c.width = w; c.height = h
        const x = c.getContext('2d'); x.drawImage(i, 0, top, w, h, 0, 0, w, h); return x.getImageData(0, 0, w, h).data }
    const [da, db] = [grab(ia, topA), grab(ib, topB)]
    const oc = document.createElement('canvas'); oc.width = w; oc.height = h
    const ox = oc.getContext('2d'); ox.fillStyle = '#fff'; ox.fillRect(0, 0, w, h)
    const od = ox.getImageData(0, 0, w, h)
    let n = 0, x0 = 1e9, y0 = 1e9, x1 = -1, y1 = -1
    for (let k = 0; k < da.length; k += 4) {
        if (Math.abs(da[k] - db[k]) + Math.abs(da[k + 1] - db[k + 1]) + Math.abs(da[k + 2] - db[k + 2]) > limit) {
            n++; od.data[k] = 255; od.data[k + 1] = 0; od.data[k + 2] = 0
            const px = (k / 4) % w, py = Math.floor(k / 4 / w)
            x0 = Math.min(x0, px); x1 = Math.max(x1, px); y0 = Math.min(y0, py); y1 = Math.max(y1, py) } }
    ox.putImageData(od, 0, 0)
    return {share: n / (w * h), box: n ? [x0, y0, x1, y1] : null, png: oc.toDataURL('image/png')}
}"""


def pixel_diff(page, a, b, top_a=0, top_b=0):
    """(share of differing pixels below the headers, bounding box or None) of two PNG files, computed in the browser (no
    imaging library needed); (None, sizes) when the images are not the same width."""
    def url(path):
        return "data:image/png;base64," + base64.b64encode(open(path, "rb").read()).decode()
    got = page.evaluate(DIFF_JS, [url(a), url(b), COLOUR_LIMIT, top_a, top_b])
    if "size" in got:
        return None, got["size"]
    if got["share"]:       # the places that differ, in red on white, next to the photos
        with open(a.replace(".png", "-diff.png"), "wb") as f:
            f.write(base64.b64decode(got["png"].split(",", 1)[1]))
    return got["share"], got["box"]


def scenes_off(r, root, label):
    """The README scenes of one instance (signed in with the PIN): returns {scene: png path}."""
    cx, p = r.new_page()
    paths, tops = {}, {}
    scale = 2 if r.b <= 500 else 1

    def photo(name):
        paths[name] = r.shot(p, "%s-%s" % (label, name))
        # the page is compared from the "Check for updates" button down (the first thing under the header in both builds)
        tops[name] = max(0, int(scale * p.evaluate("""(() => { const b = [...document.querySelectorAll('button')]
            .find((x) => /check for updates/i.test(x.textContent)); return b ? b.getBoundingClientRect().top : 0 })()""")) - 2)
    r.pin_sign_in(p, root, ADMIN)
    p.wait_for_selector(".hdr", timeout=slow(60000))
    p.wait_for_selector("text=Weather board")
    photo("gallery")
    r.header(p, "Providers")
    p.wait_for_selector("[role=dialog], .scrim")
    photo("providers")
    r.close_dialogs(p)
    p.get_by_text("Weather board").first.click()
    p.wait_for_timeout(1500)
    photo("project")
    r.check_errors(p, label)
    return cx, p, paths, tops


def walk_off(r, root_new, root_old, basis, tolerance):
    cx, p, new, new_tops = scenes_off(r, root_new, "off")
    # structure: nothing of the company part is drawn or asked for
    if p.locator("nav.sidenav, nav.bottomnav").count():
        r.bad("switch-off", "a navigation is drawn")
    for h in ("#/company", "#/chat", "#/knowledge", "#/updates"):
        p.goto(root_new + "/" + h)
        p.wait_for_timeout(700)
        if p.locator("[data-view=company], [data-view=knowledge], .chatcomposer").count():
            r.bad("switch-off", "firm route %s drew a page" % h)
    own_calls = sorted({u.split("/api/", 1)[1] for u in p.aiw_firm_calls})
    me = r.api(p, "GET", "/api/me")[1] or {}
    if (me.get("firm") or {}).get("on"):
        r.bad("switch-off", "/api/me says the company part is on")
    for path in ("/api/firm", "/api/firm/chat", "/api/firm/knowledge", "/api/firm/capacity", "/api/firm/chief/status"):
        status = r.api(p, "GET", path)[0]
        if status != 404:
            r.bad("switch-off", "GET %s answered %s, expected 404" % (path, status))
    if own_calls:
        r.bad("switch-off", "the page asked for %s" % own_calls[:5])
    cx.close()
    if not basis:
        r.notes.append("switch off: no old UI build (--basis-dist), image comparison skipped")
        return
    cx2, p2, old, old_tops = scenes_off(r, root_old, "old")
    for scene in COMPARED:
        share, box = pixel_diff(p2, new[scene], old[scene], new_tops[scene], old_tops[scene])
        if share is None:
            r.bad("switch-off-" + scene, "images differ in size %s" % (box,))
            continue
        elif share > tolerance:
            r.bad("switch-off-" + scene, "%.2f %% of the pixels differ from the old UI (box %s)" % (share * 100, box))
        r.notes.append("switch off %s %s: %.3f %% differ%s" % (scene, r.tag, share * 100, " box %s" % (box,) if box else ""))
    cx2.close()


# ---------------------------------------------------------------------------------------------------------- main

def patch_clicks():
    """WebKit can hang on the click's frame clock (the page is fine, the actionability wait never ends under load): a click
    that times out is sent from inside the page, as scripts/layout_check.py does."""
    from playwright.sync_api import Locator, TimeoutError as PwTimeout  # noqa: PLC0415
    original = Locator.click

    def click(self, *a, **k):
        k.setdefault("timeout", slow(8000))
        try:
            return original(self, *a, **k)
        except PwTimeout as e:
            if not self.count():
                return      # the click went out and only the wait after it hung: the element is gone, the page has moved on
            self.first.dispatch_event("click", timeout=slow(20000))
    Locator.click = click


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=os.environ.get("RUNDGANG_OUT"), required=not os.environ.get("RUNDGANG_OUT"))
    ap.add_argument("--dist", default="")
    ap.add_argument("--basis-dist", default="", help="build of the old UI (last tag before the company part)")
    ap.add_argument("--basis-ref", default="", help="build the old UI from this git tag (needs node and `npm ci`), e.g. v0.54.1")
    ap.add_argument("--breiten", default="390,1512")
    ap.add_argument("--farben", default="hell,dunkel")
    ap.add_argument("--engine", default="")
    ap.add_argument("--python", default="")
    ap.add_argument("--tolerance", type=float, default=0.001,
                    help="share of pixels that may differ from the old UI in the switch-off scenes (0.01 = 1 percent; the default lets the animated dots of the building chip pass)")
    ap.add_argument("--teil", default="on,off", help="which parts: on, off or both")
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    dist = a.dist or unpack("dist.tgz") or os.path.join(ROOT, "frontend", "dist")
    if not os.path.isfile(os.path.join(dist, "index.html")):
        sys.exit("no built UI found: run `cd frontend && npm run build` or pass --dist")
    basis = a.basis_dist or unpack("basis.tgz") or (build_basis(a.basis_ref) if a.basis_ref and "off" in a.teil else "")
    from playwright.sync_api import sync_playwright
    patch_clicks()
    problems, findings, browsers, notes = [], [], set(), []
    widths = [int(x) for x in a.breiten.split(",")]
    schemes = a.farben.split(",")
    parts = a.teil.split(",")
    py = python_with_flask(a.python)
    with sync_playwright() as pw:
        for farbe in schemes:
            for b in widths:
                eng_name = a.engine or ("webkit" if b <= 500 else "chromium")
                browsers.add(eng_name)
                br = None
                try:
                    br = getattr(pw, eng_name).launch()
                    r = Round(br, eng_name, b, farbe, a.out, problems, findings, notes)
                    if "on" in parts:
                        proc, port, data = start_backend(py, dist, True)       # fresh accounts per round
                        try:
                            walk_on(r, "http://localhost:%d" % port)            # localhost: a secure context for passkeys
                        except Exception as e:
                            r.dump_failure()
                            problems.append("on %s: %s" % (r.tag, (str(e).splitlines() or ["error"])[0][:300]))
                            print("\n".join(str(e).splitlines()[:14]), file=sys.stderr)
                        finally:
                            stop_backend(proc, data)
                    if "off" in parts:
                        new_p, new_port, new_data = start_backend(py, dist, False)
                        old = start_backend(py, basis, False) if basis else None
                        try:
                            walk_off(r, "http://localhost:%d" % new_port, "http://localhost:%d" % old[1] if old else "", basis,
                                     a.tolerance)
                        except Exception as e:
                            r.dump_failure()
                            problems.append("off %s: %s" % (r.tag, (str(e).splitlines() or ["error"])[0][:300]))
                            print("\n".join(str(e).splitlines()[:14]), file=sys.stderr)
                        finally:
                            stop_backend(new_p, new_data)
                            if old:
                                stop_backend(old[0], old[2])
                except Exception as e:   # one failed round (or a browser that does not start) must not hide the others
                    problems.append("%s %d %s: %s" % (eng_name, b, farbe, (str(e).splitlines() or ["error"])[0][:300]))
                finally:
                    if br is not None:
                        br.close()
    data = layout_check.report(findings, EXCEPTIONS, widths, ["light" if s == "hell" else "dark" for s in schemes],
                               sorted(browsers), "interim acceptance milestone 1 (real backends)")
    layout_check.write(data, a.out)
    print(data["line"])
    for n in sorted(set(notes)):
        print("NOTE:", n)
    print("PROBLEMS:", problems or "none")
    return 1 if problems or data["open"] else 0


if __name__ == "__main__":
    sys.exit(main())
