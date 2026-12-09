"""Walk-through of the project import (docs/project-import.md): fixture + intercepted API answers, no backend.

Scenes: the gallery with its two entry buttons; the dialog's three tabs (repository, folder with a found project that is
already imported, editor workspaces with a workspace group and recent folders); a tick-and-import walk for folders; a
repository import with a token (the token goes in the request body only and the field is empty afterwards); the German
dialog. Every scene is photographed and measured with scripts/layout_check.py; tap targets of the dialog must be at least
44 px on the phone; a member sees only the repository tab.
Run (after `cd frontend && npm run build`):
  python3 scripts/import_rundgang.py --out OUT [--breiten 390,1512] [--farben hell] [--engine webkit|chromium]
Exit 1 on a failed assertion, raw text or open layout findings.
"""
import argparse
import functools
import http.server
import json
import os
import re
import sys
import tarfile
import tempfile
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import layout_check  # noqa: E402

DIST = os.path.join(os.path.dirname(HERE), "frontend", "dist")
ADMIN = {"logged_in": True, "user": {"name": "demo", "role": "admin", "emoji": "🙂"}}
PROJ = {"id": "demo-app", "name": "Demo app", "emoji": "🧪", "descr": "fixture", "accent": "#7c6cf0", "provider": "demo",
        "model": "", "effort": "", "live_port": None, "live_url": None, "live_ready": True, "threads": 1}
POOL = {"max": 2, "busy": 0, "waiting": 0, "runs": [], "configurable": True,
        "test_runner": {"fresh": False, "stand": None, "load": None, "cores": None, "cpu_percent": None, "test_runs": None, "max_runs": None}}


class base:  # noqa: N801 - the fixtures of the page, named like the other walk-throughs
    ADMIN, PROJ, DIST = ADMIN, PROJ, DIST

    @staticmethod
    def answers(projects):
        def get(path):
            if path == "/api/me":
                return 200, ADMIN
            if path == "/api/health":
                return 200, {"ok": True, "version": "0.0.0", "providers": []}
            if path == "/api/projects":
                return 200, {"projects": projects, "me": "demo"}
            if path == "/api/pool":
                return 200, POOL
            if path == "/api/limit":
                return 200, {"active": False}
            if path == "/api/update":
                return 200, {"current": "0.0.0", "latest": None, "update_available": False, "url": ""}
            if path in ("/api/review/flow", "/api/quota"):
                return 404, {"error": "nope"}
            return 200, {}
        return get


class upd:  # noqa: N801
    @staticmethod
    def serve(dist):
        flat = not os.path.isdir(os.path.join(dist, "assets"))

        class H(http.server.SimpleHTTPRequestHandler):
            def translate_path(self, path):
                if flat and path.startswith("/assets/"):
                    path = "/" + path[len("/assets/"):]
                return super().translate_path(path)

            def log_message(self, *a, **k):
                pass
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(H, directory=dist))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        return srv

ENTRY = dict(root="mounted", git=False, readme=True, tests=False, test_hint="", descr="", duplicate=None)
FOLDER = [
    dict(ENTRY, path="web/shop", name="shop", stack=["Node.js"], git=True, tests=True, test_hint="npm test",
         descr="A tiny web shop with a cart and a checkout page."),
    dict(ENTRY, path="tools/word-counter", name="word-counter", stack=["Python"], git=True, tests=True,
         test_hint="pytest", descr="Counts words in text files and prints a summary table.",
         duplicate={"project_id": "wc", "project_name": "Word counter", "reason": "folder", "block": True}),
    dict(ENTRY, path="play/landing", name="landing", stack=["Static web"], readme=False,
         duplicate={"project_id": "landing", "project_name": "Landing", "reason": "name", "block": False}),
    dict(ENTRY, path="old/inventory", name="Old Inventory Export Tool for the finance team (final copy)",
         stack=["Go", "Docker"], descr=""),
]
WS = [{"label": "suite", "via": "workspace", "projects": [
    dict(FOLDER[0], via="workspace", workspace="suite", duplicate=None),
    dict(ENTRY, path="web/admin", name="admin", stack=["Node.js"], via="workspace", workspace="suite", descr="Admin pages for the shop.")]},
    {"label": "", "via": "recent", "projects": [dict(ENTRY, path="tools/notes", name="notes", stack=["Rust"], via="recent", workspace="", descr="A note keeper.")]}]
SOURCES = {"roots": [{"id": "mounted", "label": "mounted"}], "folder_hint": "/import", "github": True, "limit_mb": 500}
PROVIDERS = {"providers": [{"id": "demo", "label": "Demo", "models": [], "default_model": "", "efforts": [], "auth_modes": [],
                            "key_help_url": "", "key_help": "", "connected": True, "available": True}]}
DONE_PROJECT = dict(base.PROJ, id="shop", name="shop", emoji="🟩", descr="A tiny web shop with a cart and a checkout page.")
DONE = dict(project=DONE_PROJECT, stack=["Node.js"], readme=True, tests=True, test_hint="npm test", branch="aiwerkstatt", skipped_secrets=2)
RAW = ("Traceback", "undefined", "NaN", "[object", "import.", "gallery.")


