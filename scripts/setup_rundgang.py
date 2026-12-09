"""First-start walk-through of the setup wizard (plan entry E1) against a REAL backend on an EMPTY data folder.

Each round starts a fresh instance (throwaway data directory, one admin, no project, no provider key) and walks it like a
person who has just installed the app:

* **Company on, first start** (``AIWERKSTATT_FIRM=on``, the way the company is switched on until the default flips):
  sign in, the wizard opens by itself, every step (welcome, providers, mode, budgets, summary) is photographed, the mode
  "simple" with demo data is finished, the Chief opens, the company is visible (navigation, company page, demo note in
  the knowledge store), the adapted tour opens, the settings page lists every function (locked protections disabled),
  one function is switched off, the emergency stop removes the company at once and the switch brings it back, the
  wizard opens again from the settings and can be left without a change.
* **Company off, nothing set** (the app as before): no wizard, no settings entry, no navigation, no request to
  ``/api/firm``, a ``#/settings`` hash shows the projects, ``/api/me`` carries no ``setup`` entry.

Both in English and in German. Every scene is measured with scripts/layout_check.py. Exit 1 on a failed step, raw text, a
console error or open layout findings.

Run (after `cd frontend && npm run build`; the backend needs Flask, the browser part Playwright):
  python3 scripts/setup_rundgang.py --out OUT [--breiten 390,1512] [--farben hell,dunkel] [--engine webkit|chromium]
On the review runner pack the build next to the script (dist.tgz) like acceptance_rundgang.py. The review image of the NAS has no
Flask: run it with `nas_rundgang.py --lokal` (the Pi with its shared UI venv; the backend uses the system python3, `--python`
names another) while the Pi load is below 15, or on a machine that has Flask, requests and Playwright.
"""
import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import acceptance_rundgang as base  # noqa: E402  (helpers: Round, free_port, python_with_flask, unpack, slow, patch_clicks)
import layout_check  # noqa: E402

ROOT, BACKEND, slow = base.ROOT, base.BACKEND, base.slow
ADMIN, PIN = "boss", "2468"

SEED = r"""
import store
store.ensure_seed()
for u in store.list_users():
    store.remove_user(u["name"]) if u["name"] != "admin" else None
store.add_user("%(a)s", "%(p)s", role="admin")
store.remove_user("admin")
""" % {"a": ADMIN, "p": PIN}

WORDS = {
    "en": {"next": "Next", "finish": "Finish setup", "skip": "Skip for now", "help": "Help", "chief": "Open the Chief",
           "stop": "Emergency stop", "start": "Switch the company on", "run": "Run the setup again",
           "demo_note": "Welcome to the demo company", "company": "Company settings"},
    "de": {"next": "Weiter", "finish": "Einrichtung abschließen", "skip": "Jetzt überspringen", "help": "Hilfe", "chief": "Chef öffnen",
           "stop": "Notaus", "start": "Firma einschalten", "run": "Einrichtung erneut starten",
           "demo_note": "Willkommen in der Demo-Firma", "company": "Firmen-Einstellungen"},
}

EXCEPTIONS = []


def start_backend(py, dist, firm):
    data = tempfile.mkdtemp(prefix="aiw-e1-rundgang-")
    env = dict(os.environ, AIWERKSTATT_DATA=data, AIWERKSTATT_WORKSPACES=os.path.join(data, "ws"),
               AIWERKSTATT_BACKGROUND="off", AIWERKSTATT_UPDATE_CHECK="off", AIWERKSTATT_DIST=dist, PYTHONPATH=BACKEND,
               AIWERKSTATT_KNOWLEDGE_ROOT=os.path.join(data, "knowledge"))
    for k in [k for k in env if k.startswith("AIWERKSTATT_FIRM")]:
        del env[k]
    if firm:
        env["AIWERKSTATT_FIRM"] = "on"
    subprocess.run([py, "-c", SEED], cwd=BACKEND, env=env, check=True, capture_output=True)
    port = base.free_port()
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


