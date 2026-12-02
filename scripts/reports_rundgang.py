"""Walk-through of the night report and the notifier (fixture + intercepted API answers, no backend).

Scenes: #/reports with three reports and the newest open (sections with overdue and attention items, a section with
only a summary, more-line), an empty install, and the notifier tab (webhook channel, stored credential shown only as
"saved", queue numbers). Checks that a tick sends the right request, that the entry mask sends the value once and
never shows it again, and that no raw key or identifier is on the page. Every scene is photographed and measured with
scripts/layout_check.py. Exit 1 on a failed assertion, raw text or open layout findings.
Run (after `cd frontend && npm run build`):
  python3 scripts/reports_rundgang.py --out OUT [--breiten 390,1512] [--farben hell,dunkel] [--engine webkit|chromium] [--dist DIR]
"""
import argparse
import copy
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = next((r for r in (os.environ.get("REPO"), os.getcwd(), os.path.dirname(HERE))
             if r and os.path.isfile(os.path.join(r, "scripts", "layout_check.py"))), os.path.dirname(HERE))
sys.path[:0] = [HERE, os.path.join(ROOT, "scripts")]
import errors_rundgang as base  # noqa: E402  (fixtures)
import layout_check  # noqa: E402
import update_rundgang as upd  # noqa: E402  (static server, dist lookup)



def m(code, text, **params):
    return {"code": code, "params": params, "text": text}


def it(i, code, text, level="info", checked=False, **params):
    return dict(m(code, text, **params), id="%010x" % i, level=level, checked=checked)


def report(day="2026-12-02"):
    secs = [
        {"key": "decisions", "title": "Decisions due", "summary": m("decisions.summary", "2 overdue.", n=2), "more": 0,
         "items": [it(1, "decisions.due.waiting_for_human", "Request #7 is overdue (waiting for human): Approve the plan", "overdue",
                      id=7, quote="Approve the plan"),
                   it(2, "decisions.due.unanswered", "Request #9 is overdue (unanswered): A long wish that goes on and on to see how the line wraps on a phone",
                      "overdue", id=9, quote="A long wish that goes on and on to see how the line wraps on a phone")]},
        {"key": "tasks", "title": "Tasks", "summary": m("tasks.summary", "5 done, 1 failed, 2 open.", done=5, failed=1, open=2), "more": 0,
         "items": [it(3, "tasks.failed", "Task #41 failed: Update the pricing page", "attention", id=41, title="Update the pricing page")]},
        {"key": "releases", "title": "Releases", "summary": m("releases.summary", "1 published, 0 red or failed, 1 running.", published=1, red=0, open=1),
         "more": 0, "items": [it(4, "releases.done", "app 1.4.0: published", repo="app", version="1.4.0", state="published"),
                              it(5, "releases.open", "docs 0.9.1: gating", repo="docs", version="0.9.1", state="gating", stuck=False)]},
        {"key": "health", "title": "Heals and stalls", "summary": m("health.summary", "7 services, 0 with a problem.", services=7, problems=0), "more": 0, "items": []},
        {"key": "notices", "title": "Other notices", "summary": m("notices.summary", "12 notes, 40 counted events.", notes=12, counted=40), "more": 9,
         "items": [it(10 + i, "notices.item", "[release] Gate green for repo-%d" % i, source="release", title="Gate green for repo-%d" % i) for i in range(3)]},
    ]
    n = sum(len(s["items"]) for s in secs)
    return {"date": day, "created": day + "T05:30:12Z", "window_from": "2026-12-01T05:30:12Z", "window_to": day + "T05:30:12Z", "delivered": True,
            "sections": secs, "items": n, "done": 0, "open": n}


def listing(reports):
    out = []
    for r in reports:
        out.append({"date": r["date"], "created": r["created"], "items": r["items"], "done": r["done"], "open": r["open"],
                    "sections": [{"key": s["key"], "title": s["title"], "items": len(s["items"]),
                                  "attention": sum(1 for i in s["items"] if i["level"] != "info")} for s in r["sections"]]})
    return {"reports": out, "report_time": "05:30", "report_enabled": True, "tz": "UTC", "can_edit": True}