def packed_dist():
    """A build packed as ``dist.tgz`` next to this script (supplement of the review runner), unpacked into a temp folder."""
    tgz = os.path.join(HERE, "dist.tgz")
    if not os.path.isfile(tgz):
        return ""
    out = tempfile.mkdtemp(prefix="aiw-dist-")
    with tarfile.open(tgz) as t:
        for m in t.getmembers():
            if not (m.isfile() or m.isdir()) or m.name.startswith("/") or ".." in m.name.split("/"):
                continue
            t.extract(m, out, filter="data") if hasattr(tarfile, "data_filter") else t.extract(m, out)
    return out if os.path.isfile(os.path.join(out, "index.html")) else ""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=os.environ.get("RUNDGANG_OUT"), required=not os.environ.get("RUNDGANG_OUT"))
    ap.add_argument("--dist", default="")
    ap.add_argument("--breiten", default="390,1512")
    ap.add_argument("--farben", default="hell")
    ap.add_argument("--engine", default="")
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    from playwright.sync_api import sync_playwright
    dist = a.dist or packed_dist() or base.DIST
    srv = upd.serve(dist)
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

                def page(role="admin", lang="en", sent=None, folder_result=None):
                    cx = br.new_context(**opts)
                    cx.add_init_script("localStorage.setItem('aiw_onboarded','1'); localStorage.setItem('aiw_lang','%s')" % lang)
                    p = cx.new_page()
                    p.set_default_navigation_timeout(90000)
                    get = base.answers([base.PROJ])

                    def route(r):
                        path = r.request.url.split(root)[-1].split("?")[0]
                        js = lambda st, body: r.fulfill(status=st, content_type="application/json", body=json.dumps(body))  # noqa: E731
                        if path == "/api/me":
                            me = json.loads(json.dumps(base.ADMIN))
                            me["user"]["role"] = role
                            return js(200, me)
                        if path == "/api/providers":
                            return js(200, PROVIDERS)
                        if path == "/api/import/sources":
                            return js(200, SOURCES)
                        if path == "/api/import/scan":
                            return js(200, {"projects": FOLDER})
                        if path == "/api/import/workspaces":
                            return js(200, {"groups": WS})
                        if path in ("/api/import/repo", "/api/import/folders") and r.request.method == "POST":
                            body = json.loads(r.request.post_data or "{}")
                            if sent is not None:
                                sent.append((path, body))
                            if path.endswith("repo"):
                                return js(201, DONE)
                            return js(201, {"results": folder_result or [dict(root="mounted", path="web/shop", ok=True, **DONE)]})
                        st, data = get(path)
                        r.fulfill(status=st, content_type="application/json", body=json.dumps(data))
                    p.route("**/api/**", route)
                    return p

                def shot(p, name):
                    p.wait_for_timeout(1000)
                    p.screenshot(path=os.path.join(a.out, "%s-%d-%s.png" % (name, b, farbe)))
                    txt = p.inner_text("body")
                    for bad in RAW:
                        if bad in txt:
                            problems.append("%s %d %s: raw text %r" % (name, b, farbe, bad))
                    if re.search(r"\bimport\.[a-z][A-Za-z.]+", txt):
                        problems.append("%s %d %s: raw catalog key" % (name, b, farbe))
                    for f in layout_check.measure(p, b, eng, farbe):
                        f["element"] = "%s: %s" % (name, f.get("element", ""))
                        findings.append(f)
                    # the dialog never scrolls sideways, and its tap targets are big enough on a phone
                    if p.evaluate("(() => { const m = document.querySelector('[data-testid=import-dialog]'); return !!m && m.scrollWidth > m.clientWidth + 1 })()"):
                        problems.append("%s %d %s: the dialog scrolls sideways" % (name, b, farbe))
                    if b <= 500:
                        small = p.evaluate("""() => [...document.querySelectorAll('[data-testid=import-dialog] button, [data-testid=import-dialog] .imp-row, [data-testid=import-dialog] .imp-check, [data-testid=import-dialog] input:not([type=checkbox]), [data-testid=import-dialog] select')]
                            .filter(e => e.offsetParent !== null).map(e => ({t: (e.innerText || e.placeholder || '').slice(0, 24), h: Math.round(e.getBoundingClientRect().height)})).filter(x => x.h < 44)""")
                        if small:
                            problems.append("%s %d %s: tap targets under 44 px: %s" % (name, b, farbe, small))

                def opened(p, role="admin"):
                    p.goto(root + "/", wait_until="domcontentloaded")
                    p.wait_for_selector("[data-testid=import-open]")
                    p.click("[data-testid=import-open]")
                    p.wait_for_selector("[data-testid=import-dialog]")

                # 1. gallery: two entry buttons side by side (wide) or stacked (phone), the same width in a row
                p = page(); p.goto(root + "/", wait_until="domcontentloaded"); p.wait_for_selector("[data-testid=import-open]")
                bx = p.evaluate("[...document.querySelectorAll('.newrow .btn')].map(e => { const r = e.getBoundingClientRect(); return [Math.round(r.left), Math.round(r.right), Math.round(r.top), Math.round(r.bottom)] })")
                if len(bx) != 2 or (b > 420 and (abs(bx[0][3] - bx[1][3]) > 1 or abs(bx[0][2] - bx[1][2]) > 1)):
                    problems.append("gallery %d %s: the two buttons are not level: %s" % (b, farbe, bx))
                if b <= 420 and len(bx) == 2 and (abs(bx[0][0] - bx[1][0]) > 1 or abs(bx[0][1] - bx[1][1]) > 1):
                    problems.append("gallery %d %s: the stacked buttons differ in width: %s" % (b, farbe, bx))
                shot(p, "01-gallery"); p.context.close()

                # 2. repository tab, then the import with a token
                sent = []
                p = page(sent=sent); opened(p); shot(p, "02-repo")
                p.fill("input[type=url]", "github.com/owner/shop"); p.fill("input[type=password]", "TEST-VALUE-1")
                p.locator("[data-testid=import-dialog] .btn.primary >> nth=-1").click()
                p.wait_for_selector("text=1 project imported"); shot(p, "03-repo-done")
                if not sent or sent[0][0] != "/api/import/repo" or sent[0][1].get("token") != "TEST-VALUE-1" or "shop" not in sent[0][1]["url"]:
                    problems.append("repo %d %s: wrong request %s" % (b, farbe, sent))
                if "TEST-VALUE-1" in p.content():
                    problems.append("repo %d %s: the token is still on the page" % (b, farbe))
                if not p.locator("text=aiwerkstatt").count() or not p.locator("text=npm test").count():
                    problems.append("repo %d %s: result lacks branch or test hint" % (b, farbe))
                p.context.close()

                # 3. folder tab: a blocked duplicate cannot be ticked; tick two, import
                sent = []
                p = page(sent=sent); opened(p); p.click("role=tab >> nth=1"); p.wait_for_selector(".imp-row")
                shot(p, "04-folder")
                boxes = p.locator(".imp-row input[type=checkbox]")
                if not boxes.nth(1).is_disabled():
                    problems.append("folder %d %s: the duplicate is not blocked" % (b, farbe))
                if p.locator("[data-testid=import-dialog] .btn.primary >> nth=-1").is_enabled():
                    problems.append("folder %d %s: import is enabled with nothing ticked" % (b, farbe))
                p.locator(".imp-row").nth(0).click(); p.locator(".imp-row").nth(2).click()
                shot(p, "05-folder-ticked")
                p.locator("[data-testid=import-dialog] .btn.primary >> nth=-1").click()
                p.wait_for_selector("text=imported"); shot(p, "06-folder-done")
                if not sent or [i["path"] for i in sent[0][1]["items"]] != ["web/shop", "play/landing"]:
                    problems.append("folder %d %s: wrong request %s" % (b, farbe, sent))
                p.context.close()

                # 4. editor workspaces
                p = page(); opened(p); p.click("role=tab >> nth=2"); p.wait_for_selector(".imp-group")
                if p.locator("role=tab >> nth=2").get_attribute("aria-selected") != "true":
                    problems.append("workspace %d %s: the third tab is not selected" % (b, farbe))
                if p.locator(".imp-group").count() != 2:
                    problems.append("workspace %d %s: groups: %d" % (b, farbe, p.locator(".imp-group").count()))
                shot(p, "07-workspaces"); p.context.close()

                # 5. a member only gets the repository tab (no scanning of host folders)
                p = page(role="member"); opened(p)
                if p.locator("role=tab").count():
                    problems.append("member %d %s: tabs shown" % (b, farbe))
                if p.locator("text=Use the connected GitHub").count():
                    problems.append("member %d %s: GitHub account option shown" % (b, farbe))
                p.context.close()

                # 6. one failed folder among the results is shown in words
                bad = [dict(root="mounted", path="web/shop", ok=True, **DONE),
                       dict(root="mounted", path="x/y", ok=False, error="This project is too big to import (more than 500 MB or 20000 files).", status=400)]
                p = page(folder_result=bad); opened(p); p.click("role=tab >> nth=1"); p.wait_for_selector(".imp-row")
                p.locator(".imp-row").nth(0).click(); p.locator("[data-testid=import-dialog] .btn.primary >> nth=-1").click()
                p.wait_for_selector("text=too big"); shot(p, "08-partial"); p.context.close()

                # 7. German
                p = page(lang="de"); opened(p); p.click("role=tab >> nth=1"); p.wait_for_selector(".imp-row")
                if "Projekt importieren" not in p.inner_text("[data-testid=import-dialog]"):
                    problems.append("de %d %s: dialog not German" % (b, farbe))
                shot(p, "09-de-folder"); p.context.close()
                br.close()
    open_, _excepted = layout_check.split(findings, [])
    for f in open_:
        problems.append("layout: %s" % json.dumps(f)[:200])
    print("LAYOUT: %d findings, %d problems" % (len(findings), len(problems)))
    for pr in problems:
        print("PROBLEM:", pr)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
