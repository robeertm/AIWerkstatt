"""Walk-through of the updater settings on the updates view (#/updates, own stack card): fixture + intercepted API answers, no backend.

Scenes: automatic night update off, switched on (status line), hold and release, the "Back to ..." dialog (sends the rollback
request) and the going-back banner, an install without an updater (one click "Set up the updater", no command text anywhere), the
German card. Every scene is photographed and measured with scripts/layout_check.py. Extra assertions: no command text in the
card, tap targets of at least 44 px on the phone, no raw text, no sideways scroll. Exit 1 on a failed assertion or open findings.
Run (after `cd frontend && npm run build`):
  python3 scripts/updater_settings_rundgang.py --out OUT [--breiten 390,1512] [--farben hell] [--engine webkit|chromium] [--dist DIR]
"""
import argparse
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = next((r for r in (os.environ.get("REPO"), os.getcwd(), os.path.dirname(HERE))
             if r and os.path.isfile(os.path.join(r, "scripts", "layout_check.py"))), os.path.dirname(HERE))
sys.path[:0] = [HERE, os.path.join(ROOT, "scripts")]
import company_rundgang as co  # noqa: E402
import errors_rundgang as base  # noqa: E402
import layout_check  # noqa: E402
import update_rundgang as upd  # noqa: E402
import demo_world as world  # noqa: E402
import updates_rundgang as ur  # noqa: E402  (watch fixture)


