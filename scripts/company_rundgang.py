"""Walk-through of the company view #/company (fixture + intercepted API answers, no backend).

Scenes: the org chart with a running demo task (Chief card set up, Build and Review with slot tiles, the watchers), the side
sheet with the live feed of that task, the kill switch dialog (PIN), the German page, the member view (no controls), a
guest (no content) and a pool without a limit (Chief not set up). Every scene is photographed and measured with scripts/layout_check.py. Extra
assertions: cards of one row end on the same line (+-1 px), tiles of one row are equally high, no raw text, the sheet
opens and closes, the kill button asks for the PIN and sends it, tap targets are at least 44 px on the phone.
Exit 1 on a failed assertion, raw text or open layout findings.
Run (after `cd frontend && npm run build`):
  python3 scripts/company_rundgang.py --out OUT [--breiten 390,1512] [--farben hell,dunkel] [--engine webkit|chromium] [--dist DIR]
"""
import argparse
import datetime
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = next((r for r in (os.environ.get("REPO"), os.getcwd(), os.path.dirname(HERE))
             if r and os.path.isfile(os.path.join(r, "scripts", "layout_check.py"))), os.path.dirname(HERE))
sys.path[:0] = [HERE, os.path.join(ROOT, "scripts")]
import errors_rundgang as base  # noqa: E402  (fixtures)
import layout_check  # noqa: E402
import update_rundgang as upd  # noqa: E402  (static server, dist lookup)
import demo_world as world  # noqa: E402  (one demo world for all pictures)

def _tile(i):
    thread, title, project, model, _label, _role, minutes = world.RUNS[i]
    return {"state": "busy", "thread_id": thread, "title": title, "project": project, "model": model,
            "started_at": (datetime.datetime.utcnow() - datetime.timedelta(minutes=minutes)).strftime("%Y-%m-%d %H:%M:%S")}


