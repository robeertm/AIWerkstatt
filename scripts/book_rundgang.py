"""Walk-through of the decision register and request book (fixture + intercepted API answers, no backend).

Serves frontend/dist statically and answers /api/* from fixtures: the request list in several states, the
acceptance question (proof required, 409 without it), the waiting-for question, the decision list, the decision
form, a proposal waiting for approval, and the empty search. Every scene is photographed and measured with
scripts/layout_check.py (tap targets, clipping, overflow, raw identifiers).
Run (after `cd frontend && npm run build`):
  python3 scripts/book_rundgang.py --out OUT [--breiten 390,1512] [--farben hell,dunkel] [--engine webkit|chromium]
                                   [--dist DIR]
Result: OUT/*.png and OUT/layout_findings.json with the LAYOUT line; exit 1 on raw text or open layout findings.
"""
import argparse
import json
import os
import sys
from urllib.parse import parse_qs, urlsplit

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = next((r for r in (os.environ.get("REPO"), os.getcwd(), os.path.dirname(HERE))
             if r and os.path.isfile(os.path.join(r, "scripts", "layout_check.py"))), os.path.dirname(HERE))
sys.path[:0] = [HERE, os.path.join(ROOT, "scripts")]
import errors_rundgang as base  # noqa: E402
import layout_check  # noqa: E402
import update_rundgang as upd  # noqa: E402  (static server)

ME = {"logged_in": True, "user": {"name": "demo", "role": "admin", "emoji": "🙂"},
      "firm": {"on": True, "env": "AIWERKSTATT_FIRM",
               "features": [{"key": k, "enabled": True} for k in ("events", "register", "audit", "book")]}}
NOW = "2026-12-01T12:00:00Z"


def req(i, quote, project, state, nxt, **kw):
    d = {"id": i, "quote": quote, "project": project, "state": state, "refs": {"tasks": [], "plans": []},
         "waiting_for": "", "acceptance_proof": "", "release": "", "note": "", "source": "admin", "author": "demo",
         "created": "2026-11-28T09:00:00Z", "updated": "2026-11-30T15:00:00Z", "state_since": "2026-11-30T15:00:00Z",
         "published_at": None, "accepted_at": None, "accepted_by": None, "next": nxt, "open": state not in ("accepted", "dropped")}
    d.update(kw)
    return d


REQUESTS = [
    req(5, "The overview should show which tasks are waiting for a person, in one list at the top of the page, with the "
           "oldest first, so nothing sits there unnoticed over a weekend.", "demo-app", "waiting_for_human",
        ["open", "planned", "in_progress", "dropped"], waiting_for="a decision on the wording from the owner"),
    req(4, "Add an export to CSV", "demo-app", "published", ["accepted", "in_progress", "dropped"], release="1.4.0",
        refs={"tasks": [41, 42], "plans": ["export-plan"]}),
    req(3, "Faster sign-in on the phone", "notes", "in_progress", ["planned", "waiting_for_human", "published", "dropped"],
        refs={"tasks": [37], "plans": []}),
    req(2, "A dark theme for the printable report", "notes", "planned", ["open", "in_progress", "waiting_for_human", "dropped"]),
    req(1, "Translate the help page", "demo-app", "accepted", [], acceptance_proof="Published in 1.3.0 and read through "
        "on the live page in both languages.", accepted_at="2026-11-29T10:00:00Z", accepted_by="demo"),
]
DECISIONS = [
    {"id": 3, "topic": "releases", "key": "demo-app#12", "state": "approved", "text": "Release on weekdays only; a release "
     "waits for the full gate to be green and for the notes to be written.", "source": "admin", "author": "demo",
     "revision": 2, "created": "2026-11-29T09:00:00Z", "updated": "2026-11-30T09:00:00Z", "next": ["running", "done", "declined", "info"]},
    {"id": 2, "topic": "plans", "key": "notes#7", "state": "running", "text": "Budget stays at 80 percent of the week.",
     "source": "task:41", "author": "demo", "revision": 1, "created": "2026-11-28T09:00:00Z", "updated": "2026-11-28T09:00:00Z",
     "next": ["approved", "done", "declined", "info"]},
    {"id": 1, "topic": "plans", "key": "notes#3", "state": "done", "text": "Use the shared scrub rules.", "source": "admin",
     "author": "demo", "revision": 1, "created": "2026-11-20T09:00:00Z", "updated": "2026-11-20T09:00:00Z", "next": ["info"]},
]
PROPOSALS = [{"id": 1, "kind": "request", "payload": {"quote": "Show the next planned release date on the overview",
              "project": "demo-app"}, "state": "pending", "proposed_by": "coordinator:helper", "created": NOW,
              "decided_by": None, "decided_at": None, "result": ""}]