def settings(**kw):
    d = {"auto": False, "hold": None, "current": world.VERSION, "window": "02:00-05:00", "check_enabled": True, "updater": True,
         "previous": "0.9.0", "last_auto": None}
    d.update(kw)
    return d


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=os.environ.get("RUNDGANG_OUT"), required=not os.environ.get("RUNDGANG_OUT"))
    ap.add_argument("--dist", default="")
    ap.add_argument("--breiten", default="390,1512")
    ap.add_argument("--farben", default="hell")
    ap.add_argument("--engine", default="")
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    from playwright.sync_api import sync_playwright
    srv = upd.serve(upd.find_dist(a.dist))
    root = "http://127.0.0.1:%d" % srv.server_address[1]
    problems, findings, browsers = [], [], set()
    widths = [int(x) for x in a.breiten.split(",")]
    schemes = a.farben.split(",")
    names = ("flow", "capacity", "book", "quota", "register", "audit", "events", "accounts", "update_watch", "trains", "tiers", "plans")
    features = [{"key": k, "title": k, "purpose": "", "label_key": "firm.feature." + k, "env": "X", "enabled": True} for k in names]
    with sync_playwright() as pw:
        for farbe in schemes:
            for b in widths:
                eng_name = a.engine or ("webkit" if b <= 500 else "chromium")
                try:
                    br = getattr(pw, eng_name).launch()
                except Exception as e:  # noqa: BLE001
                    if a.engine or eng_name != "webkit":
                        raise
                    print("webkit not available (%s), using chromium" % str(e).splitlines()[0])
                    eng_name = "chromium"
                    br = pw.chromium.launch()
                browsers.add(eng_name)
                opts = dict(viewport={"width": b, "height": 844 if b <= 500 else 900},
                            color_scheme="dark" if farbe == "dunkel" else "light", reduced_motion="reduce")
                if b <= 500:
                    opts.update(is_mobile=True, has_touch=True, device_scale_factor=2)
                cx = br.new_context(**opts)
                cx.add_init_script("localStorage.setItem('aiw_onboarded','1')")
                state = {"settings": settings(), "calls": [], "view": ur.watch()}

                def route(r):
                    path = r.request.url.split(root)[-1].split("?")[0]
                    m = r.request.method
                    if path == "/api/me":
                        st, data = 200, {"logged_in": True, "user": {"name": "demo", "role": "admin", "emoji": "🙂"},
                                         "firm": {"on": True, "env": "AIWERKSTATT_FIRM", "features": features}}
                    elif path == "/api/firm":
                        st, data = 200, co.firm(control=True)
                    elif path == "/api/firm/update-watch" and m == "GET":
                        st, data = 200, state["view"]
                    elif path == "/api/firm/related":
                        st, data = 200, {"items": [], "apps": [], "can_edit": False}
                    elif path in ("/api/firm/register", "/api/firm/quota"):
                        st, data = 404, {"error": "nope"}
                    elif path == "/api/update":
                        st, data = 200, {"current": world.VERSION, "latest": world.VERSION, "update_available": False,
                                         "url": "https://example.org/r", "held": state["settings"]["hold"]}
                    elif path == "/api/update/settings" and m == "GET":
                        st, data = 200, state["settings"]
                    elif path == "/api/update/settings" and m == "PUT":
                        body = json.loads(r.request.post_data or "{}")
                        state["calls"].append(("settings", body))
                        if "auto" in body:
                            state["settings"]["auto"] = body["auto"]
                        if "hold" in body:
                            state["settings"]["hold"] = world.VERSION if body["hold"] else None
                        st, data = 200, state["settings"]
                    elif path == "/api/update/rollback" and m == "POST":
                        state["calls"].append(("rollback", json.loads(r.request.post_data or "{}")))
                        st, data = 202, {"ok": True, "target": state["settings"]["previous"]}
                    elif path == "/api/update/setup-updater" and m == "POST":
                        state["calls"].append(("setup", {}))
                        state["settings"]["updater"] = True
                        st, data = 200, {"ok": True, "result": "created"}
                    elif path == "/api/health":
                        st, data = 200, {"ok": True, "version": world.VERSION, "providers": []}
                    else:
                        st, data = base.answers([base.PROJ])(path)
                    r.fulfill(status=st, content_type="application/json", body=json.dumps(data))

                p = cx.new_page()
                p.route("**/api/**", route)

                def shot(name):
                    p.wait_for_timeout(700)
                    p.evaluate("document.getAnimations().forEach(x => { try { if (x.effect && x.effect.getTiming().iterations !== Infinity) x.finish() } catch (e) {} })")
                    p.wait_for_timeout(100)
                    p.screenshot(path=os.path.join(a.out, "%s-%d-%s.png" % (name, b, farbe)), full_page=True)
                    txt = p.inner_text("body")
                    for bad in ("Failed to fetch", "HTTP 4", "HTTP 5", "undefined", "NaN", "[object", '{"', "update.", "updates.", "firm.", "docker compose", "git checkout"):
                        if re.search(r"(?<![A-Za-z])" + re.escape(bad), txt):
                            problems.append("%s %d %s: raw or command text %r" % (name, b, farbe, bad))
                    if p.evaluate("document.documentElement.scrollWidth > document.documentElement.clientWidth"):
                        problems.append("%s %d %s: horizontal scroll" % (name, b, farbe))
                    for f in layout_check.measure(p, b, eng_name, farbe):
                        f["element"] = "%s: %s" % (name, f.get("element", ""))
                        findings.append(f)

                def small_taps(sel, label):
                    if b > 500:
                        return
                    bad = p.evaluate("(s) => [...document.querySelectorAll(s)].filter(e => e.getBoundingClientRect().height < 43.5).map(e => e.textContent.trim().slice(0, 20))", sel)
                    if bad:
                        problems.append("%s %d %s: tap targets under 44 px %r" % (label, b, farbe, bad))

                p.goto(root + "/#/updates")
                p.wait_for_selector("[data-section=update-settings]", timeout=30000)
                small_taps("[data-section=update-settings] .btn, .updauto", "settings controls")
                shot("01-off")
                p.locator("[data-action=auto-switch]").click()
                p.wait_for_selector("[data-state=auto-line]")
                if ("settings", {"auto": True}) not in state["calls"]:
                    problems.append("auto %d %s: wrong request %r" % (b, farbe, state["calls"]))
                shot("02-auto-on")
                p.locator("[data-action=hold]").click()
                p.wait_for_selector("[data-state=hold-line]")
                shot("03-held")
                p.locator("[data-action=hold]").click()
                p.wait_for_selector("[data-state=hold-line]", state="detached")
                p.locator("[data-action=back]").click()
                p.wait_for_selector("[role=dialog]")
                small_taps("[role=dialog] .btn", "back dialog")
                shot("04-back-dialog")
                p.locator("[data-action=go-back]").click()
                p.wait_for_selector("[role=status]")
                if ("rollback", {"when": "now"}) not in state["calls"]:
                    problems.append("back %d %s: wrong request %r" % (b, farbe, state["calls"]))
                shot("05-going-back")
                # no updater: one click, no command
                state["settings"] = settings(updater=False)
                p.goto(root + "/#/updates")
                p.reload(wait_until="load")
                p.wait_for_selector("[data-state=no-updater]", timeout=30000)
                small_taps("[data-action=setup-updater]", "setup button")
                shot("06-no-updater")
                p.locator("[data-action=setup-updater]").click()
                p.wait_for_selector("[data-state=no-updater]", state="detached")
                if ("setup", {}) not in state["calls"]:
                    problems.append("setup %d %s: no request" % (b, farbe))
                shot("07-updater-added")
                # German
                state["settings"] = settings(auto=True)
                p.evaluate("localStorage.setItem('aiw_lang','de')")
                p.reload(wait_until="load")
                p.wait_for_selector("[data-section=update-settings]", timeout=30000)
                if "Nachts automatisch aktualisieren" not in p.inner_text("body"):
                    problems.append("de %d %s: German text missing" % (b, farbe))
                shot("08-de")
                p.evaluate("localStorage.setItem('aiw_lang','en')")
                cx.close()
                br.close()
    srv.shutdown()
    data = layout_check.report(findings, [], widths, ["light" if s == "hell" else "dark" for s in schemes],
                               sorted(browsers), "updater settings (fixture)")
    layout_check.write(data, a.out)
    print(data["line"])
    print("PROBLEMS:", problems or "none")
    return 1 if problems or data["open"] else 0


if __name__ == "__main__":
    sys.exit(main())