BUSY, BUSY2, REVIEW = _tile(0), _tile(1), _tile(2)
IDLE = {"state": "idle"}
def _iso(minutes):
    return (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")


SERVICES = [
    {"name": "firm-worker", "title": "Company worker", "purpose": "Runs the schedulers", "state": "ok", "last_run": _iso(-1),
     "next_run": _iso(0.4), "stale": False, "off": False, "detail": "alive", "reports_to": "chief"},
    {"name": "firm-events-retention", "title": "Event retention", "purpose": "Deletes events", "state": "ok",
     "last_run": _iso(-25), "next_run": _iso(35), "stale": False, "off": False, "detail": "", "reports_to": "chief"},
    {"name": "update-watch", "title": "Update watch",
     "purpose": "Checks opted-in containers for new images; observe by default, apply with before/after check and rollback",
     "state": "ok", "last_run": _iso(-1), "next_run": _iso(0.5), "stale": False, "off": False,
     "detail": "5 watched", "reports_to": "chief"},
]


def firm(content=True, control=True, limited=True, services=SERVICES):
    if not content:
        return {"format": "firm-view/1", "content": False, "can_control": False, "departments": [], "services": [],
                "chief": {"state": "not_set_up", "mode": None, "model": None, "last_run": None, "open_questions": 0},
                "pool": {"max": None, "active": None, "waiting": 0}}
    if limited:
        build = {"id": "build", "reports_to": "chief", "total": world.BUILD_SLOTS, "busy": 2, "idle": world.BUILD_SLOTS - 2,
                 "tiles": [BUSY, BUSY2] + [IDLE] * (world.BUILD_SLOTS - 2), "more": 0}
        review = {"id": "review", "reports_to": "chief", "total": world.REVIEW_SLOTS, "busy": 1, "idle": world.REVIEW_SLOTS - 1, "tiles": [REVIEW], "more": 0}
        pool = {"max": world.SLOTS_MAX, "active": world.BUSY, "waiting": world.WAITING_FOR_SLOT}
    else:
        build = {"id": "build", "reports_to": "chief", "total": None, "busy": 2, "idle": None, "tiles": [BUSY, BUSY2], "more": 0}
        review = {"id": "review", "reports_to": "chief", "total": None, "busy": 0, "idle": None, "tiles": [], "more": 0}
        pool = {"max": None, "active": None, "waiting": 0}
    # limited pool: a set-up Chief (entry C1: mode, model, last wake, open questions + proposals); unlimited: not set up yet
    chief = ({"state": "asleep", "mode": "observe", "model": "claude-opus-5-5", "last_run": _iso(-40), "open_questions": world.OPEN_FOR_YOU}
             if limited else {"state": "not_set_up", "mode": None, "model": None, "last_run": None, "open_questions": 0})
    return {"format": "firm-view/1", "content": True, "can_control": control, "departments": [build, review], "services": services,
            "chief": chief, "pool": pool}


LIVE = {"entries": [{"seq": 1, "act": "read", "text": "Reading src/cart.ts", "at": 1764670000},
                    {"seq": 2, "act": "edit", "text": "Editing src/cart.ts", "at": 1764670020},
                    {"seq": 3, "act": "bash", "text": "Running the tests", "at": 1764670040}],
        "offset": 3, "live": True, "model": "claude-sonnet-5-5", "effort": "high", "last_activity": 1764670040, "now": 1764670050,
        "started": 1764670000}


def find_dist(arg):
    """The built UI: --dist, frontend/dist of the repo, or a flat copy (index.html + assets side by side) next to this script."""
    for d in (arg, os.path.join(ROOT, "frontend", "dist"), os.environ.get("RUNDGANG_BEILAGE"), HERE, "/beilage"):
        if d and os.path.isfile(os.path.join(d, "index.html")):
            return d
    sys.exit("no built UI found: run `cd frontend && npm run build` or pass --dist")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=os.environ.get("RUNDGANG_OUT"), required=not os.environ.get("RUNDGANG_OUT"))
    ap.add_argument("--dist", default="")
    ap.add_argument("--breiten", default="390,1512")
    ap.add_argument("--farben", default="hell,dunkel")
    ap.add_argument("--engine", default="")
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    from playwright.sync_api import sync_playwright
    srv = upd.serve(find_dist(a.dist))
    root = "http://127.0.0.1:%d" % srv.server_address[1]
    problems, findings, browsers = [], [], set()
    widths = [int(x) for x in a.breiten.split(",")]
    schemes = a.farben.split(",")
    with sync_playwright() as pw:
        for farbe in schemes:
            for b in widths:
                eng_name = a.engine or ("webkit" if b <= 500 else "chromium")
                browsers.add(eng_name)
                br = getattr(pw, eng_name).launch()
                opts = dict(viewport={"width": b, "height": 844 if b <= 500 else 900},
                            color_scheme="dark" if farbe == "dunkel" else "light", reduced_motion="reduce")
                if b <= 500:
                    opts.update(is_mobile=True, has_touch=True, device_scale_factor=2)
                cx = br.new_context(**opts)
                cx.add_init_script("localStorage.setItem('aiw_onboarded','1')")
                sent = []

                def page(view, role="admin"):
                    p = cx.new_page()
                    get = base.answers([base.PROJ])

                    def route(r):
                        path = r.request.url.split(root)[-1].split("?")[0]
                        if path == "/api/me":
                            me = json.loads(json.dumps(base.ADMIN))
                            me["user"]["role"] = role
                            me["firm"] = {"on": True, "env": "AIWERKSTATT_FIRM", "features": [{"key": "book", "enabled": True}]}
                            return r.fulfill(status=200, content_type="application/json", body=json.dumps(me))
                        if path == "/api/firm":
                            return r.fulfill(status=200, content_type="application/json", body=json.dumps(view))
                        if path == "/api/firm/related":   # the "related apps" card loads it (empty list: card stays quiet)
                            return r.fulfill(status=200, content_type="application/json",
                                             body=json.dumps({"items": [], "apps": [], "can_edit": False}))
                        if path.startswith("/api/firm/services/") and r.request.method == "POST":
                            body = json.loads(r.request.post_data or "{}")
                            sent.append((path, body))
                            if body.get("pin") != "123456":
                                return r.fulfill(status=403, content_type="application/json", body=json.dumps({"error": "Wrong PIN."}))
                            return r.fulfill(status=200, content_type="application/json", body=json.dumps({"ok": True, "changed": True, "service": SERVICES[2]}))
                        if path.startswith("/api/threads/") and path.endswith("/live"):
                            first = "offset=0" in r.request.url
                            return r.fulfill(status=200, content_type="application/json",
                                             body=json.dumps(LIVE if first else dict(LIVE, entries=[])))
                        st, data = get(path)
                        r.fulfill(status=st, content_type="application/json", body=json.dumps(data))
                    p.route("**/api/**", route)
                    return p

                def shot(p, name):
                    p.wait_for_timeout(700)
                    p.evaluate("document.getAnimations().forEach(a => { try { if (a.effect && a.effect.getTiming().iterations !== Infinity) a.finish() } catch (e) {} })")
                    p.wait_for_timeout(100)
                    p.screenshot(path=os.path.join(a.out, "%s-%d-%s.png" % (name, b, farbe)), full_page=name.startswith("01"))
                    txt = p.inner_text("body")
                    for bad in ("Failed to fetch", "HTTP ", "undefined", "NaN", "[object", '{"', "firm-worker",
                                "firm-events", "update-watch", "thread_id"):
                        if bad in txt:
                            problems.append("%s %d %s: raw text %r" % (name, b, farbe, bad))
                    key = re.search(r"\b(?:company|nav|firm|err|app)\.[a-z][A-Za-z]+", txt)
                    if key:
                        problems.append("%s %d %s: raw catalog key %r" % (name, b, farbe, key.group(0)))
                    for f in layout_check.measure(p, b, eng_name, farbe):
                        f["element"] = "%s: %s" % (name, f.get("element", ""))
                        findings.append(f)

                def edges(p, selector):
                    return p.evaluate("(s) => [...document.querySelectorAll(s)].map(e => { const r = e.getBoundingClientRect(); return {top: Math.round(r.top), bottom: Math.round(r.bottom), left: Math.round(r.left), right: Math.round(r.right), h: Math.round(r.height)} })", selector)

                def same_row_flush(label, p, selector):
                    rows = {}
                    for e in edges(p, selector):
                        rows.setdefault(e["top"] // 8, []).append(e)
                    for r in rows.values():
                        if len(r) > 1 and max(x["bottom"] for x in r) - min(x["bottom"] for x in r) > 1:
                            problems.append("%s %d %s: bottom edges of one row differ (%r)" % (label, b, farbe, r))

                # 1. the org chart
                p = page(firm())
                p.goto(root + "/#/company")
                p.wait_for_selector("[data-node=build]")
                p.wait_for_selector("[data-node=services] [data-service]")
                for sel in ("[data-node=chief]", "[data-node=build]", "[data-node=review]", "[data-node=services]"):
                    if not p.locator(sel).count():
                        problems.append("org chart %d %s: %s missing" % (b, farbe, sel))
                if p.locator("[data-tile=busy]").count() != 3 or p.locator("[data-tile=idle]").count() != 2:
                    problems.append("org chart %d %s: tile counts (busy %d, idle %d)" % (b, farbe, p.locator("[data-tile=busy]").count(), p.locator("[data-tile=idle]").count()))
                same_row_flush("departments", p, ".orgrow > .orgcard")
                same_row_flush("services", p, ".orgsvc")
                same_row_flush("tiles", p, "[data-node=build] .orgtile")
                if b >= 720:
                    tops = {e["top"] for e in edges(p, ".orgrow > .orgcard")}
                    if len(tops) != 1:
                        problems.append("org chart %d %s: departments are not side by side" % (b, farbe))
                else:
                    small = [e for e in edges(p, "[data-node=services] .btn, [data-tile=busy]") if e["h"] < 44]
                    if small:
                        problems.append("org chart %d %s: tap targets under 44 px %r" % (b, farbe, small))
                if "5 containers watched" not in p.inner_text("[data-service=update-watch]"):
                    problems.append("org chart %d %s: update watch line missing" % (b, farbe))
                if p.locator("[data-service=update-watch][data-state=error]").count():
                    problems.append("org chart %d %s: update watch shows an error in the demo" % (b, farbe))
                # header: phone = logo + at most two symbols and a menu sheet; wide = full row, one line
                hdr = edges(p, ".hdr")[0]
                if b <= 500:
                    if hdr["h"] > 90:
                        problems.append("header %d %s: %d px high, the phone header must stay one slim row" % (b, farbe, hdr["h"]))
                    small = [e for e in edges(p, ".hdrphone .chip") if e["h"] < 44 or (e["right"] - e["left"]) < 44]
                    if small or len(edges(p, ".hdrphone .chip")) > 2:
                        problems.append("header %d %s: phone symbols %r" % (b, farbe, edges(p, ".hdrphone .chip")))
                    if p.locator(".hdrwide").is_visible():
                        problems.append("header %d %s: wide buttons shown on the phone" % (b, farbe))
                elif hdr["h"] > 90:
                    problems.append("header %d %s: wide header wraps (%d px)" % (b, farbe, hdr["h"]))
                # the update check row sits in the content column (same left edge as the page title)
                if p.locator(".updcheck").count():
                    title_left = edges(p, ".firmtitle")[0]["left"]
                    row_left = p.evaluate("(() => { const r = document.querySelector('.updcheck .chip').getBoundingClientRect(); return Math.round(r.left) })()")
                    if abs(title_left - row_left) > 1:
                        problems.append("update check %d %s: left edge %d, page content %d" % (b, farbe, row_left, title_left))
                shot(p, "01-company")
                if b <= 500:
                    p.locator("[data-hdr=menu]").click()
                    p.wait_for_selector(".hdrsheet [role=dialog]")
                    menu = p.inner_text(".hdrsheet [role=dialog]")
                    for need in ("Providers", "Usage", "Sign out", "Language"):
                        if need not in menu:
                            problems.append("header menu %d %s: %r missing" % (b, farbe, need))
                    small = [e for e in edges(p, ".hdrsheet .navitem") if e["h"] < 44]
                    if small:
                        problems.append("header menu %d %s: tap targets under 44 px %r" % (b, farbe, small))
                    shot(p, "08-header-menu")
                    p.keyboard.press("Escape")
                    p.wait_for_timeout(200)

                # 2. side sheet with the live feed of the running task
                p.locator("[data-tile=busy]").first.click()
                p.wait_for_selector("[data-sheet='11'] .livebox")
                if "Reading src/cart.ts" not in p.inner_text("[data-sheet='11']"):
                    problems.append("sheet %d %s: live feed not shown" % (b, farbe))
                shot(p, "02-sheet")
                p.keyboard.press("Escape")
                p.wait_for_timeout(200)
                if p.locator("[data-sheet]").count():
                    problems.append("sheet %d %s: stays open after Escape" % (b, farbe))

                # 3. kill switch: asks for the PIN, a wrong one is explained, the right one goes through
                p.locator("[data-service=update-watch] .btn").click()
                p.wait_for_selector("form[role=dialog]")
                shot(p, "03-kill-dialog")
                p.fill("form[role=dialog] input", "999999")
                p.locator("form[role=dialog] button[type=submit]").click()
                p.wait_for_selector("form[role=dialog] [role=alert]")
                if "PIN" not in p.inner_text("form[role=dialog] [role=alert]"):
                    problems.append("kill %d %s: wrong PIN not explained" % (b, farbe))
                p.fill("form[role=dialog] input", "123456")
                p.locator("form[role=dialog] button[type=submit]").click()
                p.wait_for_function("document.querySelectorAll('form[role=dialog]').length === 0")
                if not any(x[0] == "/api/firm/services/update-watch/off" and x[1].get("pin") == "123456" for x in sent):
                    problems.append("kill %d %s: request not sent (%r)" % (b, farbe, sent))
                p.close()

                # 4. German
                p = page(firm())
                p.goto(root + "/#/company")
                p.wait_for_selector("[data-node=build]")
                if b <= 500:
                    p.locator("[data-hdr=menu]").click()      # phone: the language switch lives in the menu
                    p.select_option(".hdrsheet select.langsel", "de")
                    p.keyboard.press("Escape")
                else:
                    p.select_option("select.langsel", "de")
                p.wait_for_selector("text=Wachen")
                german = p.inner_text("[data-node=services]")
                for en in ("Update watch", "Company worker", "Event retention", "opted-in", "Runs the schedulers", "Deletes events", "5 watched", "containers watched"):
                    if en in german:
                        problems.append("german %d %s: English register text %r" % (b, farbe, en))
                if "Update-Wache" not in german or "Ereignis-Aufräumer" not in german or "Firma-Arbeiter" not in german:
                    problems.append("german %d %s: register names not translated" % (b, farbe))
                if "5 Container beobachtet" not in german:
                    problems.append("german %d %s: update watch line missing" % (b, farbe))
                shot(p, "04-company-de")
                p.evaluate("localStorage.setItem('aiw_lang', 'en')")      # the choice is remembered: back to English for the rest
                p.close()

                # 5. member: the same chart, no emergency buttons
                p = page(firm(control=False), role="member")
                p.goto(root + "/#/company")
                p.wait_for_selector("[data-node=services] [data-service]")
                if p.locator("[data-service] .btn").count():
                    problems.append("member %d %s: emergency button shown" % (b, farbe))
                shot(p, "05-member")
                p.close()

                # 6. guest: no content
                p = page(firm(content=False), role="guest")
                p.goto(root + "/#/company")
                p.wait_for_selector("[data-view=company] >> text=company details")
                if p.locator("[data-node]").count():
                    problems.append("guest %d %s: chart drawn" % (b, farbe))
                shot(p, "06-guest")
                p.close()

                # 7. pool without a limit: only busy tiles, an empty Review card is still a card
                p = page(firm(limited=False))
                p.goto(root + "/#/company")
                p.wait_for_selector("[data-node=review]")
                if p.locator("[data-tile=idle]").count():
                    problems.append("unlimited %d %s: idle tiles drawn" % (b, farbe))
                same_row_flush("departments", p, ".orgrow > .orgcard")
                shot(p, "07-unlimited")
                p.close()
                cx.close()
                br.close()
    srv.shutdown()
    data = layout_check.report(findings, [], widths, ["light" if s == "hell" else "dark" for s in schemes],
                               sorted(browsers), "company view (fixture)")
    layout_check.write(data, a.out)
    print(data["line"])
    print("PROBLEMS:", problems or "none")
    return 1 if problems or data["open"] else 0


if __name__ == "__main__":
    sys.exit(main())
