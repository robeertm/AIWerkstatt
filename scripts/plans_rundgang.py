"""Walk-through of the plans view #/plans and #/plans/<name> (fixture + intercepted API answers, no backend).

Scenes: the list with four plans (active with progress, paused, draft written by the Chief, withdrawn) and the reserve line, the
filter "Drafts", the detail of the running plan (facts, entry table with dependencies and an option, time line from the simulation,
diff "same as approved"), the "what if" slot choice (asks the schedule route with the chosen number), the detail of the draft
(diff with added/removed/changed entries), the approval dialog (sends hash and PIN to the right route), the withdraw dialog, a
pause click, the German list, an empty list, and the page as a member (no data, no controls). Every scene is photographed and
measured with scripts/layout_check.py. Extra assertions: cards of one row end on the same line, the entry table is one card per
entry on the phone, tap targets of at least 44 px on the phone, no raw text, no sideways scroll. Exit 1 on a failed assertion, raw
text or open layout findings.
Run (after `cd frontend && npm run build`):
  python3 scripts/plans_rundgang.py --out OUT [--breiten 390,1512] [--farben hell,dunkel] [--engine webkit|chromium] [--dist DIR]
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
import company_rundgang as co  # noqa: E402  (company fixture)
import errors_rundgang as base  # noqa: E402  (fixtures)
import layout_check  # noqa: E402
import update_rundgang as upd  # noqa: E402  (static server, dist lookup)

SHA_A, SHA_B, SHA_C, SHA_D = ("a1b2c3d4e5" * 6 + "abcd", "b2c3d4e5f6" * 6 + "abcd", "c3d4e5f6a7" * 6 + "abcd", "d4e5f6a7b8" * 6 + "abcd")


def iso(hours):
    return (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")


def row(pid, i, title, hours, state, deps=(), optional=False, track="x"):
    return {"key": "%s/%s" % (pid, i), "project": pid, "id": i, "track": track, "title": title, "hours": hours, "priority": None,
            "depends_on": ["%s/%s" % (pid, d) for d in deps], "optional": optional, "state": state, "halt": None, "waiting_on": []}


def plan(name, title, state, rows, prio=5, paused=False, kind="human", sha=SHA_A, waves=(), approved_by=None):
    appr = state == "approved"
    return {"name": name, "title": title, "date": "2026-12-02", "plan_priority": prio, "sum_h": sum(r["hours"] for r in rows if not r["optional"]),
            "dry_run_end_h": 6.5, "state": state, "approved": appr, "paused": paused, "sha256": sha, "drafted_by": "x", "drafted_kind": kind,
            "drafted_at": iso(5), "approved_by": approved_by if appr else None, "approved_at": iso(3) if appr else None,
            "projects": [{"id": "shop", "name": "Demo shop"}], "tasks": rows, "waves": list(waves), "counts": {}}


SHOP = [row("shop", "A1", "Add a shopping cart", 2, "done"), row("shop", "A2", "Translate the checkout into German", 1.5, "running", ["A1"], track="y"),
        row("shop", "A3", "Check the cart end to end", 2, "waiting", ["A2"]), row("shop", "A4", "Speed up the product search", 1, "ready", track="z"),
        row("shop", "A5", "Add an order history page", 1.5, "held", optional=True, track="z")]
NIGHT = [row("shop", "N1", "Back up the order data every night", 1, "ready"), row("shop", "N2", "Show the backup state in the company view", 1.5, "waiting", ["N1"])]
DRAFT = [row("shop", "D1", "Rewrite the settings page", 2, "draft"), row("shop", "D2", "Add a dark mode switch", 1, "draft", ["D1"]),
         row("shop", "D3", "Retire the old export", 0.5, "draft", track="y")]
OLD = [row("shop", "W1", "Try the new payment form", 3, "draft"), row("shop", "W2", "Roll the payment form out", 1, "draft", ["W1"])]


def view(plans=None, low=False):
    plans = [
        plan("shop-q4", "Shop work for the fourth quarter", "approved", SHOP, prio=2, approved_by="demo"),
        plan("night-jobs", "Night jobs", "approved", NIGHT, prio=4, paused=True, approved_by="demo",
             waves=[{"plan": "shop-q4", "known": True, "state": "approved"}, {"plan": "next-year", "known": False, "state": None}]),
        plan("settings-rework", "Settings rework", "draft", DRAFT, kind="chief", sha=SHA_C),
        plan("payment-form", "Payment form", "withdrawn", OLD, sha=SHA_D),
    ] if plans is None else plans
    return {"format": "projectplan-status/1", "killed": None, "halt": None, "plans": plans,
            "runway": {"rest_h": 8.5, "slots": 2, "runway_h": 4.3 if low else 31.0, "tasks": 6, "pace_factor": 1.0, "warn_h": 24.0},
            "settings": {"horizon_h": 24.0}}


def entries(rows, slots, model=("claude-sonnet-5-5", "high")):
    out, t, lane = [], 0.0, [0.0] * max(1, slots)
    for r in rows:
        if r["optional"]:
            s = e = None
        else:
            i = lane.index(min(lane))
            s = round(max(lane[i], 0.0), 2)
            e = round(s + r["hours"], 2)
            lane[i] = e
        out.append({"key": r["key"], "project": r["project"], "id": r["id"], "track": r["track"], "title": r["title"], "hours": r["hours"],
                    "optional": r["optional"], "model": model[0], "effort": model[1], "priority": None, "depends_on": r["depends_on"],
                    "start_h": s, "end_h": e})
    return out


def schedule(p, slots):
    es = entries(p["tasks"], slots)
    end = max([x["end_h"] for x in es if x["end_h"] is not None] or [0])
    return {"name": p["name"], "state": p["state"], "sha256": p["sha256"], "slots": slots, "slots_on": 2, "end_h": end,
            "sum_h": p["sum_h"], "pace_factor": 1.0, "entries": es, "unscheduled": []}


def compare(p):
    base_row = {"name": p["name"], "state": p["state"], "sha256": p["sha256"], "has_base": False, "base_sha256": None,
                "base_approved_by": None, "base_approved_at": None, "diff": None}
    if p["name"] == "shop-q4":
        base_row.update(has_base=True, base_sha256=p["sha256"], base_approved_by="demo", base_approved_at=iso(3),
                        diff={"same": True, "plan": [], "added": [], "removed": [], "changed": [], "hours": {"old": 6.5, "new": 6.5}})
    if p["name"] == "payment-form":
        base_row.update(has_base=True, base_sha256=SHA_B, base_approved_by="demo", base_approved_at=iso(30), diff={
            "same": False, "plan": [{"field": "title", "old": "Payment form v1", "new": "Payment form"}],
            "added": ["shop/W2"], "removed": ["shop/W0"],
            "changed": [{"key": "shop/W1", "fields": [{"field": "hours", "old": 2, "new": 3}, {"field": "depends_on", "old": ["shop/W0"], "new": []},
                                                      {"field": "prompt", "old": 4, "new": 6}]}], "hours": {"old": 4, "new": 4}})
    return base_row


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
                state = {"role": "admin", "view": view(), "calls": [], "slots": []}

                def route(r):
                    path = r.request.url.split(root)[-1].split("?")[0]
                    query = r.request.url.split("?", 1)[1] if "?" in r.request.url else ""
                    m = r.request.method
                    plans = {p["name"]: p for p in state["view"]["plans"]}
                    seg = path.split("/")
                    if path == "/api/me":
                        user = {"name": "demo", "role": state["role"], "emoji": "🙂"}
                        st, data = 200, {"logged_in": True, "user": user, "firm": {"on": True, "env": "AIWERKSTATT_FIRM", "features": features}}
                    elif path == "/api/firm":
                        st, data = 200, co.firm(control=state["role"] == "admin")
                    elif path == "/api/firm/plans" and m == "GET":
                        st, data = (200, state["view"]) if state["role"] == "admin" else (403, {"error": "Admins only."})
                    elif path.startswith("/api/firm/plans/") and len(seg) == 6 and seg[5] == "schedule" and seg[4] in plans:
                        n = int(query.split("=")[1]) if query.startswith("slots=") else 2
                        state["slots"].append(n)
                        st, data = 200, schedule(plans[seg[4]], n)
                    elif path.startswith("/api/firm/plans/") and len(seg) == 6 and seg[5] == "diff" and seg[4] in plans:
                        st, data = 200, compare(plans[seg[4]])
                    elif path.startswith("/api/firm/plans/") and m == "POST" and len(seg) == 6 and seg[4] in plans:
                        state["calls"].append((path, json.loads(r.request.post_data or "{}")))
                        p = plans[seg[4]]
                        if seg[5] == "approve":
                            p.update(state="approved", approved=True, approved_by="demo", approved_at=iso(0))
                        elif seg[5] == "pause":
                            p["paused"] = True
                        elif seg[5] == "resume":
                            p["paused"] = False
                        elif seg[5] == "withdraw":
                            p.update(state="withdrawn", approved=False, paused=False)
                        st, data = 200, {"ok": True, "name": p["name"]}
                    elif path == "/api/firm/plan-entries/option" and m == "POST":
                        state["calls"].append((path, json.loads(r.request.post_data or "{}")))
                        st, data = 200, {"ok": True}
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
                    for bad in ("Failed to fetch", "HTTP ", "undefined", "NaN", "[object", '{"', "plans.", "firm.", "err.", "shop/A", "shop/D", "shop/W",
                                "claude-sonnet", "waiting_release", "projectplan"):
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

                def small_taps(sel, label):
                    if b > 500:
                        return
                    bad = p.evaluate("(s) => [...document.querySelectorAll(s)].filter(e => e.getBoundingClientRect().height < 43.5).map(e => e.textContent.trim().slice(0, 20))", sel)
                    if bad:
                        problems.append("%s %d %s: tap targets under 44 px %r" % (label, b, farbe, bad))

                def reopen(hash_, selector):
                    """Full reload on a hash route and wait for the page: a hash-only goto does not reload, and a goto that
                    interrupts a running reload left the member scene without a page once on the NAS."""
                    p.goto(root + "/" + hash_)
                    p.reload(wait_until="load")
                    p.wait_for_selector(".hdr", timeout=30000)
                    p.wait_for_selector(selector, timeout=30000)

                # 1. the list
                p.goto(root + "/#/plans")
                p.wait_for_selector("[data-plan]")
                if p.locator("a[data-plan]").count() != 4:
                    problems.append("list %d %s: expected 4 plan cards" % (b, farbe))
                if p.locator("[data-runway=ok]").count() != 1:
                    problems.append("list %d %s: no reserve line" % (b, farbe))
                rows_flush("a[data-plan]", "plan cards")
                small_taps(".flowfilter", "filters")
                shot("01-list")

                # 2. the filter "Drafts"
                p.locator("[data-filter=draft]").click()
                p.wait_for_timeout(200)
                if p.locator("a[data-plan]").count() != 1:
                    problems.append("list %d %s: filter 'drafts' must leave 1 card" % (b, farbe))
                shot("02-list-drafts")
                p.locator("[data-filter=all]").click()

                # 3. the running plan
                p.locator("a[data-plan=shop-q4]").click()
                p.wait_for_selector("[data-section=timeline] [data-entry]")
                if p.locator("[data-section=entries] tr[data-entry]").count() != 5:
                    problems.append("detail %d %s: expected 5 entries" % (b, farbe))
                if p.locator("[data-section=timeline] [data-entry]").count() != 5:
                    problems.append("detail %d %s: expected 5 time line rows" % (b, farbe))
                if b <= 500 and p.evaluate("getComputedStyle(document.querySelector('.pltable tr[data-entry]')).display") != "block":
                    problems.append("detail %d %s: the entry table is not one card per entry on the phone" % (b, farbe))
                if p.locator("[data-section=entries] [data-action=option]").count() != 1:
                    problems.append("detail %d %s: the held option must offer a switch" % (b, farbe))
                small_taps("[data-section=actions] .btn, [data-section=actions] select, [data-section=entries] [data-action=option]", "actions")
                shot("03-detail-active")

                # 4. what if there were four slots
                p.select_option("[data-section=timeline] select", "4")
                p.wait_for_function("(n) => document.querySelector('[data-section=timeline] select').value === String(n)", arg=4)
                p.wait_for_timeout(400)
                if 4 not in state["slots"]:
                    problems.append("detail %d %s: the slot choice did not ask for 4 slots %r" % (b, farbe, state["slots"]))
                shot("04-detail-slots")

                # 5. option on, pause
                p.locator("[data-action=option]").click()
                p.wait_for_timeout(300)
                if ("/api/firm/plan-entries/option", {"target": "shop-q4:shop/A5", "reason": ""}) not in state["calls"]:
                    problems.append("option %d %s: wrong request %r" % (b, farbe, state["calls"]))
                p.locator("[data-section=actions] [data-action=pause]").click()
                p.wait_for_selector("[data-section=actions] [data-action=resume]")
                shot("05-detail-paused")

                # 6. the draft with the Chief as author; the approval asks for the PIN and the hash
                p.goto(root + "/#/plans/settings-rework")
                p.wait_for_selector("[data-section=diff]")
                if "Chief" not in p.inner_text(".pldetail .plauthor"):
                    problems.append("draft %d %s: the author is not named" % (b, farbe))
                shot("06-detail-draft")
                p.locator("[data-action=approve]").click()
                p.wait_for_selector("[role=dialog] input[type=password]")
                shot("07-approve-dialog")
                p.fill("[role=dialog] input[type=password]", "123456")
                p.locator("[role=dialog] button[type=submit]").click()
                p.wait_for_selector("[data-section=actions] [data-action=pause]")
                if ("/api/firm/plans/settings-rework/approve", {"sha256": SHA_C, "confirm": "123456"}) not in state["calls"]:
                    problems.append("approve %d %s: wrong request %r" % (b, farbe, state["calls"]))

                # 7. withdrawn plan with a diff against what was approved; withdraw dialog on the running one
                p.goto(root + "/#/plans/payment-form")
                p.wait_for_selector("[data-diff=changed]")
                if p.locator("[data-diff]").count() != 4:
                    problems.append("diff %d %s: expected title, added, removed and changed lines" % (b, farbe))
                shot("08-detail-diff")
                p.goto(root + "/#/plans/shop-q4")
                p.wait_for_selector("[data-action=withdraw]")
                p.locator("[data-action=withdraw]").click()
                p.wait_for_selector("[role=dialog]")
                shot("09-withdraw-dialog")
                p.locator("[role=dialog] .btn.ghost").click()

                # 8. German list, then an empty list
                p.evaluate("localStorage.setItem('aiw_lang','de')")
                reopen("#/plans", "a[data-plan]")
                if "Vorrat" not in p.inner_text("body") or "Entzogen" not in p.inner_text("body"):
                    problems.append("list %d %s: German text missing" % (b, farbe))
                shot("10-list-de")
                p.evaluate("localStorage.setItem('aiw_lang','en')")
                state["view"] = view(plans=[], low=False)
                reopen("#/plans", "[data-view=plans]")
                p.wait_for_timeout(300)
                shot("11-list-empty")

                # 9. the reserve runs low
                state["view"] = view(low=True)
                reopen("#/plans", "[data-runway=low]")
                shot("12-list-low")

                # 10. a member sees no data
                state["role"] = "member"
                reopen("#/plans", "[data-view=plans]")
                if p.locator("a[data-plan]").count() or p.locator("[data-action]").count():
                    problems.append("list %d %s: a member sees plans or controls" % (b, farbe))
                shot("13-list-member")
                cx.close()
                br.close()
    srv.shutdown()
    data = layout_check.report(findings, [], widths, ["light" if s == "hell" else "dark" for s in schemes],
                               sorted(browsers), "plans view (fixture)")
    layout_check.write(data, a.out)
    print(data["line"])
    print("PROBLEMS:", problems or "none")
    return 1 if problems or data["open"] else 0


if __name__ == "__main__":
    sys.exit(main())