def stop_backend(proc, data):
    proc.terminate()
    try:
        proc.wait(timeout=20)
    except subprocess.TimeoutExpired:
        proc.kill()
    shutil.rmtree(data, True)


class probing:
    """Reads that are EXPECTED to be refused (the company is off: 404) are not page errors: the response watcher of the
    base round skips them while this is active."""

    def __init__(self, p):
        self.p = p

    def __enter__(self):
        self.p.aiw_probe = True

    def __exit__(self, *exc):
        self.p.aiw_probe = False


def has_nav(p):
    return p.locator("nav.sidenav, nav.bottomnav").count() > 0


def walk_first_start(r, root, lang):
    w = WORDS[lang]
    tag = lang
    cx, p = r.new_page(lang)
    r.pin_sign_in(p, root, ADMIN)
    p.wait_for_selector(".hdr", timeout=slow(60000))
    # ---- the wizard opens by itself, once
    p.wait_for_selector("[data-wizard=welcome]", timeout=slow(30000))
    r.shot(p, "wiz-1-welcome-%s" % tag)
    r.check_errors(p, "wizard welcome")
    p.get_by_role("button", name=w["next"]).click()
    p.wait_for_selector("[data-wizard=providers]")
    r.shot(p, "wiz-2-providers-%s" % tag)
    p.get_by_role("button", name=w["next"]).click()
    p.wait_for_selector("[data-wizard=mode]")
    if p.get_by_role("button", name=w["next"]).is_enabled():
        r.bad("wizard mode", "Next is enabled before a mode is chosen")
    r.shot(p, "wiz-3-mode-%s" % tag)
    p.locator("[data-mode=simple]").click()
    p.get_by_role("button", name=w["next"]).click()
    p.wait_for_selector("[data-wizard=quota]")
    r.shot(p, "wiz-4-quota-%s" % tag)
    p.get_by_role("button", name=w["next"]).click()
    p.wait_for_selector("[data-wizard=summary]")
    p.locator(".wzcheck input").check()
    r.shot(p, "wiz-5-summary-%s" % tag)
    # the back button leads to the step before and the choice is kept
    p.get_by_role("button", name="Back" if lang == "en" else "Zurück").click()
    p.wait_for_selector("[data-wizard=quota]")
    p.get_by_role("button", name=w["next"]).click()
    p.wait_for_selector("[data-wizard=summary]")
    p.get_by_role("button", name=w["finish"]).click()
    p.wait_for_selector("[data-wizard=done]", timeout=slow(30000))
    r.shot(p, "wiz-6-done-%s" % tag)
    r.check_errors(p, "wizard finish")
    # ---- the company is visible
    p.get_by_role("link", name=w["chief"]).click()
    p.wait_for_selector("[data-firm=on]", timeout=slow(30000))
    if not has_nav(p):
        r.bad("company", "no navigation after the wizard")
    r.shot(p, "company-home-%s" % tag)
    p.goto(root + "/#/company")
    p.wait_for_selector("[data-view=company]", timeout=slow(30000))
    r.shot(p, "company-%s" % tag)
    p.goto(root + "/#/knowledge")
    p.wait_for_selector("[data-view=knowledge]", timeout=slow(30000))
    p.get_by_text(w["demo_note"]).first.wait_for(timeout=slow(20000))
    st, me = r.api(p, "GET", "/api/me")
    if st != 200 or me["setup"]["state"] != "done" or me["setup"]["mode"] != "simple" or not me["setup"]["demo"]:
        r.bad("state", "unexpected setup state %r" % (me.get("setup") if me else None))
    if [f["enabled"] for f in me["firm"]["features"] if f["key"] == "issues"] != [False]:
        r.bad("state", "the simple mode must leave the issue watch off")
    # ---- the adapted tour (help)
    p.evaluate("localStorage.removeItem('aiw_onboarded')")
    r.header(p, w["help"])
    p.wait_for_selector("[data-onboarding=firm]")
    r.shot(p, "tour-%s" % tag)
    p.keyboard.press("Escape")
    r.close_dialogs(p)
    # ---- the settings page
    p.goto(root + "/#/settings")
    p.wait_for_selector(".settingspage [data-switch]", timeout=slow(30000))
    rows = p.locator("[data-switch]").count()
    if rows != 18:
        r.bad("settings", "expected 18 function rows, found %d" % rows)
    locked = p.locator("[data-switch][data-state=locked] input")
    if locked.count() != 5 or any(locked.nth(i).is_enabled() for i in range(locked.count())):
        r.bad("settings", "the five protections must be listed and disabled")
    if p.locator("[data-switch=issues]").get_attribute("data-state") != "off":
        r.bad("settings", "the issue watch must show as off in the simple mode")
    r.shot(p, "settings-%s" % tag)
    p.locator("[data-switch=plans] input").click()          # a controlled checkbox flips only after the server answered
    p.wait_for_selector("[data-switch=plans][data-state=off]", timeout=slow(20000))
    st, page = r.api(p, "GET", "/api/setup/switches")
    if st != 200 or [x for x in page["areas"] if x["key"] == "plans"][0]["own"] is not False:
        r.bad("settings", "the plans switch was not stored")
    if any(not d["ok"] for d in page["defaults"]):
        r.bad("settings", "a safe default does not hold: %r" % [d for d in page["defaults"] if not d["ok"]])
    # ---- emergency stop: the company is gone at once, the page says so, the switch brings it back
    with probing(p):      # a poll of the chat badge that was already on its way when the stop came is answered 404 once
        p.get_by_role("button", name=w["stop"]).click()
        p.wait_for_selector("[data-emergency]", timeout=slow(20000))
        # the notice is drawn from the answer of the stop, the navigation follows with the next /api/me: give it a moment
        # on a slow machine before calling it still drawn
        for _ in range(int(slow(10000) / 250)):
            if not has_nav(p):
                break
            p.wait_for_timeout(250)
        if has_nav(p):
            r.bad("stop", "the navigation is still drawn after the emergency stop")
        st, _ = r.api(p, "GET", "/api/firm")
        if st != 404:
            r.bad("stop", "/api/firm answers %s after the emergency stop (expected 404)" % st)
        r.shot(p, "settings-stopped-%s" % tag)
        p.wait_for_timeout(slow(1500))
    p.get_by_role("button", name=w["start"]).click()
    p.wait_for_selector("[data-firm=on]", timeout=slow(30000))
    if p.locator("[data-switch=plans]").get_attribute("data-state") != "off":
        r.bad("stop", "the earlier choice for plans was lost by the stop")
    # ---- run the wizard again from the settings and leave it without a change
    p.get_by_role("button", name=w["run"]).click()
    p.wait_for_selector("[data-wizard]")
    r.shot(p, "wiz-again-%s" % tag)
    p.get_by_role("button", name=w["skip"]).click()
    p.wait_for_selector("[data-wizard]", state="detached")
    st, me = r.api(p, "GET", "/api/me")
    if me["setup"]["state"] != "done":
        r.bad("again", "skipping the repeated wizard changed the state to %s" % me["setup"]["state"])
    r.check_errors(p, "first start")
    cx.close()


