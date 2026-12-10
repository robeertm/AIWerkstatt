"""Walk-through of the acceptance findings B1, B4, B5, B6 (fixture + intercepted API answers, no backend).

Scenes: the chat of a Chief without a connected provider (B1: a clear sentence and the way to connect one, instead of
a Chief that thinks for ever); the audit table of a machine on a phone (B4: normal-sized result chip, no word broken in
the middle of a label); long task titles in the chat (B5: cut at a word end with an ellipsis, the full title as tooltip);
the repository import of an already imported repository (B6: "Open it" with the project instead of "fix that first").
Every scene is photographed and measured with scripts/layout_check.py.
Run (after `cd frontend && npm run build`):
  python3 scripts/befunde_rundgang.py --out OUT [--breiten 390,1512] [--farben hell] [--engine webkit|chromium]
Exit 1 on a failed assertion, raw text or open layout findings.
"""
import argparse
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import chat_rundgang as chat  # noqa: E402
import import_rundgang as imp  # noqa: E402
import layout_check  # noqa: E402

base, upd = chat.base, chat.upd
LONG = "Also build a contact page with a map, the opening hours for every weekday and a small form for questions"
SHORT = "Also build a contact page with a map, the opening hours for every weekday and a small…"
MACHINE = {"id": "m1", "name": "Office laptop", "kind": "laptop", "system": "linux", "state": "ready", "ceiling": "folders",
           "roots": ["/home/alice/projects"], "address": "192.0.2.10", "port": 22, "user": "alice", "fingerprints": [],
           "created_by": "demo", "created_at": "2026-12-09T10:00:00Z", "paired_at": "2026-12-09T10:05:00Z",
           "last_seen": "2026-12-10T08:00:00Z", "last_error": None, "revoked_at": None, "remote_removed": None,
           "info": {"hostname": "box", "os": "Linux 6"}, "pairing_open": False, "pair_expires": None, "has_key": True,
           "grants": [{"project_id": "demo-app", "level": "folders", "folders": ["/home/alice/projects"]}]}
