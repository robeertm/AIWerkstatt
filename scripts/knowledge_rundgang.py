"""Walk-through of the knowledge view #/knowledge (fixture + intercepted API answers, no backend).

Scenes: the list (tree by kind), the search with marked hits, one document (headings, lists, table, code, a wiki link, backlinks,
and hostile markdown: raw HTML, a javascript link, an image), the editor (front matter form, preview, save sends the whole text with
the revision), the history with the diff against the current text and restore, the index, a new document, the German list, and the
same area as a member (reads, no edit buttons) and as a guest (a short note, no data call). Every scene is photographed and
measured with scripts/layout_check.py. Extra assertions: no javascript link and no script element in a document, raw HTML shown as
text, tap targets of at least 44 px on the phone, no sideways scroll, no raw keys. Exit 1 on a failed assertion, raw text or open
layout findings.
Run (after `cd frontend && npm run build`):
  python3 scripts/knowledge_rundgang.py --out OUT [--breiten 390,1512] [--farben hell,dunkel] [--engine webkit|chromium] [--dist DIR]
"""
import argparse
import copy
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

NOW = time.time()
H = 3600


def iso(ago_h):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(NOW - ago_h * H))


DARK = """---
name: dark-mode
description: Users want both themes and the choice is remembered
metadata:
  type: feedback
---

# Dark mode

Users asked for **both** themes. See [[release-rules]] and the [handover](../handover/2026-12-01.md).

## What to do

- Keep the choice in the browser
- Follow the system theme until a choice is made
- Check `prefers-color-scheme` first

| Theme | Default |
| --- | --- |
| Dark | at night |
| Light | by day, and a very long cell that has to stay inside its table without breaking the page layout on the phone |

```
body { color-scheme: light dark; }
```

> Remember: contrast first.

Hostile on purpose: <script>alert(1)</script> and <img src=x onerror=alert(1)> and [click me](javascript:alert(1)) and
![tracking](https://example.org/pixel.png). A [real link](https://example.org/docs).
"""
V1 = DARK.replace("**both** themes", "a dark theme").replace("- Check `prefers-color-scheme` first\n", "")
DOCS = {
    "memory/dark-mode.md": {"kind": "memory", "type": "feedback", "title": "Dark mode", "description": "Users want both themes and the choice is remembered", "ago": 3, "by": "demo", "texts": {1: V1, 2: DARK}},
    "memory/release-habits.md": {"kind": "memory", "type": "project", "title": "Release habits", "description": "Every release goes through the gate first", "ago": 30, "by": "demo", "texts": {1: "# Release habits\n\nGate first.\n"}},
    "lessons/release-rules.md": {"kind": "lesson", "type": "feedback", "title": "Release rules", "description": "Never publish an unchecked version", "ago": 50, "by": "demo", "texts": {1: "# Release rules\n\nRule, why, how to apply. Back to [dark mode](../memory/dark-mode.md).\n"}},
    "handover/2026-12-01.md": {"kind": "handover", "type": "", "title": "Handover 2026-12-01", "description": "What was open at the end of the day", "ago": 70, "by": "outside", "texts": {1: "# Handover 2026-12-01\n\nOpen: the dark mode entry.\n"}},
    "projects/shop.md": {"kind": "project", "type": "project", "title": "Shop", "description": "Master document of the shop project", "ago": 90, "by": "demo", "texts": {1: "# Shop\n\nThe master document.\n"}},
    "notes/reports/2026-12-02.md": {"kind": "note", "type": "report", "title": "Night report 2026-12-02", "description": "Night report", "ago": 120, "by": "night report", "texts": {1: "# Night report\n\nAll calm.\n"}},
}
ORIG = copy.deepcopy(DOCS)
KINDS = [("memory", "memory"), ("lesson", "lessons"), ("handover", "handover"), ("project", "projects"), ("note", "notes")]


def row(path, d):
    t = d["texts"][max(d["texts"])]
    return {"path": path, "kind": d["kind"], "name": path.rsplit("/", 1)[-1][:-3], "title": d["title"], "description": d["description"], "type": d["type"],
            "rev": max(d["texts"]), "size": len(t.encode()), "updated": iso(d["ago"]), "updated_by": d["by"], "washed": []}


def counts():
    return {k: sum(1 for d in DOCS.values() if d["kind"] == k) for k, _ in KINDS}


def listing():
    return {"docs": [row(p, d) for p, d in DOCS.items()], "total": len(DOCS), "counts": counts(), "kinds": [{"kind": k, "folder": f} for k, f in KINDS],
            "summary": {"counts": counts(), "total": len(DOCS), "fts": True, "adopted": [], "index_lines": 150}}


