"""Walk-through of the flow page #/company/flow and the capacity page #/company/capacity (fixture + intercepted API
answers, no backend).

Scenes: the company page with the two new links; the flow with six requests (stuck for a person, nobody picked it up, in
build, in review, published and waiting for the acceptance, accepted), the filter "Stuck", the German page; the capacity page
as an admin (two departments with remaining time, the queue with priority buttons, three provider accounts), the PIN dialog of
the department switch (sends the PIN and the right route), the same page as a member (no buttons, read-only queue) and with
all slots off. Every scene is photographed and measured with scripts/layout_check.py. Extra assertions: the seven stations of
a card are in one row, cards of one row end on the same line, no raw text, tap targets of at least 44 px on the phone, no
sideways scroll. Exit 1 on a failed assertion, raw text or open layout findings.
Run (after `cd frontend && npm run build`):
  python3 scripts/flow_rundgang.py --out OUT [--breiten 390,1512] [--farben hell,dunkel] [--engine webkit|chromium] [--dist DIR]
"""
import argparse
import copy
import datetime
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = next((r for r in (os.environ.get("REPO"), os.getcwd(), os.path.dirname(HERE))
             if r and os.path.isfile(os.path.join(r, "scripts", "layout_check.py"))), os.path.dirname(HERE))
sys.path[:0] = [HERE, os.path.join(ROOT, "scripts")]
import company_rundgang as co  # noqa: E402  (company fixture)
import errors_rundgang as base  # noqa: E402  (fixtures)
import layout_check  # noqa: E402
import update_rundgang as upd  # noqa: E402  (static server, dist lookup)

ST = ["request", "plan", "build", "review", "release", "live", "accepted"]