AUDIT = [{"id": i + 1, "ts": "2026-12-10T08:%02d:00Z" % (10 + i), "machine_id": "m1", "actor": actor, "op": op,
          "target": target, "result": res, "detail": "", "ms": ms} for i, (actor, op, target, res, ms) in enumerate([
              ("task:12/demo-app", "read", "/home/alice/projects/shop/README.md", "ok", 41),
              ("task:12/demo-app", "run", "ls -la /home/alice/projects/shop", "refused", 3),
              ("demo", "grants.set", "", "ok", 12)])]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=os.environ.get("RUNDGANG_OUT"), required=not os.environ.get("RUNDGANG_OUT"))
    ap.add_argument("--dist", default="")
    ap.add_argument("--breiten", default="390,1512")
    ap.add_argument("--farben", default="hell")
    ap.add_argument("--engine", default="")
    ap.add_argument("--prefix", default="nachher")
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    from playwright.sync_api import sync_playwright
    srv = upd.serve(chat.find_dist(a.dist))
    root = "http://127.0.0.1:%d" % srv.server_address[1]
    problems, findings = [], []
    with sync_playwright() as pw:
        for farbe in a.farben.split(","):
            for b in [int(x) for x in a.breiten.split(",")]:
                eng = a.engine or ("webkit" if b <= 500 else "chromium")
                br = getattr(pw, eng).launch()
                opts = dict(viewport={"width": b, "height": 844 if b <= 500 else 900},
                            color_scheme="dark" if farbe == "dunkel" else "light", reduced_motion="reduce")
                if b <= 500:
                    opts.update(is_mobile=True, has_touch=True, device_scale_factor=2)

                def page(chat_view=None, work=None, dup=False):
                    cx = br.new_context(**opts)
                    cx.add_init_script("localStorage.setItem('aiw_onboarded','1')")
                    p = cx.new_page()
                    p.set_default_navigation_timeout(90000)
                    get = base.answers([base.PROJ])

                    def route(r):
                        path = r.request.url.split(root)[-1].split("?")[0]
                        js = lambda st, body: r.fulfill(status=st, content_type="application/json", body=json.dumps(body))  # noqa: E731
                        if path == "/api/me":
                            me = json.loads(json.dumps(base.ADMIN))
                            if chat_view is not None:
                                me["firm"] = {"on": True, "env": "AIWERKSTATT_FIRM", "features": [{"key": "chief", "enabled": True}]}
                            return js(200, me)
                        if path == "/api/firm/chat" and chat_view is not None:
                            return js(200, chat_view)
                        if path == "/api/firm/chat/work":
                            return js(200, {"slots": {"max": 2, "busy": 1, "waiting": 0, "runs": [
                                {"slot": 1, "thread": 2, "project": "demo-app", "project_name": "Demo app", "title": SHORT,
                                 "title_full": LONG, "model": "demo", "model_label": "Demo", "role": "build", "started_at": chat.ts(-5)}]},
                                "recent": [], "waiting": {"questions": 0, "proposals": 0, "messages": 1},
                                "mode": "leading", "budget": {"daily": 20, "left": 20}})
                        if path == "/api/firm/chat/read":
                            return js(200, {"upto": 0, "unread": 0})
                        if path == "/api/providers":
                            return js(200, imp.PROVIDERS)
                        if path == "/api/import/sources":
                            return js(200, imp.SOURCES)
                        if path == "/api/import/repo" and r.request.method == "POST":
                            return js(409, {"error": "This repository is already imported as “Hello-World”.",
                                            "duplicate": {"project_id": "hello-world", "project_name": "Hello-World"}})
                        if path == "/api/machines":
                            return js(200, {"machines": [MACHINE], "levels": ["read", "folders", "full"],
                                            "kinds": ["desktop", "laptop", "server", "nas"], "systems": ["linux", "macos", "windows"]})
                        if path == "/api/machines/m1":
                            return js(200, {"machine": dict(MACHINE, audit=AUDIT)})
                        if path == "/api/machines/m1/audit":
                            return js(200, {"lines": AUDIT, "chain": {"ok": True, "count": len(AUDIT), "first_bad": None}})
                        st, data = get(path)
                        r.fulfill(status=st, content_type="application/json", body=json.dumps(data))
                    p.route("**/api/**", route)
                    return p

                def shot(p, name):
                    p.wait_for_timeout(800)
                    p.evaluate("document.getAnimations().forEach(a => { try { if (a.effect && a.effect.getTiming().iterations !== Infinity) a.finish() } catch (e) {} })")
                    p.screenshot(path=os.path.join(a.out, "%s-%s-%s-%d-%s.png" % (a.prefix, name[:2], name[3:], b, farbe)))
                    txt = p.inner_text("body")
                    for bad in ("undefined", "NaN", "[object", "Traceback", "title_full"):
                        if bad in txt:
                            problems.append("%s %d %s: raw text %r" % (name, b, farbe, bad))
                    if re.search(r"\b(?:chat|import|machines|err|confirm)\.[a-z][A-Za-z.]+", txt):
                        problems.append("%s %d %s: raw catalog key" % (name, b, farbe))
                    for f in layout_check.measure(p, b, eng, farbe):
                        f["element"] = "%s: %s" % (name, f.get("element", ""))
                        findings.append(f)

                # B1: no connected provider -> a sentence and a button, not "Thinking…" for ever
                v = chat.view([chat.human(1, "Please build me a small shop page.", "sent", -2)], mode="leading", state="asleep")
                v["chief"]["provider"], v["chief"]["connected"] = "claude", False
                p = page(v); p.goto(root + "/#/chat"); p.wait_for_selector(".chatlist [data-id]")
                p.wait_for_selector("[data-notice=no-provider]")
                if "Thinking" in p.inner_text(".chathdr"):
                    problems.append("B1 %d %s: still says Thinking" % (b, farbe))
                if b <= 500 and p.evaluate("(() => { const e = document.querySelector('[data-notice=no-provider] button'); return e.getBoundingClientRect().height })()") < 44:
                    problems.append("B1 %d %s: the connect button is under 44 px" % (b, farbe))
                shot(p, "B1-chef-ohne-anbieter"); p.context.close()
                v["chief"]["connected"] = True
                p = page(v); p.goto(root + "/#/chat"); p.wait_for_selector(".chatlist [data-id]")
                if p.locator("[data-notice=no-provider]").count():
                    problems.append("B1 %d %s: the notice shows although the provider is connected" % (b, farbe))
                p.context.close()

                # B4: audit table of a machine
                p = page(); p.goto(root + "/#/machines"); p.wait_for_selector("text=Office laptop")
                p.click("text=Details"); p.wait_for_selector("[data-section=audit] table")
                chip_h = p.evaluate("Math.max(...[...document.querySelectorAll('.mach-tbl .chip')].map(e => e.getBoundingClientRect().height))")
                if chip_h > 44:
                    problems.append("B4 %d %s: a result chip is %d px tall" % (b, farbe, chip_h))
                if b <= 500:
                    broke = p.evaluate("""() => [...document.querySelectorAll('.mach-tbl td')].filter(td => { const c = getComputedStyle(td, '::before'); return c.overflowWrap !== 'normal' }).length""")
                    if broke:
                        problems.append("B4 %d %s: a label may still break inside a word" % (b, farbe))
                p.locator("[data-section=audit]").scroll_into_view_if_needed()
                shot(p, "B4-audit-tabelle"); p.context.close()

                # B5: long task titles
                msg = chat.human(1, "Please add a contact page.", "answered", -30, open_=False)
                msg["work"] = [{"thread": 2, "actions": ["task"], "tier": "light", "model": "demo", "model_label": "Demo", "effort": "",
                                "reason": "", "status": "running", "title": SHORT, "title_full": LONG, "project": "demo-app",
                                "project_name": "Demo app", "slot": 1, "accepted": None}]
                p = page(chat.view([msg], mode="leading", state="thinking")); p.goto(root + "/#/chat"); p.wait_for_selector(".chatlist .worktitle")
                for el in p.locator(".chatlist .worktitle").all():
                    t = el.inner_text()
                    if t.strip().endswith(("a small", "a sm")) or ("…" not in t and len(t) > 60):
                        problems.append("B5 %d %s: title not cut at a word end with an ellipsis: %r" % (b, farbe, t))
                    if not el.get_attribute("title"):
                        problems.append("B5 %d %s: the full title is not offered as tooltip" % (b, farbe))
                shot(p, "B5-aufgabentitel"); p.context.close()

                # B6: duplicate repository
                p = page(); p.goto(root + "/", wait_until="domcontentloaded"); p.wait_for_selector("[data-testid=import-open]")
                p.click("[data-testid=import-open]"); p.wait_for_selector("[data-testid=import-dialog]")
                p.fill("input[type=url]", "github.com/octocat/Hello-World")
                p.locator("[data-testid=import-dialog] .btn.primary >> nth=-1").click()
                p.wait_for_selector("[data-testid=import-dup]")
                txt = p.inner_text("[data-testid=import-dialog]")
                if "Fix that first" in txt or "Open it" not in txt:
                    problems.append("B6 %d %s: the duplicate does not offer Open it: %r" % (b, farbe, txt[-200:]))
                shot(p, "B6-repo-dublette"); p.context.close()
                br.close()
    for f in findings:
        problems.append("layout: %s" % json.dumps(f, ensure_ascii=False)[:300])
    with open(os.path.join(a.out, "layout_befunde.json"), "w") as f:
        json.dump({"format": "layout-befunde/1", "findings": findings, "problems": problems}, f, ensure_ascii=False, indent=1)
    for x in problems:
        print("PROBLEM", x)
    print("LAYOUT: geprueft %s %s, Befunde %d" % (a.breiten, a.farben, len(findings)))
    sys.exit(1 if problems else 0)


if __name__ == "__main__":
    main()