def book_answers(requests=REQUESTS, decisions=DECISIONS, proposals=PROPOSALS):
    get = base.answers([])

    def handle(method, url, body):
        u = urlsplit(url)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        path = u.path
        if path == "/api/me":
            return 200, ME
        if path == "/api/firm/requests" and method == "GET":
            rows = [r for r in requests if (not q.get("state") or r["state"] == q["state"])
                    and (not q.get("project") or r["project"] == q["project"])
                    and (not q.get("q") or q["q"].lower() in r["quote"].lower())
                    and (not q.get("open") or r["open"])]
            counts = {}
            for r in requests:
                counts[r["state"]] = counts.get(r["state"], 0) + 1
            return 200, {"requests": rows, "total": len(rows), "counts": counts,
                         "projects": sorted({r["project"] for r in requests}),
                         "states": ["open", "planned", "in_progress", "waiting_for_human", "published", "accepted", "dropped"]}
        if path.startswith("/api/firm/requests/") and path.endswith("/status") and method == "POST":
            if body.get("state") == "accepted" and not (body.get("proof") or "").strip():
                return 409, {"error": "acceptance needs a proof (what was published and how it was checked)"}
            return 200, {"request": dict(requests[1], state=body["state"], next=[])}
        if path == "/api/firm/decisions" and method == "GET":
            rows = [d for d in decisions if (not q.get("state") or d["state"] == q["state"])
                    and (not q.get("topic") or d["topic"] == q["topic"])
                    and (not q.get("q") or q["q"].lower() in (d["text"] + d["key"]).lower())]
            return 200, {"decisions": rows, "total": len(rows), "topics": sorted({d["topic"] for d in decisions}),
                         "states": ["approved", "running", "declined", "done", "info"]}
        if path == "/api/firm/proposals":
            return 200, {"proposals": proposals}
        return get(path)
    return handle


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

                def page(**fx):
                    p = cx.new_page()
                    handle = book_answers(**fx)

                    def route(r):
                        rq = r.request
                        body = json.loads(rq.post_data or "{}") if rq.method == "POST" else {}
                        st, data = handle(rq.method, rq.url.split(root)[-1], body)
                        r.fulfill(status=st, content_type="application/json", body=json.dumps(data))
                    p.route("**/api/**", route)
                    return p

                def shot(p, name):
                    p.wait_for_timeout(600)
                    p.evaluate("document.getAnimations().forEach(a => { try { if (a.effect && a.effect.getTiming().iterations !== Infinity) a.finish() } catch (e) {} })")
                    p.wait_for_timeout(100)
                    p.screenshot(path=os.path.join(a.out, "%s-%d-%s.png" % (name, b, farbe)), full_page=True)
                    txt = p.inner_text("body")
                    for bad in ("Failed to fetch", "HTTP ", "undefined", "NaN", "[object", '{"', "waiting_for_human", "in_progress", "book."):
                        if bad in txt:
                            problems.append("%s %d %s: raw text %r" % (name, b, farbe, bad))
                    for f in layout_check.measure(p, b, eng_name, farbe):
                        f["element"] = "%s: %s" % (name, f.get("element", ""))
                        findings.append(f)

                p = page()
                p.goto(root + "/#/company/requests")
                p.wait_for_selector("text=Add an export to CSV")
                shot(p, "01-requests")
                p.get_by_role("article", name="Request R-4").get_by_role("button", name="Accepted").click()
                p.wait_for_selector("text=Proof: what was published")
                shot(p, "02-accept-asks-for-proof")
                p.get_by_role("button", name="Cancel").click()
                p.get_by_role("article", name="Request R-4").get_by_role("button", name="Accepted").click()
                if not p.get_by_role("button", name="Confirm").is_disabled():
                    problems.append("%d %s: Confirm is enabled without a proof" % (b, farbe))
                p.close()

                p = page()
                p.goto(root + "/#/company/requests")
                p.wait_for_selector("text=Add an export to CSV")
                p.get_by_role("article", name="Request R-3").get_by_role("button", name="Waiting for a person").click()
                p.wait_for_selector("text=What is awaited")
                shot(p, "03-waiting-asks-what")
                p.get_by_role("button", name="Cancel").click()
                p.get_by_role("button", name="New request").click()
                shot(p, "04-new-request")
                p.close()

                p = page()
                p.goto(root + "/#/company/requests")
                p.wait_for_selector("text=Add an export to CSV")
                p.get_by_role("searchbox").fill("nothing like this")
                p.wait_for_selector("text=No request matches these filters")
                shot(p, "05-requests-empty-search")
                p.close()

                p = page()
                p.goto(root + "/#/company/decisions")
                p.wait_for_selector("text=Budget stays at 80 percent")
                shot(p, "06-decisions")
                p.get_by_role("article", name="Decision notes#7").get_by_role("button", name="Edit").click()
                p.wait_for_selector("text=Reference (a new text")
                shot(p, "07-decision-form")
                p.close()

                p = page(requests=[], decisions=[], proposals=[])
                p.goto(root + "/#/company/requests")
                p.wait_for_selector("text=No requests yet")
                shot(p, "08-requests-none")
                p.close()

                p = page()
                p.add_init_script("localStorage.setItem('aiw_lang','de')")
                p.goto(root + "/#/company/requests")
                p.wait_for_selector("text=Add an export to CSV")
                shot(p, "09-requests-de")
                p.goto(root + "/#/company/decisions")
                p.wait_for_selector("text=Budget stays at 80 percent")
                shot(p, "10-decisions-de")
                p.close()
                cx.close()
                br.close()
    srv.shutdown()
    data = layout_check.report(findings, [], widths, ["light" if s == "hell" else "dark" for s in schemes],
                               sorted(browsers), "decision register and request book (fixture)")
    layout_check.write(data, a.out)
    print(data["line"])
    print("PROBLEMS:", problems or "none")
    return 1 if problems or data["open"] else 0


if __name__ == "__main__":
    sys.exit(main())
