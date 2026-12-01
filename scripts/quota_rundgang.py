"""Walk-through of the per-account quota page and the tier policy (fixture + intercepted API answers, no backend).

Scenes: #/company/quota with three accounts (a subscription on plan with a curve, an API key ahead of plan with tokens and
a hand limit, a local account) and the tier policy table; the company placeholder with its link; the gallery with the
legacy card replaced by a pointer. Every scene is photographed and measured with scripts/layout_check.py. Also checks that
a mode tap and a tier change send the right request. Exit 1 on a failed assertion, raw text or open layout findings.
Run (after `cd frontend && npm run build`):
  python3 scripts/quota_rundgang.py --out OUT [--breiten 390,1512] [--farben hell,dunkel] [--engine webkit|chromium] [--dist DIR]
"""
import argparse
import copy
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = next((r for r in (os.environ.get("REPO"), os.getcwd(), os.path.dirname(HERE))
             if r and os.path.isfile(os.path.join(r, "scripts", "layout_check.py"))), os.path.dirname(HERE))
sys.path[:0] = [HERE, os.path.join(ROOT, "scripts")]
import errors_rundgang as base  # noqa: E402  (fixtures)
import layout_check  # noqa: E402
import update_rundgang as upd  # noqa: E402  (static server, dist lookup)


def curve():
    now = int(time.time())
    start, reset = now - 3 * 86400, now + 4 * 86400
    goal = reset - 3600
    pts = lambda f: [{"ts": start + i * 6 * 3600, "pct": f(i)} for i in range(0, 13)]
    return {"start_ts": start, "goal_ts": goal, "reset_ts": reset, "target_pct": 95, "now_ts": now,
            "target": [{"ts": start, "pct": 0}, {"ts": goal, "pct": 95}, {"ts": reset, "pct": 95}],
            "actual": pts(lambda i: round(i * 3.3, 1)), "forecast": [{"ts": now, "pct": 40}, {"ts": reset, "pct": 92}]}


def account(**o):
    a = {"id": "acc-1", "name": "Main plan", "provider": "claude", "provider_label": "Claude", "kind": "subscription", "enabled": True,
         "mode": "on", "mode_source": "setting", "mode_since": None, "mode_by": None, "state": "on_plan", "readable": True, "stale": False,
         "window": {"kind": "week", "start": "2026-11-27T00:00:00Z", "reset": "2026-12-04T00:00:00Z", "goal": "2026-12-03T23:00:00Z"},
         "week": {"actual_pct": 40, "target_pct": 41.2, "gap_pct": -1.2, "goal_pct": 95, "forecast_goal_pct": 92, "estimated": False, "raw_pct": 40},
         "tokens": None, "short_window": {"pct": 22, "target_pct": 30},
         "slots": {"cap": 3, "target": 3, "min": 1, "max": 5, "busy": 2, "waiting": 1, "reserve": 0, "urgent_waiting": 0, "hand_cap": None,
                   "max_concurrent": None, "enforced": True},
         "measurement": {"measured": None, "age_s": 240}, "curve": curve(),
         "events": [{"at": "2026-11-30T09:10:00Z", "kind": "switch", "before": 2, "after": 3, "observed_only": False, "state": "behind_plan"},
                    {"at": "2026-11-30T08:00:00Z", "kind": "setting", "before": "observe", "after": "on", "observed_only": False, "state": None}],
         "param": {}}
    a.update(o)
    return a


ACCOUNTS = [
    account(),
    account(id="acc-2", name="Team API key", provider="openai", provider_label="OpenAI", kind="api_key", state="ahead_of_plan", curve=None,
            week={"actual_pct": 68, "target_pct": 55, "gap_pct": 13, "goal_pct": 95, "forecast_goal_pct": None, "estimated": True, "raw_pct": None},
            tokens={"used": 6800000, "budget": 10000000}, short_window=None,
            slots={"cap": 1, "target": 1, "min": 1, "max": 4, "busy": 1, "waiting": 2, "reserve": 0, "urgent_waiting": 0, "hand_cap": 2,
                   "max_concurrent": None, "enforced": True},
            events=[{"at": "2026-11-30T10:00:00Z", "kind": "hand", "before": None, "after": 2, "observed_only": False, "state": None}]),
    account(id="acc-3", name="Workstation model", provider="ollama", provider_label="Local models", kind="local", state="local", curve=None,
            week={"actual_pct": None, "target_pct": None, "gap_pct": None, "goal_pct": 95, "forecast_goal_pct": None, "estimated": False, "raw_pct": None},
            short_window=None, window=None, events=[],
            slots={"cap": None, "target": None, "min": None, "max": None, "busy": 1, "waiting": 0, "reserve": 0, "urgent_waiting": 0, "hand_cap": None,
                   "max_concurrent": 2, "enforced": False}),
]
QUOTA = {"format": "account-quota/1", "kill": False, "modes": ["off", "observe", "on"], "accounts": ACCOUNTS}


