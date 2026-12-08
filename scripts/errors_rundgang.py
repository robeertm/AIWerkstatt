"""Walk-through of the plain-language error and empty states (fixture + intercepted API answers).

Serves frontend/dist statically and answers /api/* from fixtures, so no backend is needed.
Run (after `cd frontend && npm run build`):
  python3 scripts/errors_rundgang.py --out OUT [--breiten 390,1512] [--farben hell,dunkel]
Optional: put a shared walk-through library (layout checker) on PYTHONPATH; otherwise plain screenshots.
"""
import argparse, functools, http.server, json, os, sys, threading

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import demo_world  # noqa: E402  (one demo world for all pictures)
DIST = os.path.join(ROOT, "frontend", "dist")
ADMIN = {"logged_in": True, "user": {"name": "demo", "role": "admin", "emoji": "🙂"}}
PROJ = {"id": "demo-app", "name": "Demo app", "emoji": "🧪", "descr": "fixture", "accent": "#7c6cf0", "provider": "demo", "model": "", "effort": "",
        "live_port": None, "live_url": None, "live_ready": True, "threads": 1}
THREAD = {"id": 1, "title": "Build the page", "status": "failed", "session": None, "project_id": "demo-app", "live_port": None,
          "live_url": None, "live_ready": True,
          "timeline": [{"id": "a", "type": "user", "author": "demo", "text": "Build a page", "created_at": "2026-11-30T10:00:00"},
                       {"id": "b", "type": "failed", "author": "agent", "created_at": "2026-11-30T10:01:00",
                        "text": '{"type":"error","status":401,"error":{"message":"invalid x-api-key sk-' + 'ant-abcdefghijklmnop"}}'}]}
POOL = {"max": 2, "busy": 0, "waiting": 0, "runs": [], "configurable": True,
        "test_runner": {"fresh": False, "stand": None, "load": None, "cores": None, "cpu_percent": None, "test_runs": None, "max_runs": None}}


def answers(projects, publish_error=None):
    def get(path):
        if path == "/api/me": return 200, ADMIN
        if path == "/api/health": return 200, {"ok": True, "version": demo_world.VERSION, "providers": []}
        if path == "/api/projects": return 200, {"projects": projects, "me": "demo"}
        if path == "/api/projects/demo-app": return 200, {"project": PROJ, "threads": [{"id": 1, "title": "Build the page", "status": "failed", "snippet": "", "created_at": "2026-11-30T10:00:00"}], "publish": {}}
        if path == "/api/threads/1": return 200, THREAD
        if path == "/api/github": return 200, {"connected": True, "login": "someone"}
        if path == "/api/pool": return 200, POOL
        if path == "/api/limit": return 200, {"active": False}
        if path == "/api/update": return 200, {"current": demo_world.VERSION, "latest": None, "update_available": False, "url": ""}
        if path == "/api/providers": return 200, {"providers": []}
        if path.startswith(("/api/usage", "/api/planlimit", "/api/model-usage")): return 200, {}
        if path.endswith("/activity"): return 200, {"activity": []}
        if path.endswith("/vault"): return 200, {"available": False, "files": []}
        if path == "/api/model-usage": return 200, {"available": False, "total": 0, "auto_total": 0, "rows": []}
        if path == "/api/review/flow": return 404, {"error": "nope"}
        if path == "/api/quota": return 404, {"error": "nope"}
        return 200, {}
    return get


