"""Walk-through of the issue watch #/issues (fixture + intercepted API answers, no backend).

Scenes: the case list with five placeholder cases (new reporter, trusted reporter, an odd security report, a pull request,
one overdue), the repo filter, the German list; one case with its stages, analysis, task form, a waiting draft and the
editor (typing shows the preview with the footer, saving sends the right request, approving sends the decision after the
confirmation route); the reporters page with the book of one reporter opened; the repos page with the token form; the same
area as a member (admins only, no data call). Every scene is photographed and measured with scripts/layout_check.py. Extra
assertions: cards of one row end on the same line, no raw text, tap targets of at least 44 px on the phone, no sideways
scroll, the issue text with markup is shown as plain text. Exit 1 on a failed assertion, raw text or open layout findings.
Run (after `cd frontend && npm run build`):
  python3 scripts/issues_rundgang.py --out OUT [--breiten 390,1512] [--farben hell,dunkel] [--engine webkit|chromium] [--dist DIR]
"""
import argparse
import json
import os
import re
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = next((r for r in (os.environ.get("REPO"), os.getcwd(), os.path.dirname(HERE))
             if r and os.path.isfile(os.path.join(r, "scripts", "layout_check.py"))), os.path.dirname(HERE))
sys.path[:0] = [HERE, os.path.join(ROOT, "scripts")]
import errors_rundgang as base  # noqa: E402  (fixtures)
import layout_check  # noqa: E402
import update_rundgang as upd  # noqa: E402  (static server, dist lookup)

FOOTER = "\n\n---\n_Prepared with AI assistance and posted by the maintainers' issue watch._"
NOW = time.time()
H = 3600


def case(cid, num, title, stage="analysis", kind="issue", rid=None, login="reporter-a", trusted=False, odd=(), due=None, answered=None, window=24, repo="demo/shop", state="open", comments=2):
    i = ["analysis", "task", "build", "release", "reply", "close", "done"].index(stage)
    return {"id": cid, "repo_id": repo.replace("/", "-"), "remote": repo, "number": num, "key": "%s#%d" % (repo, num), "kind": kind, "title": title,
            "url": "https://forge.example/%s/issues/%d" % (repo, num), "forge_state": state, "stage": stage,
            "next_stages": ["analysis", "task", "build", "release", "reply", "close", "done"][i + 1:], "odd": list(odd), "human_required": bool(odd),
            "own_issue": False, "comments": comments, "opened_ts": NOW - 20 * H, "answer_due": due, "answer_window_h": window if due else None,
            "answered_at": answered, "overdue": bool(due and not answered and NOW >= due), "reporter_forge": "forge.example", "reporter_id": rid or 100 + cid,
            "reporter_login": login, "reporter_trusted": trusted, "reporter_alone": False}


CASES = [
    case(1, 41, "Cart total is wrong after removing an item <b>twice</b>", due=NOW - 2 * H, login="reporter-a", trusted=True),
    case(2, 42, "Please add a dark theme", stage="task", due=NOW + 3 * H, login="reporter-b", trusted=True),
    case(3, 43, "Found a vulnerability in the login form and a very long title that has to wrap onto several lines on the phone without being cut", odd=("security", "tone"), login="reporter-c", due=None),
    case(4, 44, "Fix typo in the readme", kind="pr", odd=("pr_with_code",), login="reporter-d"),
    case(5, 45, "Search is slow", stage="build", due=NOW + 20 * H, login="reporter-a", trusted=True),
]
REPOS = [{"id": "demo-shop", "remote": "demo/shop", "forge_url": "https://forge.example", "forge": "forge.example", "project": "shop",
          "enabled": True, "paused": False, "has_token": True, "poll_s": None},
         {"id": "demo-docs", "remote": "demo/docs", "forge_url": "https://forge.example", "forge": "forge.example", "project": "",
          "enabled": True, "paused": True, "has_token": True, "poll_s": None}]


def overview():
    return {"open": 5, "overdue": 1, "human_required": 2, "drafts_pending": 1, "tasks_open": 1, "repos": 2}