def walk_off(r, root, lang):
    w = WORDS[lang]
    cx, p = r.new_page(lang)
    r.pin_sign_in(p, root, ADMIN)
    p.wait_for_selector(".hdr", timeout=slow(60000))
    p.wait_for_timeout(slow(1500))
    if p.locator("[data-wizard]").count():
        r.bad("off", "the wizard opened on an instance with the company off")
    if p.locator("[data-hdr=settings]").count() or p.get_by_text(w["company"]).count():
        r.bad("off", "a company settings entry is offered although nothing was switched on")
    if has_nav(p):
        r.bad("off", "a navigation is drawn with the company off")
    st, me = r.api(p, "GET", "/api/me")
    if "setup" in me:
        r.bad("off", "/api/me carries a setup entry on an untouched instance")
    p.goto(root + "/#/settings")
    p.wait_for_selector(".tiles, .gallery, .card", timeout=slow(20000))
    if p.locator(".settingspage").count():
        r.bad("off", "#/settings opened although it is not offered")
    r.shot(p, "off-%s" % lang)
    if p.aiw_firm_calls:
        r.bad("off", "the page called /api/firm: %r" % p.aiw_firm_calls[:3])
    with probing(p):
        st, _ = r.api(p, "GET", "/api/firm")
    if st != 404:
        r.bad("off", "/api/firm answers %s (expected 404)" % st)
    # the setup route itself is for admins and works while the company is off
    st, info = r.api(p, "GET", "/api/setup")
    if st != 200 or info["available"] or info["state"] != "pending" or info["mode"] != "off":
        r.bad("off", "unexpected /api/setup on an untouched instance: %s %r" % (st, info))
    r.check_errors(p, "off")
    cx.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=os.environ.get("RUNDGANG_OUT"), required=not os.environ.get("RUNDGANG_OUT"))
    ap.add_argument("--dist", default="")
    ap.add_argument("--breiten", default="390,1512")
    ap.add_argument("--farben", default="hell,dunkel")
    ap.add_argument("--engine", default="")
    ap.add_argument("--python", default="")
    ap.add_argument("--sprachen", default="en,de")
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    dist = a.dist or base.unpack("dist.tgz") or os.path.join(ROOT, "frontend", "dist")
    if not os.path.isfile(os.path.join(dist, "index.html")):
        sys.exit("no built UI found: run `cd frontend && npm run build` or pass --dist")
    from playwright.sync_api import sync_playwright
    base.patch_clicks()
    problems, findings, browsers, notes = [], [], set(), []
    widths = [int(x) for x in a.breiten.split(",")]
    schemes = a.farben.split(",")
    langs = a.sprachen.split(",")
    py = base.python_with_flask(a.python)
    with sync_playwright() as pw:
        for farbe in schemes:
            for b in widths:
                eng_name = a.engine or ("webkit" if b <= 500 else "chromium")
                browsers.add(eng_name)
                br = None
                try:
                    br = getattr(pw, eng_name).launch()
                    r = base.Round(br, eng_name, b, farbe, a.out, problems, findings, notes)
                    for lang in langs:
                        for firm, walk in ((True, walk_first_start), (False, walk_off)):
                            proc, port, data = start_backend(py, dist, firm)
                            try:
                                walk(r, "http://localhost:%d" % port, lang)
                            except Exception as e:
                                r.dump_failure()
                                problems.append("%s %s %s: %s" % (walk.__name__, lang, r.tag, (str(e).splitlines() or ["error"])[0][:300]))
                                print("\n".join(str(e).splitlines()[:14]), file=sys.stderr)
                            finally:
                                stop_backend(proc, data)
                except Exception as e:
                    problems.append("%s %d %s: %s" % (eng_name, b, farbe, (str(e).splitlines() or ["error"])[0][:300]))
                finally:
                    if br is not None:
                        br.close()
    data = layout_check.report(findings, EXCEPTIONS, widths, ["light" if s == "hell" else "dark" for s in schemes],
                               sorted(browsers), "first start and setup wizard (real backend, empty data folder)")
    layout_check.write(data, a.out)
    print(data["line"])
    for n in sorted(set(notes)):
        print("NOTE:", n)
    print("PROBLEMS:", problems or "none")
    return 1 if problems or data["open"] else 0


if __name__ == "__main__":
    sys.exit(main())