def serve():
    """Serve the built UI: frontend/dist, or (copied flat into a walk-through stage) index.html + assets side by side."""
    here = os.path.dirname(os.path.abspath(__file__))
    dist = next((d for d in (DIST, os.environ.get("RUNDGANG_BEILAGE"), here) if d and os.path.isfile(os.path.join(d, "index.html"))), DIST)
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


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=os.environ.get("RUNDGANG_OUT"), required=not os.environ.get("RUNDGANG_OUT"))
    ap.add_argument("--breiten", default="390,1512")
    ap.add_argument("--farben", default="hell,dunkel")
    ap.add_argument("--engine", default="", help="force webkit|chromium for all widths (default: webkit at phone width)")
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    from playwright.sync_api import sync_playwright
    srv = serve(); base = "http://127.0.0.1:%d" % srv.server_address[1]
    problems = []
    with sync_playwright() as pw:
        for farbe in a.farben.split(","):
            for b in [int(x) for x in a.breiten.split(",")]:
                eng = getattr(pw, a.engine) if a.engine else (pw.webkit if b <= 500 else pw.chromium)
                br = eng.launch()
                opts = dict(viewport={"width": b, "height": 844 if b <= 500 else 900}, color_scheme="dark" if farbe == "dunkel" else "light", reduced_motion="reduce")
                if b <= 500: opts.update(is_mobile=True, has_touch=True, device_scale_factor=2)
                cx = br.new_context(**opts)
                cx.add_init_script("localStorage.setItem('aiw_onboarded','1')")

                def page(projects, post=None, offline=False):
                    p = cx.new_page(); get = answers(projects)

                    def route(r):
                        req = r.request; path = req.url.split(base)[-1].split("?")[0]
                        if offline: return r.abort("connectionrefused")
                        if req.method == "POST" and post and path in post:
                            st, body = post[path]; return r.fulfill(status=st, content_type="application/json", body=json.dumps(body))
                        st, body = get(path); r.fulfill(status=st, content_type="application/json", body=json.dumps(body))
                    p.route("**/api/**", route); return p

                def shot(p, name):
                    p.wait_for_timeout(700)
                    p.screenshot(path=os.path.join(a.out, "%s-%d-%s.png" % (name, b, farbe)), full_page=True)
                    txt = p.inner_text("body")
                    for bad in ("Failed to fetch", "HTTP ", "undefined", "sk-ant", "ghp_", '{"'):
                        if bad in txt: problems.append("%s %d %s: raw text %r" % (name, b, farbe, bad))
                    if p.evaluate("document.documentElement.scrollWidth > document.documentElement.clientWidth + 1"):
                        problems.append("%s %d %s: horizontal scroll" % (name, b, farbe))

                p = page([]); p.goto(base + "/"); p.wait_for_selector("text=No projects yet"); shot(p, "01-no-project"); p.close()
                p = page([]); p.goto(base + "/"); p.wait_for_selector("text=Test runner"); shot(p, "02-runner-offline"); p.close()
                p = page([PROJ], {"/api/projects/demo-app/publish": (400, {"error": "GitHub release failed: API rate limit exceeded"})})
                p.goto(base + "/"); p.click("text=Demo app"); p.click("text=Publish & release"); p.click("text=Publish to GitHub")
                p.wait_for_selector("text=What now?"); shot(p, "03-github-rate-limit"); p.close()
                p = page([PROJ], {"/api/projects/demo-app/publish": (400, {"error": "That GitHub token didn't work."})})
                p.goto(base + "/"); p.click("text=Demo app"); p.click("text=Publish & release"); p.click("text=Publish to GitHub")
                p.wait_for_selector("text=What now?"); shot(p, "04-github-token"); p.close()
                p = page([PROJ]); p.goto(base + "/"); p.wait_for_selector("text=Demo app")
                p.unroute("**/api/**"); p.route("**/api/**", lambda r: r.abort("connectionrefused"))
                p.reload(); p.wait_for_selector("text=Can't reach the server"); shot(p, "05-server-unreachable"); p.close()
                p = page([PROJ]); p.goto(base + "/"); p.click("text=Demo app"); p.click("text=Build the page")
                p.wait_for_selector("text=What now?"); shot(p, "06-task-failed"); p.close()
                cx.close(); br.close()
    srv.shutdown()
    print("PROBLEMS:", problems or "none")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