def listing(cases=CASES, repos=REPOS):
    return {"overview": overview(), "repos": repos, "tokens": [{"forge": "forge.example", "fingerprint": "ab12-cd34"}],
            "policy": {s: "draft" for s in ["analysis", "task", "build", "release", "reply", "close"]},
            "stages": ["analysis", "task", "build", "release", "reply", "close", "done"], "levels": ["draft", "trusted_alone"],
            "footer": FOOTER, "now": NOW, "cases": cases, "total": len(cases)}


def draft(did, cid, body, stage="build", action="comment", state="pending"):
    kind = "close" if action == "close" else ("final" if stage == "reply" else "interim")
    return {"kind": kind, "way": "", "id": did, "case_id": cid, "stage": stage, "action": action, "body": body, "state": state, "created_by": "demo", "created": NOW - 600,
            "decided_by": None, "decided": None, "posted": None, "error": None}


ANALYSIS = {"id": 1, "state": "done", "classification": "feature", "summary": "A dark theme is a contained change in the stylesheet and the settings page.",
            "task_title": "Add a dark theme", "task_text": "Add a theme switch to the settings page and the dark palette.", "reply": "Thanks, we will look at it.",
            "question": "Should the theme follow the system setting by default?", "fix_path": "src/theme.css", "fix_pattern": "prefers-color-scheme: dark",
            "error": None, "created": NOW - 900, "finished": NOW - 600, "snapshot": True, "commit_sha": "0" * 40}
FAILED_PROOF = {"id": 1, "kind": "release", "tag": "v1.2.0", "release_url": "https://forge.example/demo/shop/releases/tag/v1.2.0", "path": "src/theme.css",
                "pattern": "prefers-color-scheme: dark", "ok": False, "reason": "", "created": NOW - 300,
                "checks": [{"what": "release v1.2.0 is published", "key": "published", "ok": True, "detail": ""},
                           {"what": "src/theme.css contains the fix text", "key": "text", "ok": False, "detail": "text not found in the file"}]}

REPORTERS = [{"forge": "forge.example", "user_id": 101, "login": "reporter-a", "trusted": True, "alone": False, "note": "", "first_seen": NOW - 90 * H,
              "last_seen": NOW - H, "open_cases": 2, "ledger": {"issue_opened": 3, "comment": 6, "edited": 1}},
             {"forge": "forge.example", "user_id": 103, "login": "reporter-c", "trusted": False, "alone": False, "note": "", "first_seen": NOW - 30 * H,
              "last_seen": NOW - 2 * H, "open_cases": 1, "ledger": {"issue_opened": 1}}]
