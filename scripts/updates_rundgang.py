"""Walk-through of the updates view #/updates and #/updates/<id> (fixture + intercepted API answers, no backend).

Scenes: the list (own stack card, five watched containers: ready, maturing, rolled back, on hold, up to date), the filter
"Trouble", the detail of the ready one (facts, actions, before/after of the last run, protocol), the "Apply now" dialog (sends the
digest the person saw), hold and skip clicks, the detail of the rolled-back one (what got worse and why), the emergency stop dialog
(own PIN), the German list, an empty list, and the page as a member (no data, no controls). Every scene is photographed and measured
with scripts/layout_check.py. Extra assertions: cards of one row end on the same line, tap targets of at least 44 px on the phone,
no raw text, no sideways scroll. Exit 1 on a failed assertion, raw text or open layout findings.
Run (after `cd frontend && npm run build`):
  python3 scripts/updates_rundgang.py --out OUT [--breiten 390,1512] [--farben hell,dunkel] [--engine webkit|chromium] [--dist DIR]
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
import demo_world as world  # noqa: E402  (the version shown is the current one)



NOW = datetime.datetime.now(datetime.timezone.utc).timestamp()
D1, D2, D3 = ("sha256:" + c * 64 for c in "123")


def sample(health="healthy", restarts=0, errors=0, probe=True):
    return {"at": NOW - 3600, "present": True, "status": "running", "health": health, "restarts": restarts, "minutes": 10, "errors": errors,
            "log_read": True, "probe_ok": probe}


def run(rid, phase, hours, before, after, reasons=()):
    return {"id": rid, "phase": phase, "started": NOW - hours * 3600, "finished": NOW - hours * 3600 + 700, "from_digest": D1, "to_digest": D2,
            "before": before, "after": after, "reasons": list(reasons), "detail": "ok"}


def item(iid, name, state, mode="observe", ref="registry.example/media/%s:1.4", **kw):
    base_ = {"id": iid, "key": "compose:media/" + name, "kind": "project", "name": name, "project": "media", "service": name, "image": ref % name,
             "status": "running", "health": "healthy", "present": True, "state": state, "mode": mode,
             "settings": {"mode": mode, "probe": "", "window": "", "maturity_days": None},
             "effective": {"maturity_days": 3, "window": "02:00-06:00", "probe": ""},
             "check": {"state": "update" if state in ("ready", "maturing", "held") else "current", "error": None, "last": NOW - 1800, "requested": False},
             "current_digest": D1, "candidate_digest": None, "candidate_seen": None, "mature_at": None, "newer_tag": None, "blocked_digest": None,
             "apply_blocker": None, "active_run": None, "detail": "", "last_seen": NOW,
             "hold": {"on": False, "until": None, "by": None}, "skipped": False, "skipped_tag": False,
             "apply_now": {"pending": False, "blocker": None}, "window_open": False, "last_run": None}
    base_.update(kw)
    return base_


RUN_OK = run("a" * 16, "done", 50, sample(), dict(sample(errors=1), image_ok=True))
RUN_BAD = run("b" * 16, "rolled_back", 20, sample(), dict(sample("unhealthy", 1, 40, False), image_ok=True),
              ["the container is unhealthy after the update", "the HTTP probe fails (it passed before)"])


def watch(empty=False, kill=False):
    items = [] if empty else [
        item("i-ready", "gallery", "ready", mode="apply", candidate_digest=D2, candidate_seen=NOW - 4 * 86400, mature_at=NOW - 86400,
             last_run=run("c" * 16, "done", 200, sample(), dict(sample(), image_ok=True)), newer_tag="1.5"),
        item("i-wait", "photos", "maturing", candidate_digest=D2, candidate_seen=NOW - 86400, mature_at=NOW + 2 * 86400, window_open=True),
        item("i-bad", "indexer", "current", mode="apply", blocked_digest=D3, last_run=RUN_BAD,
             apply_now={"pending": False, "blocker": "there is no newer version to apply"}),
        item("i-hold", "mailer", "held", candidate_digest=D2, candidate_seen=NOW - 3 * 86400, mature_at=NOW - 3600,
             hold={"on": True, "until": NOW + 5 * 86400, "by": "demo"}, apply_now={"pending": False, "blocker": "this container is on hold; release the hold first"}),
        item("i-ok", "proxy", "current", mode="apply", last_run=RUN_OK, ref="registry.example/edge/%s:2",
             apply_now={"pending": False, "blocker": "there is no newer version to apply"}),
    ]
    items.append({"id": "own1", "key": "compose:aiwerkstatt/web", "kind": "own", "name": "aiwerkstatt-web", "project": "aiwerkstatt", "service": "web",
                  "image": "ghcr.example/org/aiwerkstatt:" + world.VERSION, "status": "running", "health": "healthy", "present": True, "state": "own",
                  "mode": "observe", "settings": {}, "effective": {"maturity_days": 3, "window": "x", "probe": ""}, "check": {}, "current_digest": None,
                  "candidate_digest": None, "candidate_seen": None, "mature_at": None, "newer_tag": None, "blocked_digest": None,
                  "apply_blocker": "own", "active_run": None, "detail": "", "last_seen": NOW, "hold": {"on": False, "until": None, "by": None},
                  "skipped": False, "skipped_tag": False, "apply_now": {"pending": False, "blocker": "own"}, "window_open": False, "last_run": None})
    runs = [] if empty else [dict(RUN_OK, item_id="i-ok", key="k"), dict(RUN_BAD, item_id="i-bad", key="k"),
                              dict(run("c" * 16, "done", 200, sample(), dict(sample(), image_ok=True)), item_id="i-ready", key="k")]
    return {"items": items, "runs": runs, "projects": [{"project": "media", "added_by": "demo", "added": NOW - 9e5}], "registries": [],
            "kill_switch": kill, "own": {"version": world.VERSION, "managed_by": "updater"},
            "defaults": {"maturity_days": 3, "window": "02:00-06:00", "check_hours": 6, "settle_s": 600}}


def protocol(rid):
    r = RUN_BAD if rid == "b" * 16 else RUN_OK
    steps = [{"at": r["started"], "kind": "applying", "detail": "", "reasons": []},
             {"at": r["finished"], "kind": "rolled_back" if r["phase"] == "rolled_back" else "applied", "detail": "", "reasons": r["reasons"]}]
    return dict(r, key="compose:media/x", image="registry.example/media/x:1.4", steps=steps)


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
                state = {"role": "admin", "view": watch(), "calls": []}

                def route(r):
                    path = r.request.url.split(root)[-1].split("?")[0]
                    m = r.request.method
                    seg = path.split("/")
                    items = {i["id"]: i for i in state["view"]["items"]}
                    if path == "/api/me":
                        user = {"name": "demo", "role": state["role"], "emoji": "🙂"}
                        st, data = 200, {"logged_in": True, "user": user, "firm": {"on": True, "env": "AIWERKSTATT_FIRM", "features": features}}
                    elif path == "/api/firm":
                        st, data = 200, co.firm(control=state["role"] == "admin")
                    elif path == "/api/firm/update-watch" and m == "GET":
                        st, data = (200, state["view"]) if state["role"] == "admin" else (403, {"error": "Admins only."})
                    elif path.startswith("/api/firm/update-watch/runs/"):
                        st, data = 200, protocol(seg[-1])
                    elif path == "/api/update/settings":
                        st, data = 200, {"auto": False, "hold": None, "current": world.VERSION, "window": "02:00-05:00", "check_enabled": True,
                                         "updater": True, "previous": None, "last_auto": None}
                    elif path == "/api/update":
                        st, data = 200, {"current": world.VERSION, "latest": world.VERSION, "update_available": False, "url": "https://example.org/r"}
                    elif path.startswith("/api/firm/update-watch/items/") and m == "POST" and len(seg) == 7 and seg[5] in items:
                        body = json.loads(r.request.post_data or "{}")
                        state["calls"].append((seg[6], body))
                        it = items[seg[5]]
                        if seg[6] == "apply-now":
                            it["apply_now"] = {"pending": True, "blocker": None}
                        elif seg[6] == "hold":
                            it["hold"] = {"on": body.get("hold") is not False, "until": NOW + 3 * 86400, "by": "demo"}
                            it["state"] = "held" if it["hold"]["on"] else "ready"
                        elif seg[6] == "skip":
                            it["skipped"] = body.get("skip") is not False
                            it["state"] = "skipped" if it["skipped"] else "ready"
                        st, data = 200, {"ok": True, "item": it}
                    elif path == "/api/firm/update-watch/check":
                        state["calls"].append(("check", json.loads(r.request.post_data or "{}")))
                        st, data = 200, {"ok": True, "requested": 1}
                    elif path.startswith("/api/firm/services/update-watch/") and m == "POST":
                        state["calls"].append(("kill", json.loads(r.request.post_data or "{}")))
                        state["view"]["kill_switch"] = path.endswith("/off")
                        st, data = 200, {"ok": True, "changed": True}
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
                    for bad in ("Failed to fetch", "HTTP 4", "HTTP 5", "undefined", "NaN", "[object", '{"', "updates.", "firm.", "err.", "compose:", "sha256", "rolling_back", "rolled_back"):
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
                    p.goto(root + "/" + hash_)
                    p.reload(wait_until="load")
                    p.wait_for_selector(".hdr", timeout=30000)
                    p.wait_for_selector(selector, timeout=30000)

                # 1. the list
                p.goto(root + "/#/updates")
                p.wait_for_selector("a[data-item]")
                if p.locator("a[data-item]").count() != 5:
                    problems.append("list %d %s: expected 5 cards" % (b, farbe))
                if p.locator("[data-section=own]").count() != 1:
                    problems.append("list %d %s: no own stack card" % (b, farbe))
                rows_flush("a[data-item]", "cards")
                small_taps(".flowfilter, [data-action=check-all], [data-action=open-updater], [data-action=kill]", "list controls")
                shot("01-list")
                p.locator("[data-filter=trouble]").click()
                p.wait_for_timeout(200)
                if p.locator("a[data-item]").count() != 1:
                    problems.append("list %d %s: filter 'trouble' must leave 1 card" % (b, farbe))
                shot("02-list-trouble")
                p.locator("[data-filter=all]").click()
                p.locator("[data-action=check-all]").click()
                p.wait_for_selector("[role=status]")

                # 2. the ready one: facts, actions, before/after, protocol
                p.locator("a[data-item=gallery]").click()
                p.wait_for_selector("[data-section=run] [data-step]")
                small_taps("[data-section=actions] .btn, [data-section=actions] select", "actions")
                shot("03-detail-ready")
                p.locator("[data-action=apply-now]").click()
                p.wait_for_selector("[role=dialog]")
                shot("04-apply-dialog")
                p.locator("[data-confirm=apply]").click()
                p.wait_for_selector("[data-section=actions] [role=status]")
                if ("apply-now", {"digest": D2}) not in state["calls"]:
                    problems.append("apply %d %s: wrong request %r" % (b, farbe, state["calls"]))
                shot("05-detail-apply-requested")
                p.locator("[data-action=skip]").click()
                p.wait_for_selector("[data-action=unskip]")
                shot("06-detail-skipped")
                p.locator("[data-action=unskip]").click()
                p.wait_for_selector("[data-action=skip]")
                p.locator("[data-action=hold]").click()
                p.wait_for_selector("[data-action=release]")
                if not any(c[0] == "hold" and c[1].get("days") == 3 for c in state["calls"]):
                    problems.append("hold %d %s: wrong request %r" % (b, farbe, state["calls"]))
                shot("07-detail-held")

                # 3. the rolled back one
                p.goto(root + "/#/updates/i-bad")
                p.wait_for_selector("[data-section=reasons]")
                if p.locator("[data-cmp][data-worse='1']").count() < 3:
                    problems.append("rolled back %d %s: the rows that got worse are not marked" % (b, farbe))
                shot("08-detail-rolled-back")

                # 4. the emergency stop asks for the own PIN
                p.goto(root + "/#/updates")
                p.wait_for_selector("[data-action=kill]")
                p.locator("[data-action=kill]").click()
                p.wait_for_selector("[role=dialog] input[type=password]")
                shot("09-kill-dialog")
                p.fill("[role=dialog] input[type=password]", "123456")
                p.locator("[data-confirm=kill]").click()
                p.wait_for_selector("[data-kill=on]")
                if ("kill", {"pin": "123456"}) not in state["calls"]:
                    problems.append("kill %d %s: wrong request %r" % (b, farbe, state["calls"]))
                shot("10-list-killed")

                # 5. German list, then an empty list
                p.evaluate("localStorage.setItem('aiw_lang','de')")
                reopen("#/updates", "a[data-item]")
                if "Notaus" not in p.inner_text("body") or "Reift" not in p.inner_text("body"):
                    problems.append("list %d %s: German text missing" % (b, farbe))
                shot("11-list-de")
                p.evaluate("localStorage.setItem('aiw_lang','en')")
                state["view"] = watch(empty=True)
                reopen("#/updates", "[data-view=updates]")
                p.wait_for_selector("[data-section=own]")
                shot("12-list-empty")

                # 6. a member sees no data
                state["role"] = "member"
                reopen("#/updates", "[data-view=updates]")
                if p.locator("a[data-item]").count() or p.locator("[data-action]").count():
                    problems.append("list %d %s: a member sees data or controls" % (b, farbe))
                shot("13-list-member")
                cx.close()
                br.close()
    srv.shutdown()
    data = layout_check.report(findings, [], widths, ["light" if s == "hell" else "dark" for s in schemes],
                               sorted(browsers), "updates view (fixture)")
    layout_check.write(data, a.out)
    print(data["line"])
    print("PROBLEMS:", problems or "none")
    return 1 if problems or data["open"] else 0


if __name__ == "__main__":
    sys.exit(main())