def iso(hours):
    return (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")


def item(rid, quote, idx, state="in_progress", who="slot", blocked=None, waiting=None, project="Demo shop", since=2, wf="", tasks=(), plans=(), rel=False):
    sts = []
    for i, s in enumerate(ST):
        if state == "accepted" or i < idx:
            v = "done"
        elif i == idx:
            v = "blocked" if blocked else "current"
        else:
            v = "todo"
        sts.append({"id": s, "state": v})
    return {"id": rid, "ref": "R-%d" % rid, "quote": quote, "project": project, "state": state, "since": iso(since), "waiting_for": wf,
            "current": ST[idx], "stations": sts, "who": who, "blocked": blocked, "waiting": waiting,
            "links": {"tasks": [{"id": t, "title": n} for t, n in tasks], "tasks_more": 0, "plans": list(plans), "releases": rel}}


ITEMS = [
    item(14, "Let customers log in with a one-time code instead of a password, and keep the old way working for a month", 1,
         state="waiting_for_human", who="human", since=30, wf="Which mail provider should send the codes?",
         blocked={"reason": "waiting_for_human", "since": iso(30), "hours": 30}),
    item(15, "Show the delivery time on the product page", 1, state="open", who="chief", since=27,
         blocked={"reason": "nobody_picked_up", "since": iso(27), "hours": 27}),
    item(16, "Add a shopping cart", 2, tasks=[(11, "Add a shopping cart")], since=3),
    item(17, "Translate the checkout into German", 2, tasks=[(12, "Translate the checkout")], waiting="queue", since=1),
    item(18, "Check the cart", 3, tasks=[(13, "Check the cart")], since=1, plans=["shop-q4"]),
    item(19, "Fix the price rounding", 6, state="published", who="human", since=5, rel=True, tasks=[(9, "Fix the price rounding")]),
    item(20, "Dark mode for the shop", 6, state="accepted", who=None, since=40, rel=True, tasks=[(8, "Dark mode")]),
]


def flow(content=True, items=ITEMS):
    c = {"total": len(items), "blocked": sum(1 for i in items if i["blocked"]), "human": 0, "chief": 0, "slot": 0, "watch": 0}
    for i in items:
        if i["who"] and i["state"] != "accepted":
            c[i["who"]] += 1
    return {"format": "firm-flow/1", "content": content, "book": True, "stations": ST, "items": items if content else [], "counts": c}


def qrow(tid, pos, title, urgent=False):
    return {"thread_id": tid, "task_ids": [tid], "slug": "demo-shop", "title": title, "urgent": urgent, "position": pos, "followups": 0,
            "can_up": pos > 1, "can_down": pos < 3, "class_position": pos, "class_size": 3, "role": "build", "project_name": "Demo shop"}


def acct(aid, name, label, kind, state, mode, a, t, g, cap, mx, busy):
    return {"id": aid, "name": name, "provider_label": label, "kind": kind, "mode": mode, "state": state, "stale": False,
            "actual_pct": a, "target_pct": t, "gap_pct": g,
            "slots": {"cap": cap, "target": cap, "max": mx, "busy": busy, "waiting": 1, "reserve": 0, "hand_cap": None,
                      "max_concurrent": 2 if kind == "local" else None, "enforced": True}}


def capacity(control=True, off=False, accounts=True):
    build = {"id": "build", "total": 4, "busy": 2, "idle": 2, "on": not off, "switchable": True, "reason": None, "more": 0,
             "runs": [{"thread_id": 11, "title": "Add a shopping cart", "project": "Demo shop", "model": "claude-sonnet-5-5",
                       "started_at": "2026-12-02 10:00:00", "eta_text": "about 25 minutes left"},
                      {"thread_id": 12, "title": "Translate the checkout into German", "project": "Demo shop", "model": "claude-haiku-5-5",
                       "started_at": "2026-12-02 10:20:00", "eta_text": "about 1 hour left"}]}
    review = {"id": "review", "total": 1, "busy": 1, "idle": 0, "on": True, "switchable": True, "reason": None, "more": 0,
              "runs": [{"thread_id": 13, "title": "Check the cart", "project": "Demo shop", "model": "claude-opus-5-5",
                        "started_at": "2026-12-02 10:30:00", "eta_text": None}]}
    return {"format": "firm-capacity/1", "content": True, "can_control": control, "quota_on": accounts and control,
            "departments": [build, review],
            "pool": {"max": 5, "active": 0 if off else 5, "waiting": 3, "waiting_reason": None, "review_slots": 1,
                     "queue": [qrow(21, 1, "Rename the settings page", True), qrow(22, 2, "Add an order history"), qrow(23, 3, "Speed up the search")],
                     "waiting_list": [{"project": "demo-shop", "thread_id": 21, "start_in_s": 600, "start_text": "starts in about 10 minutes"}]},
            "accounts": [acct("a1", "Main plan", "Claude", "subscription", "on_plan", "on", 40, 41.2, -1.2, 3, 5, 2),
                         acct("a2", "Team API key", "OpenAI", "api_key", "ahead_of_plan", "observe", 68, 55, 13, 1, 4, 1),
                         acct("a3", "Workstation model", "Local models", "local", "local", "off", None, None, None, None, None, 1)] if accounts and control else None}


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
    names = ("flow", "capacity", "book", "quota", "register", "audit", "events", "accounts", "update_watch", "trains", "tiers", "plans")
    features = [{"key": k, "title": k, "purpose": "", "label_key": "firm.feature." + k, "env": "X", "enabled": True} for k in names]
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
                state = {"role": "admin", "cap": capacity(), "calls": []}

                def route(r):
                    path = r.request.url.split(root)[-1].split("?")[0]
                    m = r.request.method
                    if path == "/api/me":
                        user = {"name": "demo", "role": state["role"], "emoji": "🙂"}
                        st, data = 200, {"logged_in": True, "user": user, "firm": {"on": True, "env": "AIWERKSTATT_FIRM", "features": features}}
                    elif path == "/api/firm":
                        st, data = 200, co.firm(control=state["role"] == "admin")
                    elif path == "/api/firm/flow":
                        st, data = 200, state.get("flow") or flow()
                    elif path == "/api/firm/capacity":
                        st, data = 200, state["cap"]
                    elif path.startswith("/api/firm/capacity/departments/") and m == "POST":
                        body = json.loads(r.request.post_data or "{}")
                        state["calls"].append((path, body))
                        dept = path.split("/")[-2]
                        on = path.endswith("/on")
                        for d in state["cap"]["departments"]:
                            if d["id"] == dept:
                                d["on"] = on
                        st, data = 200, {"ok": True, "department": next(d for d in state["cap"]["departments"] if d["id"] == dept)}
                    elif path.startswith("/api/queue/") and m == "POST":
                        st, data = 200, {"ok": True, "unchanged": False}
                    elif path == "/api/firm/related":
                        st, data = 200, {"items": [], "apps": [], "can_edit": False}
                    elif path in ("/api/firm/register", "/api/firm/quota"):
                        st, data = 404, {"error": "nope"}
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
                    for bad in ("Failed to fetch", "HTTP ", "undefined", "NaN", "[object", '{"', "reqflow.", "capacity.", "firm.", "err.",
                                "nobody_picked_up", "waiting_for_human", "in_progress", "ahead_of_plan", "api_key", "demo-shop"):
                        if re.search(r"(?<![A-Za-z])" + re.escape(bad), txt):
                            problems.append("%s %d %s: raw text %r" % (name, b, farbe, bad))
                    if p.evaluate("document.documentElement.scrollWidth > document.documentElement.clientWidth"):
                        problems.append("%s %d %s: horizontal scroll" % (name, b, farbe))
                    for f in layout_check.measure(p, b, eng_name, farbe):
                        f["element"] = "%s: %s" % (name, f.get("element", ""))
                        findings.append(f)

                def rows_flush(sel, label):
                    tops = p.evaluate("(s) => [...document.querySelectorAll(s)].map(e => { const r = e.getBoundingClientRect(); return [Math.round(r.top + scrollY), Math.round(r.bottom + scrollY)] })", sel)
                    rows = {}
                    for top, bottom in tops:
                        rows.setdefault(top, set()).add(bottom)
                    if any(max(v) - min(v) > 1 for v in rows.values()):
                        problems.append("%s %d %s: cards of one row end on different lines %r" % (label, b, farbe, tops))

                # 1. the company page links to both pages
                p.goto(root + "/#/company")
                p.wait_for_selector("[data-view=company]")
                p.wait_for_selector("a[data-link=flow]")
                if not p.locator("a[data-link=capacity]").count():
                    problems.append("company %d %s: no link to the capacity page" % (b, farbe))
                shot("01-company")

                # 2. flow: six requests, stations in one row, red ones say why
                p.goto(root + "/#/company/flow")
                p.wait_for_selector("[data-request]")
                if p.locator("[data-request]").count() != len(ITEMS):
                    problems.append("flow %d %s: expected %d cards" % (b, farbe, len(ITEMS)))
                if p.locator("[data-blocked='1'] .flowreason").count() != 2:
                    problems.append("flow %d %s: the two stuck requests must show a reason" % (b, farbe))
                ys = p.evaluate("[...document.querySelectorAll('[data-request]:first-child .flowdot')].map(e => Math.round(e.getBoundingClientRect().top))")
                if len(set(ys)) != 1 or len(ys) != 7:
                    problems.append("flow %d %s: the seven stations are not in one row %r" % (b, farbe, ys))
                rows_flush("[data-request]", "flow")
                shot("02-flow")

                # 3. filter: only what is stuck
                p.locator("[data-filter=blocked]").click()
                p.wait_for_timeout(200)
                if p.locator("[data-request]").count() != 2:
                    problems.append("flow %d %s: filter 'stuck' must leave 2 cards" % (b, farbe))
                shot("03-flow-stuck")
                p.locator("[data-filter=all]").click()

                # 4. German
                p.evaluate("localStorage.setItem('aiw_lang','de')")
                p.reload()
                p.wait_for_selector("[data-request]")
                if "Hängt" not in p.inner_text("body"):
                    problems.append("flow %d %s: German text missing" % (b, farbe))
                shot("04-flow-de")
                p.evaluate("localStorage.setItem('aiw_lang','en')")

                # 5. capacity as admin
                p.goto(root + "/#/company/capacity")
                p.reload()
                p.wait_for_selector("[data-dept]")
                if p.locator("[data-testid=queue-row]").count() != 3:
                    problems.append("capacity %d %s: expected 3 queue rows" % (b, farbe))
                if p.locator("[data-account]").count() != 3:
                    problems.append("capacity %d %s: expected 3 accounts" % (b, farbe))
                if not p.locator("[data-testid=run-eta]").count():
                    problems.append("capacity %d %s: no remaining time on a running task" % (b, farbe))
                rows_flush("[data-dept]", "capacity departments")
                shot("05-capacity")

                # 6. the switch asks for the PIN and sends it
                p.locator("[data-dept=build] [data-action=off]").click()
                p.wait_for_selector("[role=dialog] input[type=password]")
                shot("06-switch-dialog")
                p.fill("[role=dialog] input[type=password]", "123456")
                p.locator("[role=dialog] button[type=submit]").click()
                p.wait_for_selector("[data-dept=build][data-on='0']")
                if state["calls"] != [("/api/firm/capacity/departments/build/off", {"pin": "123456"})]:
                    problems.append("switch %d %s: wrong request %r" % (b, farbe, state["calls"]))
                state["cap"]["pool"]["active"] = 0
                p.wait_for_selector(".caphold", timeout=8000)
                shot("07-capacity-off")

                # 7. a member sees the same page without any control
                state["role"], state["cap"] = "member", capacity(control=False)
                p.goto(root + "/#/gallery")
                p.reload()
                p.goto(root + "/#/company/capacity")
                p.wait_for_selector("[data-dept]")
                if p.locator("[data-action]").count() or p.locator(".qbtn").count() or p.locator("[data-account]").count():
                    problems.append("capacity %d %s: a member sees controls or accounts" % (b, farbe))
                shot("08-capacity-member")
                cx.close()
                br.close()
    srv.shutdown()
    data = layout_check.report(findings, [], widths, ["light" if s == "hell" else "dark" for s in schemes],
                               sorted(browsers), "flow and capacity (fixture)")
    layout_check.write(data, a.out)
    print(data["line"])
    print("PROBLEMS:", problems or "none")
    return 1 if problems or data["open"] else 0


if __name__ == "__main__":
    sys.exit(main())
