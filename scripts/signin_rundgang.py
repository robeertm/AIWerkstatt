"""Walk-through of the guided subscription sign-in (Providers dialog) against a REAL backend.

Starts the web app (Flask development server, throwaway data directory) with the built UI. The sign-in helper
(agent-runner/signin.py) runs as a child process instead of a container (AIWERKSTATT_SIGNIN_LOCAL=1) and drives the
CLI stand-in backend/tests/fixtures/fake_claude_cli.py, which prints what the real CLI prints. Links to the provider's
sign-in page are answered by a local stand-in page (no network).

Clicks through: Providers dialog before connecting (big button) -> step 1 with the sign-in button -> step 2 with the
code box -> a wrong code (plain error) -> try again with the right code -> connected with end date and test result ->
"other ways" with an API key pasted (cost warning) -> a token whose test says "ended" -> renewal banner -> one click
opens the renewal. One scene in German. Every scene is photographed and measured with scripts/layout_check.py;
exit 1 on a failed step, raw text or open layout findings.

Run (after `cd frontend && npm run build`; the backend needs Flask, the browser part Playwright):
  python3 scripts/signin_rundgang.py --out OUT [--breiten 390,1512] [--farben hell,dunkel] [--engine webkit|chromium]
"""
import argparse
import os
import re
import shutil
import socket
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
FIXTURE = os.path.join(BACKEND, "tests", "fixtures", "fake_claude_cli.py")
ADMIN, PIN = "chief", "2468"
SUB = "".join(["sk-", "ant-", "oat01-"])
API = "".join(["sk-", "ant-", "api03-"])

SEED = r"""
import store
store.ensure_seed()
store.add_user("%(a)s", "%(p)s", role="admin")
store.remove_user("admin")
""" % {"a": ADMIN, "p": PIN}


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


def fake_cli(folder):
    path = os.path.join(folder, "claude")
    with open(path, "w", encoding="utf-8") as f, open(FIXTURE, encoding="utf-8") as src:
        f.write("#!%s\n" % sys.executable + src.read())
    os.chmod(path, 0o755)
    return path