def index_text(kind=None):
    rows = [(p, d) for p, d in DOCS.items() if not kind or d["kind"] == kind]
    head = "<!-- Written automatically by the knowledge store. Edits here are overwritten. -->\n# Knowledge index\n\n%d documents, newest first.\n\n" % len(rows)
    return head + "\n".join("- [%s](%s) - %s (%s)" % (d["title"], p if not kind else p.split("/", 1)[1], d["description"], d["type"] or d["kind"]) for p, d in rows) + "\n"


def doc_view(path):
    d = DOCS[path]
    r = row(path, d)
    links = [{"style": "wiki", "target": "release-rules", "path": "lessons/release-rules.md", "title": "Release rules", "found": True}] if path == "memory/dark-mode.md" else []
    back = [{"path": "lessons/release-rules.md", "title": "Release rules", "kind": "lesson"}] if path == "memory/dark-mode.md" else []
    r.update(content=d["texts"][max(d["texts"])], sha256="x" * 64, editable=True, links=links, backlinks=back)
    return r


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
    features = [{"key": k, "title": k, "purpose": "", "label_key": "firm.feature." + k, "env": "X", "enabled": True} for k in ("knowledge", "flow", "book")]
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
                DOCS.clear()
                DOCS.update(copy.deepcopy(ORIG))   # every context starts from the same documents
                state = {"role": "admin", "calls": [], "reads": 0, "dialogs": 0}

                def route(r):
                    url = r.request.url
                    path = url.split(root)[-1].split("?")[0]
                    q = dict(x.split("=", 1) for x in url.split("?", 1)[1].split("&")) if "?" in url else {}
                    from urllib.parse import unquote
                    q = {k: unquote(v) for k, v in q.items()}
                    m = r.request.method
                    st, data = 200, {}
                    if path == "/api/me":
                        st, data = 200, {"logged_in": True, "user": {"name": "demo", "role": state["role"], "emoji": "🙂"},
                                         "firm": {"on": True, "env": "AIWERKSTATT_FIRM", "features": features}}
                    elif path.startswith("/api/firm/knowledge"):
                        state["reads"] += 1
                        sub = path[len("/api/firm/knowledge"):]
                        if state["role"] == "guest":
                            st, data = 403, {"error": "Not allowed for guests."}
                        elif sub == "" and m == "GET":
                            st, data = 200, listing()
                        elif sub == "/search":
                            w = q.get("q", "").lower()
                            res = []
                            for p, d in DOCS.items():
                                if w and (w in d["title"].lower() or w in d["description"].lower() or w in d["texts"][max(d["texts"])].lower()):
                                    rr = row(p, d)
                                    rr["snippet"] = "…users asked for both **%s** themes and the choice is kept" % q.get("q", "")
                                    res.append(rr)
                            st, data = 200, {"results": res}
                        elif sub == "/doc" and m == "GET":
                            st, data = (200, doc_view(q["path"])) if q.get("path") in DOCS else (404, {"error": "No document."})
                        elif sub == "/index":
                            kind = q.get("kind")
                            st, data = 200, {"path": ("%s/INDEX.md" % dict(KINDS)[kind]) if kind else "INDEX.md", "kind": kind or None, "content": index_text(kind)}
                        elif sub == "/revisions":
                            d = DOCS[q["path"]]
                            if q.get("rev"):
                                st, data = 200, {"path": q["path"], "rev": int(q["rev"]), "sha256": "y" * 64, "washed": [], "content": d["texts"][int(q["rev"])]}
                            else:
                                st, data = 200, {"path": q["path"], "revisions": [{"rev": n, "at": iso(d["ago"] + (max(d["texts"]) - n) * 5), "by": "demo" if n > 1 else "outside",
                                                                                  "sha256": "z" * 64, "size": len(t.encode()), "kept": True} for n, t in sorted(d["texts"].items())]}
                        elif sub == "/doc" and m == "PUT":
                            body = json.loads(r.request.post_data or "{}")
                            state["calls"].append(("save", body))
                            DOCS.setdefault(body["path"], {"kind": "note", "type": "", "title": "New", "description": "", "ago": 0, "by": "demo", "texts": {}})
                            d = DOCS[body["path"]]
                            d["texts"][max(d["texts"], default=0) + 1] = body["content"]
                            st, data = 200, doc_view(body["path"])
                        elif sub == "/restore" and m == "POST":
                            body = json.loads(r.request.post_data or "{}")
                            state["calls"].append(("restore", body))
                            d = DOCS[body["path"]]
                            d["texts"][max(d["texts"]) + 1] = d["texts"][body["rev"]]
                            st, data = 200, doc_view(body["path"])
                        else:
                            st, data = 404, {"error": "nope"}
                    elif path == "/api/firm":
                        st, data = 404, {"error": "nope"}
                    else:
                        st, data = base.answers([base.PROJ])(path)
                    r.fulfill(status=st, content_type="application/json", body=json.dumps(data))

                p = cx.new_page()
                p.route("**/api/**", route)
                p.on("dialog", lambda dlg: (state.__setitem__("dialogs", state["dialogs"] + 1), dlg.dismiss()))

                def shot(name):
                    p.wait_for_timeout(700)
                    p.evaluate("document.getAnimations().forEach(x => { try { if (x.effect && x.effect.getTiming().iterations !== Infinity) x.finish() } catch (e) {} })")
                    p.wait_for_timeout(100)
                    p.screenshot(path=os.path.join(a.out, "%s-%d-%s.png" % (name, b, farbe)), full_page=True)
                    txt = p.inner_text("body")
                    for bad in ("Failed to fetch", "HTTP ", "undefined", "NaN", "[object", '{"', "knowledge.", "confirm.", "firm.", "err.", "nav."):
                        if re.search(r"(?<![A-Za-z])" + re.escape(bad), txt):
                            problems.append("%s %d %s: raw text %r" % (name, b, farbe, bad))
                    if p.evaluate("document.documentElement.scrollWidth > document.documentElement.clientWidth"):
                        problems.append("%s %d %s: horizontal scroll" % (name, b, farbe))
                    if b <= 500:
                        small = p.evaluate("""() => [...document.querySelectorAll('main a.btn, main button.btn, main .rp-entry, main .flowfilter, main .kn-grouphead, main .kn-rev, main input.input')]
                          .filter(e => e.offsetParent !== null).map(e => [e.textContent.trim().slice(0, 24) || e.tagName, Math.round(e.getBoundingClientRect().height)]).filter(x => x[1] < 44)""")
                        if small:
                            problems.append("%s %d %s: tap targets under 44 px %r" % (name, b, farbe, small))
                    for f in layout_check.measure(p, b, eng_name, farbe):
                        f["element"] = "%s: %s" % (name, f.get("element", ""))
                        findings.append(f)

                # 1. the list: tree by kind (the phone shows the list alone)
                p.goto(root + "/#/knowledge")
                p.wait_for_selector("[data-testid=knowledge-list] .rp-entry")
                if p.locator(".kn-group").count() != 5:
                    problems.append("list %d %s: expected five kind groups" % (b, farbe))
                if p.locator(".kn-entry").count() != len(DOCS):
                    problems.append("list %d %s: expected %d entries" % (b, farbe, len(DOCS)))
                if b <= 999 and p.locator(".kn-hint").is_visible():
                    problems.append("list %d %s: the hint card must not show beside nothing on the phone" % (b, farbe))
                shot("01-list")

                # 2. search
                p.locator("[data-testid=knowledge-search]").fill("dark")
                p.wait_for_selector(".kn-esnip mark")
                if p.locator(".kn-entry").count() < 1:
                    problems.append("search %d %s: no hit" % (b, farbe))
                shot("02-search")
                p.locator("[data-testid=knowledge-search]").fill("zzzz")
                p.wait_for_selector("[data-testid=knowledge-nohits]")
                p.locator("[data-testid=knowledge-search]").fill("")

                # 3. one document, with hostile markdown
                p.goto(root + "/#/knowledge/doc/memory/dark-mode.md")
                p.wait_for_selector("[data-testid=knowledge-md]")
                if p.locator("[data-testid=knowledge-md] script, [data-testid=knowledge-md] img").count():
                    problems.append("doc %d %s: markup or image from the text was rendered" % (b, farbe))
                if p.locator("main a[href^='javascript' i]").count():
                    problems.append("doc %d %s: a javascript link survived" % (b, farbe))
                md = p.inner_text("[data-testid=knowledge-md]")
                if "<script>alert(1)</script>" not in md or "click me" not in md or "tracking" not in md:
                    problems.append("doc %d %s: hostile text must be visible as text" % (b, farbe))
                if p.locator("[data-testid=knowledge-md] a[data-link=wiki]").count() != 1 or p.locator("[data-testid=knowledge-md] a[data-link=doc]").count() != 1:
                    problems.append("doc %d %s: wiki and relative document links expected" % (b, farbe))
                if p.locator("[data-section=backlinks] a").count() != 1:
                    problems.append("doc %d %s: one backlink expected" % (b, farbe))
                if not p.locator("[data-action=edit]").count():
                    problems.append("doc %d %s: admin needs the edit button" % (b, farbe))
                shot("03-doc")
                p.locator("[data-testid=knowledge-md] a[data-link=doc]").click()
                p.wait_for_selector("[data-testid=knowledge-md]")
                if "handover" not in p.url:
                    problems.append("doc %d %s: the relative link did not open the document" % (b, farbe))

                # 4. editor: front matter as a form, preview, save
                p.goto(root + "/#/knowledge/edit/memory/dark-mode.md")
                p.wait_for_selector("[data-testid=kn-desc]")
                if p.locator("[data-testid=kn-name]").input_value() != "dark-mode" or p.locator("[data-testid=kn-type]").input_value() != "feedback":
                    problems.append("edit %d %s: the front matter fields are not filled" % (b, farbe))
                p.locator("[data-testid=kn-desc]").fill("Both themes, remembered")
                shot("04-edit")
                p.locator("[data-mode=preview]").click()
                p.wait_for_selector("[data-testid=kn-preview] h3")
                shot("05-edit-preview")
                p.locator("[data-mode=write]").click()
                p.locator("[data-action=save]").click()
                p.wait_for_selector("[data-testid=knowledge-md]")
                last = state["calls"][-1] if state["calls"] else None
                if not last or last[0] != "save" or last[1]["base_rev"] != 2 or "description: Both themes, remembered" not in last[1]["content"] or "type: feedback" not in last[1]["content"] or "Hostile on purpose" not in last[1]["content"]:
                    problems.append("edit %d %s: wrong save request %r" % (b, farbe, str(last)[:200]))

                # 5. history: pick a revision, diff against the current text, restore
                p.goto(root + "/#/knowledge/history/memory/dark-mode.md")
                p.wait_for_selector("[data-testid=knowledge-revs] [data-rev]")
                p.locator("[data-rev='1']").click()
                p.wait_for_selector("[data-testid=knowledge-diff]")
                if not p.locator(".kn-dl.add").count() or not p.locator(".kn-dl.del").count():
                    problems.append("history %d %s: the diff shows no added and removed lines" % (b, farbe))
                shot("06-history")
                p.locator("[data-against=previous]").click()
                p.wait_for_timeout(300)
                p.locator("[data-action=restore]").click()
                p.wait_for_selector("[role=status]")
                if not any(c[0] == "restore" and c[1]["rev"] == 1 for c in state["calls"]):
                    problems.append("history %d %s: restore sent nothing" % (b, farbe))

                # 6. index
                p.goto(root + "/#/knowledge/index")
                p.wait_for_selector("[data-page=index] .kn-md li")
                if p.locator("[data-page=index] .kn-md a[data-link=doc]").count() != len(DOCS):
                    problems.append("index %d %s: every document must be a link" % (b, farbe))
                shot("07-index")

                # 7. a new document
                p.goto(root + "/#/knowledge/new/lesson")
                p.wait_for_selector("[data-testid=kn-name]")
                p.locator("[data-testid=kn-name]").fill("Über Regeln")
                p.locator("[data-testid=kn-body]").fill("# Rule\n\nWhy and how.")
                shot("08-new")
                p.locator("[data-action=save]").click()
                p.wait_for_selector("[data-testid=knowledge-md]")
                if state["calls"][-1][1].get("path") != "lessons/Über-Regeln.md" or state["calls"][-1][1].get("base_rev") != 0:
                    problems.append("new %d %s: wrong create request %r" % (b, farbe, str(state["calls"][-1])[:200]))

                # 8. German
                p.evaluate("localStorage.setItem('aiw_lang','de')")
                p.goto(root + "/#/knowledge")
                p.reload()
                p.wait_for_selector("[data-testid=knowledge-list] .rp-entry")
                if "Gedächtnis" not in p.inner_text("body") or "Wissen" not in p.inner_text("body"):
                    problems.append("list %d %s: German text missing" % (b, farbe))
                shot("09-list-de")
                p.evaluate("localStorage.setItem('aiw_lang','en')")

                # 9. a member reads, no write buttons
                state["role"] = "member"
                p.goto(root + "/#/knowledge/doc/memory/dark-mode.md")
                p.reload()
                p.wait_for_selector("[data-testid=knowledge-md]", timeout=90000)
                if p.locator("[data-action=edit]").count() or p.locator("[data-link=new]").count():
                    problems.append("member %d %s: write buttons visible" % (b, farbe))
                shot("10-member")

                # 10. a guest sees only the note and loads nothing
                state["role"] = "guest"
                before = state["reads"]
                p.goto(root + "/#/knowledge")
                p.reload()
                p.wait_for_selector("[data-view=knowledge]", timeout=90000)
                if p.locator(".rp-entry").count() or state["reads"] != before:
                    problems.append("guest %d %s: data shown or loaded" % (b, farbe))
                shot("11-guest")
                cx.close()
                br.close()
    srv.shutdown()
    data = layout_check.report(findings, [], widths, ["light" if s == "hell" else "dark" for s in schemes],
                               sorted(browsers), "knowledge view (fixture)")
    layout_check.write(data, a.out)
    print(data["line"])
    print("PROBLEMS:", problems or "none")
    return 1 if problems or data["open"] else 0


if __name__ == "__main__":
    sys.exit(main())