LEDGER = [{"id": 1, "forge": "forge.example", "user_id": 101, "repo_id": "demo-shop", "number": 41, "kind": "issue_opened", "at": "2026-12-01T10:00:00Z", "via": "poll"},
          {"id": 2, "forge": "forge.example", "user_id": 101, "repo_id": "demo-shop", "number": 41, "kind": "comment", "at": "2026-12-01T11:30:00Z", "via": "poll"}]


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
    features = [{"key": k, "title": k, "purpose": "", "label_key": "firm.feature." + k, "env": "X", "enabled": True} for k in ("issues", "flow", "book")]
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
                state = {"role": "admin", "drafts": [draft(7, 2, "Thanks, we look at a dark theme in the next build.")], "calls": [], "issue_reads": 0}

                def route(r):
                    path = r.request.url.split(root)[-1].split("?")[0]
                    m = r.request.method
                    if path == "/api/me":
                        user = {"name": "demo", "role": state["role"], "emoji": "🙂"}
                        st, data = 200, {"logged_in": True, "user": user, "firm": {"on": True, "env": "AIWERKSTATT_FIRM", "features": features}}
                    elif path == "/api/firm/issues" and m == "GET":
                        state["issue_reads"] += 1
                        if state["role"] != "admin":
                            st, data = 403, {"error": "Admins only."}
                        else:
                            q = r.request.url.split("?", 1)[-1] if "?" in r.request.url else ""
                            cs = [c for c in CASES if "repo=demo-docs" not in q] if "repo=" not in q or "repo=demo-shop" in q else []
                            st, data = 200, listing(cs)
                    elif path.startswith("/api/firm/issues/cases/") and path.endswith("/drafts") and m == "POST":
                        body = json.loads(r.request.post_data or "{}")
                        state["calls"].append(("draft", body))
                        state["drafts"].insert(0, draft(8, 2, body["body"], stage=body["stage"], action=body["action"]))
                        st, data = 200, {"draft": state["drafts"][0]}
                    elif path.startswith("/api/firm/issues/cases/") and m == "GET":
                        cid = int(path.rsplit("/", 1)[-1])
                        c = next(x for x in CASES if x["id"] == cid)
                        rep = {"forge": "forge.example", "user_id": c["reporter_id"], "login": c["reporter_login"], "trusted": c["reporter_trusted"], "alone": False,
                               "note": "", "first_seen": NOW - 90 * H, "last_seen": NOW - H, "ledger": {"issue_opened": 1, "comment": 2}}
                        extra = {}
                        if cid == 2:
                            extra = {"analysis": ANALYSIS, "proofs": [FAILED_PROOF], "proof": None, "analysis_mode": "trusted",
                                     "footers": {"human": FOOTER, "alone": FOOTER}}
                            c = dict(c, fix_path="src/cart.py", fix_pattern="total = sum(items)", proof_id=None, final_at=None)
                        st, data = 200, {"case": c, "reporter": rep, "tasks": [], "drafts": state["drafts"] if cid == 2 else [], "ledger": LEDGER, **extra,
                                         "may_act_alone": {s: False for s in ["analysis", "task", "build", "release", "reply", "close"]}}
                    elif path.startswith("/api/firm/issues/drafts/") and path.endswith("/decide") and m == "POST":
                        body = json.loads(r.request.post_data or "{}")
                        state["calls"].append(("decide", body))
                        state["drafts"][-1]["state"] = "posted" if body.get("approve") else "rejected"
                        st, data = 200, {"draft": state["drafts"][-1]}
                    elif path == "/api/firm/issues/reporters":
                        st, data = 200, {"reporters": REPORTERS}
                    elif path == "/api/firm/issues/ledger":
                        st, data = 200, {"ledger": LEDGER}
                    elif path.startswith("/api/firm/issues/reporters/") and m == "PUT":
                        state["calls"].append(("reporter", json.loads(r.request.post_data or "{}")))
                        st, data = 200, {"reporter": REPORTERS[1]}
                    elif path == "/api/firm":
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
                    for bad in ("Failed to fetch", "HTTP ", "undefined", "NaN", "[object", '{"', "issues.tab", "issues.kind", "issues.due", "issues.stage", "issues.rep", "confirm.", "firm.", "err.",
                                "pr_with_code", "issue_opened", "trusted_alone", "demo-shop"):
                        if re.search(r"(?<![A-Za-z])" + re.escape(bad), txt):
                            problems.append("%s %d %s: raw text %r" % (name, b, farbe, bad))
                    if p.evaluate("document.documentElement.scrollWidth > document.documentElement.clientWidth"):
                        problems.append("%s %d %s: horizontal scroll" % (name, b, farbe))
                    if b <= 500:
                        small = p.evaluate("""() => [...document.querySelectorAll('main a.btn, main button.btn, main input[type=checkbox]:not([hidden]), main .isswitch, main select')]
                          .filter(e => e.offsetParent !== null).map(e => { const r = e.closest('label') ? e.closest('label').getBoundingClientRect() : e.getBoundingClientRect();
                            return [e.textContent.trim().slice(0, 24) || e.tagName, Math.round(r.height)] }).filter(x => x[1] < 44)""")
                        if small:
                            problems.append("%s %d %s: tap targets under 44 px %r" % (name, b, farbe, small))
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

                # 1. the list
                p.goto(root + "/#/issues")
                p.wait_for_selector("[data-case]")
                if p.locator("[data-case]").count() != len(CASES):
                    problems.append("list %d %s: expected %d cards" % (b, farbe, len(CASES)))
                if p.locator("[data-light=red]").count() != 1:
                    problems.append("list %d %s: exactly one overdue light expected" % (b, farbe))
                if p.locator("[data-case] b").count():
                    problems.append("list %d %s: issue text rendered as markup" % (b, farbe))
                if "<b>" not in p.inner_text("body"):
                    problems.append("list %d %s: the markup of the title must be visible as plain text" % (b, farbe))
                rows_flush("[data-case]", "list")
                shot("01-list")

                # 2. German
                p.evaluate("localStorage.setItem('aiw_lang','de')")
                p.reload()
                p.wait_for_selector("[data-case]")
                if "Braucht einen Menschen" not in p.inner_text("body"):
                    problems.append("list %d %s: German text missing" % (b, farbe))
                shot("02-list-de")
                p.evaluate("localStorage.setItem('aiw_lang','en')")
                p.reload()
                p.wait_for_selector("[data-case]")

                # 3. one case: stages, analysis, drafts, editor
                p.goto(root + "/#/issues/case/2")
                p.wait_for_selector("[data-draft]")
                p.locator("[data-testid=draft-text]").fill("The dark theme ships with the next release.")
                p.wait_for_selector("[data-testid=draft-preview]")
                if "Prepared with AI assistance" not in p.inner_text("[data-testid=draft-preview]"):
                    problems.append("case %d %s: the preview lacks the footer" % (b, farbe))
                for sel in ("[data-section=analysis] [data-action=analyse]", "[data-section=analysis] [data-action=task-from-analysis]",
                            "[data-section=proof] [data-action=check-proof]", "[data-section=proof] [data-proof=failed]"):
                    if p.locator(sel).count() == 0:
                        problems.append("case %d %s: missing %s" % (b, farbe, sel))
                shot("03-case")
                p.locator("[data-section=editor] [data-kind=final]").click()
                p.locator("[data-action=save]").click()
                p.wait_for_selector("[data-draft][data-kind=final]")
                if state["calls"][-1] != ("draft", {"stage": "reply", "body": "The dark theme ships with the next release.", "action": "comment"}):
                    problems.append("case %d %s: wrong draft request %r" % (b, farbe, state["calls"][-1]))
                p.locator("[data-draft='7'] [data-action=approve]").click()
                p.wait_for_selector("[data-draft='7'][data-state=posted], [data-draft][data-state=posted]", timeout=8000)
                if ("decide", {"approve": True}) not in state["calls"]:
                    problems.append("case %d %s: approving sent no decision" % (b, farbe))
                shot("04-case-after")

                # 4. a case with an odd reason
                p.goto(root + "/#/issues/case/3")
                p.wait_for_selector("[data-odd=security]")
                shot("05-case-odd")

                # 5. reporters with the book opened
                p.goto(root + "/#/issues/reporters")
                p.wait_for_selector("[data-reporter-id]")
                p.locator("[data-reporter-id='101'] [data-action=ledger]").click()
                p.wait_for_selector("[data-section=ledger] li")
                rows_flush("[data-reporter-id]", "reporters")
                shot("06-reporters")
                # letting a reporter run alone asks first; nothing is sent before the answer
                p.locator("[data-reporter-id='101'] .isswitch input").nth(1).click()
                p.wait_for_selector("[data-section=ask-alone]")
                if any(c[0] == "reporter" for c in state["calls"]):
                    problems.append("reporters %d %s: the switch was sent before the question was answered" % (b, farbe))
                shot("06b-ask-alone")
                p.locator("[data-confirm=alone]").click()
                p.wait_for_timeout(300)
                if ("reporter", {"alone": True}) not in state["calls"]:
                    problems.append("reporters %d %s: running alone was not sent after the answer" % (b, farbe))
                p.locator("[data-reporter-id='103'] input[type=checkbox]").first.click()
                p.wait_for_timeout(300)
                if not any(c[0] == "reporter" and c[1].get("trusted") for c in state["calls"]):
                    problems.append("reporters %d %s: trusting a reporter sent nothing" % (b, farbe))

                # 6. repos and the token form
                p.goto(root + "/#/issues/repos")
                p.wait_for_selector("[data-repo]")
                rows_flush("[data-repo]", "repos")
                shot("07-repos")

                # 7. a member sees only the notice
                state["role"] = "member"
                p.goto(root + "/#/issues")
                p.reload()
                p.wait_for_selector("[data-view=issues]", timeout=90000)
                if p.locator("[data-case]").count():
                    problems.append("member %d %s: cases visible" % (b, farbe))
                shot("08-member")
                cx.close()
                br.close()
    srv.shutdown()
    data = layout_check.report(findings, [], widths, ["light" if s == "hell" else "dark" for s in schemes],
                               sorted(browsers), "issue watch (fixture)")
    layout_check.write(data, a.out)
    print(data["line"])
    print("PROBLEMS:", problems or "none")
    return 1 if problems or data["open"] else 0


if __name__ == "__main__":
    sys.exit(main())
