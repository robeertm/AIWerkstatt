"""Walk-through of the releases page #/releases (fixture + intercepted API answers, no backend).

Scenes: five repos (last gate red, running gate, waiting for approval, unreleased work without a train, quiet); the list in
the order stuck (waiting for approval, red), running, work, quiet; the approval panel (the button stays off until the words are typed exactly, then it
asks for the token and approves with it); the train start; the German page; the page as a member (no access, no request to
the document). Every scene is photographed and measured with scripts/layout_check.py. Extra assertions: seven stations in
one row, cards of one row end on the same line, no raw text, tap targets of at least 44 px on the phone, no sideways scroll.
Exit 1 on a failed assertion, raw text or open layout findings.
Run (after `cd frontend && npm run build`):
  python3 scripts/releases_rundgang.py --out OUT [--breiten 390,1512] [--farben hell,dunkel] [--engine webkit|chromium] [--dist DIR]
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

PIPE = ["frozen", "gating", "awaiting_approval", "tagging", "waiting_release", "verifying", "promoting"]


def iso(hours):
    return (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")


def pipeline(at, bad=None):
    out = []
    for i, p in enumerate(PIPE):
        out.append({"id": p, "status": "done" if i < at else bad or "current" if i == at else "pending"})
    return out


def step(nr, kind, title, status, detail="", seconds=None, log=None):
    return {"nr": nr, "kind": kind, "title": title, "status": status, "detail": detail, "seconds": seconds, "log": log}


LOG = "collecting tests\n112 passed in 41.2s\nscan: 0 blocking findings"


def train(tid, state, version, at, bad=None, steps=(), error="", hours=2.0, phrase=None):
    return {"id": tid, "state": state, "open": state in PIPE, "version": version, "tag": "v" + version, "commit": "0123456789ab",
            "created": iso(hours), "finished": None if state in PIPE else iso(hours - 0.5), "created_by": "demo", "since": iso(hours),
            "hours": hours if state in PIPE else None, "stalled": False, "error": error, "release_url": "",
            "pipeline": pipeline(at, bad), "steps": list(steps), "verify": [], "bump": "minor",
            **({"phrase": phrase} if phrase else {})}


def repo(rid, name, state, main, latest, nxt, count, entries=(), tr=None, blocker=None, actions=None, ahead=0):
    return {"id": rid, "name": name, "remote": "demo/" + rid, "project": None, "kind": "release", "branch": "main", "enabled": True,
            "approval": "manual", "release_by": "train", "refreshing": False, "train": tr, "blocker": blocker,
            "status": {"ok": True, "error": "", "state": state, "fetched_at": iso(0.05), "age_s": 120,
                       "main": {"version": main, "commit": "0123456789ab", "ahead": ahead},
                       "latest": {"version": latest, "tag": "v" + latest, "highest_tag": latest, "lagging": False},
                       "unreleased": {"count": count, "shown": [{"section": s, "text": t} for s, t in entries], "more": 0,
                                      "bump": "minor" if count else None, "next_version": nxt if count else None}},
            "actions": actions or {"start": tr is None, "refresh": True, "cancel": bool(tr and tr["open"]), "approve": bool(tr and tr["state"] == "awaiting_approval")}}


def document():
    red = train(7, "red", "2.4.0", 1, "failed", [
        step(1, "branch", "Branch check", "green", "branch is up to date", 4),
        step(2, "tests", "Test suite", "red", "2 failed", 63, "FAILED tests/test_cart.py::test_total\n2 failed, 110 passed in 63.0s"),
        step(3, "scan", "Leak scan", "waiting")], error="gate was red", hours=5)
    run = train(8, "gating", "1.9.0", 1, steps=[
        step(1, "branch", "Branch check", "green", "", 3), step(2, "tests", "Test suite", "running", "", None, LOG),
        step(3, "scan", "Leak scan", "waiting")], hours=0.4)
    wait = train(9, "awaiting_approval", "3.1.0", 2, steps=[
        step(1, "branch", "Branch check", "green", "", 3), step(2, "tests", "Test suite", "green", "", 58, LOG),
        step(3, "scan", "Leak scan", "green", "0 blocking", 9)], hours=1.5, phrase="shop@0123456789ab v3.1.0")
    repos = [
        repo("quiet", "Quiet library", "current", "1.2.0", "1.2.0", "", 0),
        repo("work", "Docs site", "unreleased", "0.8.0", "0.7.2", "0.8.0", 3,
             [("Added", "Search box on every page"), ("Fixed", "Broken anchor links in the install guide"), ("Changed", "Faster build")], ahead=6),
        repo("shop", "Demo shop", "unreleased", "3.1.0", "3.0.4", "3.1.0", 2, [("Added", "Order history"), ("Fixed", "Cart total rounding")], wait,
             {"code": "approval", "detail": "", "hours": 1.5, "on_it": "admin"}, ahead=9),
        repo("api", "Demo API", "unreleased", "1.9.0", "1.8.2", "1.9.0", 1, [("Added", "Pagination")], run),
        repo("app", "Demo app", "unreleased", "2.4.0", "2.3.0", "2.4.0", 2, [("Added", "Dark mode"), ("Fixed", "Login redirect")], red,
             {"code": "red", "detail": "gate was red", "hours": 5.0, "on_it": "admin"}, ahead=4),
    ]
    return {"format": "releases/1", "generated": iso(0), "paused": False, "can_write": True, "stations": PIPE, "repos": repos}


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
    srv = upd.serve(upd.find_dist(a.dist))
    root = "http://127.0.0.1:%d" % srv.server_address[1]
    problems, findings, browsers = [], [], set()
    widths = [int(x) for x in a.breiten.split(",")]
    schemes = a.farben.split(",")
    features = [{"key": k, "title": k, "purpose": "", "label_key": "firm.feature." + k, "env": "X", "enabled": True} for k in ("trains", "flow", "quota")]
    with sync_playwright() as pw:
        for farbe in schemes:
            for b in widths:
                eng_name = a.engine or ("webkit" if b <= 500 else "chromium")
                try:
                    br = getattr(pw, eng_name).launch()
                except Exception as e:  # noqa: BLE001 (browser missing on this machine)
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
                state = {"role": "admin", "calls": [], "doc_requests": 0}

                def route(r):
                    path = r.request.url.split(root)[-1].split("?")[0]
                    m = r.request.method
                    if path == "/api/me":
                        user = {"name": "demo", "role": state["role"], "emoji": "🙂"}
                        st, data = 200, {"logged_in": True, "user": user, "firm": {"on": True, "env": "AIWERKSTATT_FIRM", "features": features}}
                    elif path == "/api/firm/releases":
                        state["doc_requests"] += 1
                        st, data = 200, document()
                    elif path.startswith("/api/firm/trains/") and path.endswith("/confirm") and m == "POST":
                        state["calls"].append(path)
                        st, data = 200, {"token": "one-time", "expires_in": 120, "phrase": "shop@0123456789ab v3.1.0"}
                    elif path.startswith("/api/firm/trains/") and path.endswith("/approve") and m == "POST":
                        state["calls"].append((path, json.loads(r.request.post_data or "{}")))
                        st, data = 200, {"id": 9}
                    elif path.startswith("/api/firm/repos/") and path.endswith("/train") and m == "POST":
                        state["calls"].append(path)
                        st, data = 201, {"id": 10}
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
                    for bad in ("Failed to fetch", "HTTP ", "undefined", "NaN", "[object", '{"', "rel.", "firm.", "err.",
                                "awaiting_approval", "waiting_release", "version_set", "after_publish", "forge_error"):
                        if re.search(r"(?<![A-Za-z])" + re.escape(bad), txt):
                            problems.append("%s %d %s: raw text %r" % (name, b, farbe, bad))
                    if p.evaluate("document.documentElement.scrollWidth > document.documentElement.clientWidth"):
                        problems.append("%s %d %s: horizontal scroll" % (name, b, farbe))
                    for f in layout_check.measure(p, b, eng_name, farbe):
                        f["element"] = "%s: %s" % (name, f.get("element", ""))
                        findings.append(f)

                # 1. the list: five repos, stuck first, then running, then work, then quiet
                p.goto(root + "/#/releases")
                p.wait_for_selector("[data-repo]")
                order = p.evaluate("[...document.querySelectorAll('[data-repo]')].map(e => e.dataset.repo)")
                if order != ["shop", "app", "api", "work", "quiet"]:
                    problems.append("list %d %s: wrong order %r" % (b, farbe, order))
                if p.locator("[data-blocker]").count() != 2:
                    problems.append("list %d %s: the two stuck repos must say why" % (b, farbe))
                ys = p.evaluate("[...document.querySelectorAll('[data-repo=app] .flowdot')].map(e => Math.round(e.getBoundingClientRect().top))")
                if len(ys) != 7 or len(set(ys)) != 1:
                    problems.append("list %d %s: the seven stations are not in one row %r" % (b, farbe, ys))
                rows = {}
                for top, bottom in p.evaluate("[...document.querySelectorAll('[data-repo]')].map(e => { const r = e.getBoundingClientRect(); return [Math.round(r.top + scrollY), Math.round(r.bottom + scrollY)] })"):
                    rows.setdefault(top, set()).add(bottom)
                if any(max(v) - min(v) > 1 for v in rows.values()):
                    problems.append("list %d %s: cards of one row end on different lines %r" % (b, farbe, rows))
                if b <= 500:
                    small = p.evaluate("[...document.querySelectorAll('.relcard .btn, .relcard summary')].filter(e => e.getBoundingClientRect().height < 43.5).length")
                    if small:
                        problems.append("list %d %s: %d tap targets under 44 px" % (b, farbe, small))
                shot("01-list")

                # 2. open the red gate's step log and the unreleased entries
                for d in p.locator("[data-repo=app] details").all():
                    d.evaluate("e => e.open = true")
                shot("02-details")

                # 3. approval: off until the words are typed exactly, then confirm + approve with the token
                p.locator("[data-repo=shop] [data-act=approve]").click()
                p.wait_for_selector("[data-act=approve-panel]")
                go = p.locator("[data-act=approve-panel] button.primary")
                if go.is_enabled():
                    problems.append("approve %d %s: the button is on before the words are typed" % (b, farbe))
                p.fill("[data-act=approve-panel] input", "shop@0123456789ab v3.1.0")
                shot("03-approve")
                go.click()
                p.wait_for_timeout(500)
                if state["calls"] != ["/api/firm/trains/9/confirm", ("/api/firm/trains/9/approve", {"confirm": "one-time"})]:
                    problems.append("approve %d %s: wrong requests %r" % (b, farbe, state["calls"]))
                state["calls"].clear()

                # 4. start a train on the repo without one
                p.locator("[data-repo=work] [data-act=start]").click()
                p.wait_for_timeout(400)
                if state["calls"] != ["/api/firm/repos/work/train"]:
                    problems.append("start %d %s: wrong requests %r" % (b, farbe, state["calls"]))

                # 5. German
                p.evaluate("localStorage.setItem('aiw_lang','de')")
                p.reload()
                p.wait_for_selector("[data-repo]")
                if "Veröffentlichungen" not in p.inner_text("body"):
                    problems.append("list %d %s: German text missing" % (b, farbe))
                shot("04-list-de")
                p.evaluate("localStorage.setItem('aiw_lang','en')")

                # 6. a member has no access and the page does not even ask for the document
                state["role"], state["doc_requests"] = "member", 0
                p.goto(root + "/#/gallery")
                p.reload()
                p.goto(root + "/#/releases")
                p.reload()
                p.wait_for_selector("[data-view=releases]", timeout=60000)
                p.wait_for_timeout(300)
                if p.locator("[data-repo]").count() or state["doc_requests"]:
                    problems.append("member %d %s: sees repos or asked for the document" % (b, farbe))
                shot("05-member")
                cx.close()
                br.close()
    srv.shutdown()
    data = layout_check.report(findings, [], widths, ["light" if s == "hell" else "dark" for s in schemes],
                               sorted(browsers), "releases view (fixture)")
    layout_check.write(data, a.out)
    print(data["line"])
    print("PROBLEMS:", problems or "none")
    return 1 if problems or data["open"] else 0


if __name__ == "__main__":
    sys.exit(main())