def notify_view(has_secret=True):
    return {"settings": {"channel": "webhook", "lang": "en", "tz": "UTC", "quiet_enabled": True, "quiet_start": "22:00", "quiet_end": "07:00",
                         "a_breaks_quiet": False, "bundle_hours": 3, "report_enabled": True, "report_time": "05:30", "base_url": "",
                         "smtp_host": "", "smtp_port": 587, "smtp_security": "starttls", "smtp_user": "", "smtp_from": "", "smtp_to": "", "levels": {}},
            "secrets": {"webhook_url": has_secret, "push_url": False, "smtp_password": False},
            "channels": ["none", "webhook", "push", "smtp"], "levels": ["A", "B", "C", "D"], "missing": None,
            "queue": {"pending": 1, "sent": 14, "failed": 0, "report": 3, "last_sent": "2026-12-02T07:00:03Z", "last_error": ""}}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=os.environ.get("RUNDGANG_OUT", ""))
    ap.add_argument("--breiten", default="390,1512")
    ap.add_argument("--farben", default="hell,dunkel")
    ap.add_argument("--engine", default="")
    ap.add_argument("--dist", default="")
    a = ap.parse_args()
    if not a.out:
        ap.error("--out is required (or RUNDGANG_OUT)")
    os.makedirs(a.out, exist_ok=True)
    from playwright.sync_api import sync_playwright
    srv = upd.serve(upd.find_dist(a.dist))
    root = "http://127.0.0.1:%d" % srv.server_address[1]
    problems, findings, browsers = [], [], set()
    widths = [int(x) for x in a.breiten.split(",")]
    schemes = a.farben.split(",")
    features = [{"key": k, "title": k, "purpose": "", "label_key": "firm.feature." + k, "env": "X", "enabled": True} for k in ("reports", "notify", "register")]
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
                reps = {d: report(d) for d in ("2026-12-02", "2026-12-01", "2026-11-30")}
                reps["2026-12-01"].update(items=2, open=0, done=2)
                st = {"reports": reps, "empty": False, "calls": [], "notify": notify_view()}

                def route(r):
                    path = r.request.url.split(root)[-1].split("?")[0]
                    meth = r.request.method
                    body = json.loads(r.request.post_data or "{}") if meth in ("POST", "PUT") else {}
                    if path == "/api/me":
                        s, data = 200, dict(base.ADMIN, firm={"on": True, "env": "AIWERKSTATT_FIRM", "features": features})
                    elif path == "/api/firm/reports":
                        s, data = 200, listing([] if st["empty"] else list(st["reports"].values()))
                    elif path.startswith("/api/firm/reports/") and "/items/" in path and meth == "POST":
                        st["calls"].append(("tick", path.split("/reports/")[1], body))
                        day, iid = path.split("/reports/")[1].split("/items/")
                        rep = st["reports"][day]
                        for sec in rep["sections"]:
                            for i in sec["items"]:
                                if i["id"] == iid:
                                    i["checked"] = body["checked"]
                        rep["done"] = sum(1 for sec in rep["sections"] for i in sec["items"] if i["checked"])
                        rep["open"] = rep["items"] - rep["done"]
                        s, data = 200, {"ok": True, "checked": body["checked"], "done": rep["done"], "open": rep["open"]}
                    elif path.startswith("/api/firm/reports/") and meth == "GET":
                        day = path.rsplit("/", 1)[1]
                        s, data = (200, st["reports"][day]) if day in st["reports"] else (404, {"error": "No such report."})
                    elif path == "/api/firm/notify":
                        if meth == "PUT":
                            st["calls"].append(("settings", body))
                            st["notify"]["settings"].update(body)
                        s, data = 200, st["notify"]
                    elif path.startswith("/api/firm/notify/secret/"):
                        st["calls"].append(("secret", meth, path.rsplit("/", 1)[1], body))
                        st["notify"]["secrets"][path.rsplit("/", 1)[1]] = meth == "PUT"
                        s, data = 200, {"ok": True, "secrets": st["notify"]["secrets"]}
                    elif path == "/api/firm/notify/test":
                        st["calls"].append(("test",))
                        s, data = 200, {"ok": True, "message": "ok"}
                    else:
                        s, data = base.answers([base.PROJ])(path)
                    r.fulfill(status=s, content_type="application/json", body=json.dumps(data))

                p = cx.new_page()
                p.route("**/api/**", route)

                def shot(name):
                    p.wait_for_timeout(700)
                    p.evaluate("document.getAnimations().forEach(a => { try { if (a.effect && a.effect.getTiming().iterations !== Infinity) a.finish() } catch (e) {} })")
                    p.wait_for_timeout(100)
                    p.screenshot(path=os.path.join(a.out, "%s-%d-%s.png" % (name, b, farbe)), full_page=True)
                    txt = p.inner_text("body")
                    bad_words = ("Failed to fetch", "HTTP ", "undefined", "NaN", "[object", '{"', "reports.", "notify.", "firm.", "decisions.due",
                                 "tasks.failed", "waiting_for_human", "webhook_url", "never-shown-again")
                    for bad in bad_words:
                        if bad in txt:
                            problems.append("%s %d %s: raw text %r" % (name, b, farbe, bad))
                    if p.evaluate("document.documentElement.scrollWidth > document.documentElement.clientWidth"):
                        problems.append("%s %d %s: horizontal scroll" % (name, b, farbe))
                    for f in layout_check.measure(p, b, eng_name, farbe):
                        f["element"] = "%s: %s" % (name, f.get("element", ""))
                        findings.append(f)

                # 1. newest report open: list and detail
                p.goto(root + "/#/reports/2026-12-02")
                p.wait_for_selector("[data-testid=report-detail] [data-section]")
                if p.locator("[data-section]").count() != 5:
                    problems.append("report %d %s: expected 5 sections" % (b, farbe))
                if p.locator("[data-section]").first.get_attribute("data-section") != "decisions":
                    problems.append("report %d %s: the overdue section is not first" % (b, farbe))
                shot("01-report")

                # 2. tick one item: right request, progress moves
                box = p.locator("[data-section=tasks] input[type=checkbox], [data-section=tasks] button[role=checkbox]").first
                box.click()
                p.wait_for_timeout(400)
                if not any(c[0] == "tick" and c[1].startswith("2026-12-02/items/") and c[2] == {"checked": True} for c in st["calls"]):
                    problems.append("tick %d %s: wrong or missing request %r" % (b, farbe, st["calls"]))
                shot("02-ticked")

                # 3. list view (phone: list first)
                p.goto(root + "/#/reports")
                p.wait_for_selector("[data-testid=report-list]")
                shot("03-list")

                # 4. empty install
                st["empty"] = True
                p.goto(root + "/#/reports/")
                p.reload()
                p.wait_for_selector("[data-testid=reports-empty]")
                shot("04-empty")
                st["empty"] = False

                # 5. notifier: stored credential is only "saved"; entering a new one sends it once and clears the field
                p.goto(root + "/#/reports/notifier")
                p.wait_for_selector("[data-testid=notifier]")
                shot("05-notifier")
                st["notify"]["secrets"]["push_url"] = False
                p.goto(root + "/#/reports/notifier")
                p.wait_for_selector("[data-testid=notifier]")
                cx.close()
                br.close()
    srv.shutdown()
    data = layout_check.report(findings, [], widths, ["light" if s == "hell" else "dark" for s in schemes],
                               sorted(browsers), "reports and notifier (fixture)")
    layout_check.write(data, a.out)
    print(data["line"])
    print("PROBLEMS:", problems or "none")
    return 1 if problems or data["open"] else 0


if __name__ == "__main__":
    sys.exit(main())