def tiers():
    classes = ["trivial", "light", "standard", "hard", "critical"]
    def prov(pid, label, models, efforts, pol):
        rows = []
        for i, c in enumerate(classes):
            m = models[min(i, len(models) - 1)]
            e = efforts[min(i, len(efforts) - 1)]
            src = "policy" if c in pol else "default"
            rows.append({"class": c, "model": models[-1]["id"] if src == "policy" else m["id"], "effort": pol.get(c, e), "source": src,
                         "default_model": m["id"], "default_effort": e})
        return {"id": pid, "label": label, "efforts": efforts, "models": models, "rows": rows}
    return {"classes": classes, "providers": [
        prov("claude", "Claude", [{"id": "small", "label": "Small"}, {"id": "medium", "label": "Medium"}, {"id": "large", "label": "Large"}],
             ["low", "medium", "high"], {"hard": "high"}),
        prov("openai", "OpenAI", [{"id": "mini", "label": "Mini"}, {"id": "full", "label": "Full"}], ["low", "medium", "high"], {}),
        prov("ollama", "Local models", [{"id": "local-a", "label": "Local A"}], ["medium"], {}),
    ]}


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
    features = [{"key": "quota", "title": "Quota", "purpose": "", "label_key": "firm.feature.quota", "env": "X", "enabled": True},
                {"key": "tiers", "title": "Tiers", "purpose": "", "label_key": "firm.feature.tiers", "env": "X", "enabled": True}]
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
                state = {"quota": copy.deepcopy(QUOTA), "tiers": tiers(), "calls": []}

                def route(r):
                    path = r.request.url.split(root)[-1].split("?")[0]
                    m = r.request.method
                    if path == "/api/me":
                        st, data = 200, dict(base.ADMIN, firm={"on": True, "env": "AIWERKSTATT_FIRM", "features": features})
                    elif path == "/api/firm/quota":
                        st, data = 200, state["quota"]
                    elif path.startswith("/api/firm/quota/") and m == "PUT":
                        body = json.loads(r.request.post_data or "{}")
                        state["calls"].append(("quota", path, body))
                        acc = next(x for x in state["quota"]["accounts"] if x["id"] == path.rsplit("/", 1)[1])
                        if "mode" in body:
                            acc["mode"] = body["mode"]
                        if "hand_cap" in body:
                            acc["slots"]["hand_cap"] = body["hand_cap"]
                        st, data = 200, state["quota"]
                    elif path == "/api/firm/tiers":
                        if m != "GET":
                            body = json.loads(r.request.post_data or "{}")
                            state["calls"].append(("tiers", m, body))
                            prov = next(p for p in state["tiers"]["providers"] if p["id"] == body["provider"])
                            row = next(x for x in prov["rows"] if x["class"] == body["class"])
                            if m == "PUT":
                                row.update(model=body["model"], effort=body["effort"], source="policy")
                            else:
                                row.update(model=row["default_model"], effort=row["default_effort"], source="default")
                        st, data = 200, state["tiers"]
                    else:
                        st, data = base.answers([base.PROJ])(path)
                    r.fulfill(status=st, content_type="application/json", body=json.dumps(data))

                p = cx.new_page()
                p.route("**/api/**", route)

                def shot(name):
                    p.wait_for_timeout(700)
                    p.evaluate("document.getAnimations().forEach(a => { try { if (a.effect && a.effect.getTiming().iterations !== Infinity) a.finish() } catch (e) {} })")
                    p.wait_for_timeout(100)
                    p.screenshot(path=os.path.join(a.out, "%s-%d-%s.png" % (name, b, farbe)), full_page=True)
                    txt = p.inner_text("body")
                    for bad in ("Failed to fetch", "HTTP ", "undefined", "NaN", "[object", '{"', "quotaAcc.", "quota.mode", "firm.", "err.", "ahead_of_plan", "api_key"):
                        if bad in txt:
                            problems.append("%s %d %s: raw text %r" % (name, b, farbe, bad))
                    for f in layout_check.measure(p, b, eng_name, farbe):
                        f["element"] = "%s: %s" % (name, f.get("element", ""))
                        findings.append(f)

                # 1. the company placeholder links to the page
                p.goto(root + "/#/company")
                p.wait_for_selector(".firmsoon")
                if not p.locator("a[href='#/company/quota']").count():
                    problems.append("company %d %s: no link to the quota page" % (b, farbe))
                shot("01-company")

                # 2. gallery: legacy card replaced by a pointer
                p.goto(root + "/#/gallery")
                p.wait_for_selector("[data-testid=quota-moved]")
                if p.locator("[data-testid=quota-card]").count():
                    problems.append("gallery %d %s: legacy quota card still shown" % (b, farbe))
                shot("02-gallery")

                # 3. the page: three cards, equal heights per row, no sideways scroll
                p.goto(root + "/#/company/quota")
                p.wait_for_selector("[data-testid=quota-account]")
                p.wait_for_selector("[data-testid=tier-provider]")
                if p.locator("[data-testid=quota-account]").count() != 3:
                    problems.append("quota %d %s: expected 3 account cards" % (b, farbe))
                if p.evaluate("document.documentElement.scrollWidth > document.documentElement.clientWidth"):
                    problems.append("quota %d %s: horizontal scroll" % (b, farbe))
                tops = p.evaluate("[...document.querySelectorAll('[data-testid=quota-account]')].map(e => { const r = e.getBoundingClientRect(); return [Math.round(r.top + scrollY), Math.round(r.height)] })")
                rows = {}
                for top, h in tops:
                    rows.setdefault(top, set()).add(h)
                if any(len(v) > 1 for v in rows.values()):
                    problems.append("quota %d %s: cards of one row differ in height %r" % (b, farbe, tops))
                shot("03-quota-tiers")

                # 4. requests: mode tap, hand limit, tier change and reset
                card = p.locator("[data-testid=quota-account]").nth(0)
                card.get_by_role("button", name="Observe").click()
                p.wait_for_function("document.querySelectorAll('[data-testid=quota-account]')[0].querySelector('button[aria-pressed=true]').innerText === 'Observe'")
                card2 = p.locator("[data-testid=quota-account]").nth(1)
                card2.get_by_role("button", name="Clear").click()
                p.wait_for_timeout(300)
                sel = p.locator("[data-testid=tier-provider]").nth(0).locator("select").first
                sel.select_option("large")
                p.wait_for_selector("[data-testid=tier-provider] >> nth=0 >> button:has-text('Reset')")
                p.locator("[data-testid=tier-provider]").nth(0).get_by_role("button", name="Reset").first.click()
                p.wait_for_timeout(300)
                want = [("quota", "/api/firm/quota/acc-1", {"mode": "observe"}), ("quota", "/api/firm/quota/acc-2", {"hand_cap": None}),
                        ("tiers", "PUT", {"provider": "claude", "class": "trivial", "model": "large", "effort": "low"}),
                        ("tiers", "DELETE", {"provider": "claude", "class": "trivial"})]
                got = [tuple(c) for c in state["calls"]]
                if got != [tuple(w) for w in want]:
                    problems.append("requests %d %s: %r, wanted %r" % (b, farbe, got, want))
                shot("04-after-changes")
                cx.close()
                br.close()
    srv.shutdown()
    data = layout_check.report(findings, [], widths, ["light" if s == "hell" else "dark" for s in schemes],
                               sorted(browsers), "quota per account (fixture)")
    layout_check.write(data, a.out)
    print(data["line"])
    print("PROBLEMS:", problems or "none")
    return 1 if problems or data["open"] else 0


if __name__ == "__main__":
    sys.exit(main())