def start_backend(py, dist):
    data = tempfile.mkdtemp(prefix="aiw-signin-rundgang-")
    env = dict(os.environ, AIWERKSTATT_DATA=data, AIWERKSTATT_WORKSPACES=os.path.join(data, "ws"),
               AIWERKSTATT_BACKGROUND="off", AIWERKSTATT_UPDATE_CHECK="off", AIWERKSTATT_FIRM="",
               AIWERKSTATT_SIGNIN_LOCAL="1", AIWERKSTATT_SIGNIN_CLI=fake_cli(data),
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
    problems, findings, browsers = [], [], set()
    widths = [int(x) for x in a.breiten.split(",")]
    schemes = a.farben.split(",")
    py = python_with_flask(a.python)
    with sync_playwright() as pw:
        for farbe in schemes:
            for b in widths:
                proc, port, data = start_backend(py, dist)
                eng_name = a.engine or ("webkit" if b <= 500 else "chromium")
                browsers.add(eng_name)
                br = None
                try:
                    br = getattr(pw, eng_name).launch()
                    run_round(br, eng_name, "http://127.0.0.1:%d" % port, b, farbe, a.out, problems, findings)
                except Exception as e:
                    problems.append("%s %d %s: %s" % (eng_name, b, farbe, (str(e).splitlines() or ["error"])[0][:300]))
                    print("\n".join(str(e).splitlines()[:14]), file=sys.stderr)   # Playwright says why (covered, moving, …)
                finally:
                    if br is not None:
                        br.close()
                    proc.terminate()
                    proc.wait(timeout=20)
                    shutil.rmtree(data, True)
    data = layout_check.report(findings, [], widths, ["light" if s == "hell" else "dark" for s in schemes],
                               sorted(browsers), "guided subscription sign-in (real backend)")
    layout_check.write(data, a.out)
    print(data["line"])
    print("PROBLEMS:", problems or "none")
    return 1 if problems or data["open"] else 0


def run_round(br, eng, root, b, farbe, out, problems, findings):
    opts = dict(viewport={"width": b, "height": 844 if b <= 500 else 900},
                color_scheme="dark" if farbe == "dunkel" else "light", reduced_motion="reduce")
    if b <= 500:
        opts.update(is_mobile=True, has_touch=True, device_scale_factor=2)
    tag = "%d-%s" % (b, farbe)

    def shot(p, name, lang="en"):
        p.wait_for_timeout(500)
        p.screenshot(path=os.path.join(out, "%s-%s.png" % (name, tag)), full_page=False)
        txt = p.inner_text("body")
        for bad in ("Failed to fetch", "undefined", "NaN", "[object", '{"', "Unknown"):
            if bad in txt:
                problems.append("%s %s: raw text %r" % (name, tag, bad))
        for key in re.findall(r"\b(?:signin|providers)\.[a-zA-Z][\w.]*", txt):
            problems.append("%s %s: raw key %r" % (name, tag, key))
        if re.search(r"sk-ant-(?:oat|api)\d\d-[A-Za-z0-9_\-]{8,}", txt):
            problems.append("%s %s: a secret is visible on the page" % (name, tag))
        for f in layout_check.measure(p, b, eng, farbe):
            f["element"] = "%s: %s" % (name, f.get("element", ""))
            findings.append(f)

    def new_page(lang="en"):
        cx = br.new_context(**opts)
        cx.add_init_script("localStorage.setItem('aiw_onboarded','1'); localStorage.setItem('aiw_lang','%s')" % lang)
        # the provider's sign-in page: a local stand-in, the walk-through never goes online
        cx.route(re.compile(r"https://claude\.ai/.*"), lambda r: r.fulfill(
            status=200, content_type="text/html", body="<h1>Sign-in page stand-in</h1><p>Code: good#state</p>"))
        page = cx.new_page()
        page.set_default_timeout(60000)      # WebKit on a busy machine needs longer than 30 s for "stable"
        return cx, page

    def sign_in(p):
        p.goto(root + "/")
        p.wait_for_selector(".pinpad, .tiles")
        if not p.locator(".pinpad").count():      # with one account the PIN pad shows right away
            p.get_by_role("button", name=ADMIN).first.click()
        for d in PIN:
            p.locator(".pinpad").get_by_role("button", name=d, exact=True).click()
        p.locator(".pinpad .primary").click()
        p.wait_for_selector(".hdr", timeout=20000)

    def header(p, label):
        wide = p.locator(".hdrwide").get_by_role("button", name=label)
        if wide.count() and wide.first.is_visible():
            wide.first.click()
            return
        p.locator("[data-hdr=menu]").click()
        p.locator(".hdrsheet").get_by_role("button", name=label).first.click()

    def close_dialog(p):
        for _ in range(3):
            if not p.locator(".scrim").count():
                return
            btn = p.locator(".scrim button:has-text('close')")
            if btn.count():
                btn.first.click()
            else:
                p.keyboard.press("Escape")
            p.wait_for_timeout(300)

    def scenes(p, cx):
        sign_in(p)
        header(p, "Providers")
        p.wait_for_selector("text=Connect my Claude subscription")
        shot(p, "01-providers-not-connected")
        p.get_by_role("button", name="Connect my Claude subscription").click()
        link = p.get_by_role("link", name=re.compile("Open Claude sign-in"))
        link.wait_for(timeout=20000)
        if not (link.get_attribute("href") or "").startswith("https://claude.ai/oauth/authorize?"):
            problems.append("step1 %s: sign-in link not the one the CLI printed" % tag)
        shot(p, "02-step1-open-page")
        with cx.expect_page() as popup:
            link.click()
        popup.value.close()
        box = p.get_by_placeholder("Code from the sign-in page")
        box.wait_for()
        if p.locator(".si").get_by_role("button", name="Connect", exact=True).is_enabled():
            problems.append("step2 %s: Connect enabled without a code" % tag)
        shot(p, "03-step2-paste-code")
        box.fill("wrong#code")
        p.locator(".si").get_by_role("button", name="Connect", exact=True).click()
        p.wait_for_selector("text=The code was not accepted", timeout=20000)
        shot(p, "04-wrong-code")
        p.get_by_role("button", name=re.compile("Try again")).click()
        link = p.get_by_role("link", name=re.compile("Open Claude sign-in"))
        link.wait_for(timeout=20000)
        with cx.expect_page() as popup:
            link.click()
        popup.value.close()
        p.get_by_placeholder("Code from the sign-in page").fill("good#state")
        p.locator(".si").get_by_role("button", name="Connect", exact=True).click()
        p.wait_for_selector("text=Connected with your subscription", timeout=20000)
        p.wait_for_selector("text=Test call worked", timeout=30000)
        if not p.locator("text=/Valid until .* \\(365 more days\\)/").count():
            problems.append("connected %s: end date line missing" % tag)
        shot(p, "05-connected")
        # other ways: an API key pasted where a subscription was meant
        p.once("dialog", lambda d: d.accept())
        p.get_by_role("button", name="Disconnect").click()
        p.wait_for_selector("text=Connect my Claude subscription")
        p.locator("summary", has_text="I already have a code").click()
        p.get_by_placeholder(re.compile("Paste the long code")).fill(API + "k" * 90)
        p.wait_for_selector("text=It costs extra for every use", timeout=10000)
        connect = p.locator("[data-provider=claude]").get_by_role("button", name="Connect", exact=True)
        if connect.is_enabled():
            problems.append("api key %s: Connect enabled before saying yes to the cost" % tag)
        shot(p, "06-api-key-warning")
        # a pasted token whose test says the sign-in ended -> banner -> one click renews
        p.get_by_placeholder(re.compile("Paste the long code")).fill(SUB + "e" * 80 + "EXPIRED")
        p.wait_for_selector("text=This is a subscription code", timeout=10000)
        connect.click()
        p.wait_for_selector("text=The sign-in has ended. Please renew it.", timeout=30000)
        close_dialog(p)
        p.reload()
        p.wait_for_selector("[data-banner=renew]", timeout=20000)
        shot(p, "07-renew-banner")
        p.locator("[data-banner=renew]").get_by_role("button", name=re.compile("Renew")).click()
        p.get_by_role("link", name=re.compile("Open Claude sign-in")).wait_for(timeout=20000)
        shot(p, "08-renew-one-click")
        p.get_by_role("button", name="Cancel").click()

    cx, p = new_page()
    try:
        scenes(p, cx)
    except Exception:
        p.screenshot(path=os.path.join(out, "error-%s.png" % tag))   # where it stopped, for the finding
        raise
    finally:
        cx.close()

    cx, p = new_page("de")
    try:
        sign_in(p)
        header(p, "Anbieter")
        p.wait_for_selector("text=Mit deinem Abo verbunden")     # connected in the English round, test said: ended
        shot(p, "09-german-ended", "de")
        p.locator("[data-provider=claude]").get_by_role("button", name=re.compile("Erneuern")).click()
        p.get_by_role("link", name=re.compile("Claude-Anmeldung öffnen")).wait_for(timeout=20000)
        shot(p, "10-german-step1", "de")
        p.get_by_role("button", name="Abbrechen").click()
    except Exception:
        p.screenshot(path=os.path.join(out, "error-de-%s.png" % tag))
        raise
    finally:
        cx.close()


if __name__ == "__main__":
    sys.exit(main())
