"""Walk-through of the update dialog (fixture + intercepted API answers, no backend, no real update).

Serves frontend/dist statically and answers /api/* from fixtures: an available release with notes, the 409 "tasks are
still working" answer, the scheduled update, the running update and a rolled-back update. Every scene is
photographed and measured with scripts/layout_check.py (tap targets, clipping, overflow, raw identifiers).
Run (after `cd frontend && npm run build`):
  python3 scripts/update_rundgang.py --out OUT [--breiten 390,1512] [--farben hell,dunkel] [--engine webkit|chromium]
                                     [--dist DIR]
Also runs copied flat into a walk-through stage (cwd = repo; a flat copy of the built UI next to it is found too).
Result: OUT/*.png and OUT/layout_findings.json with the LAYOUT line; exit 1 on raw text or open layout findings.
"""
import argparse
import functools
import http.server
import json
import os
import sys
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
# The repo: next to this file, or (copied flat into a walk-through stage) the working directory / $REPO.
ROOT = next((r for r in (os.environ.get("REPO"), os.getcwd(), os.path.dirname(HERE))
             if r and os.path.isfile(os.path.join(r, "scripts", "layout_check.py"))), os.path.dirname(HERE))
sys.path[:0] = [HERE, os.path.join(ROOT, "scripts")]
import errors_rundgang as base  # noqa: E402  (base fixtures)
import layout_check  # noqa: E402

NOTES = ("### Added\n- **One-click update to the released version**: installs without git download the release archive, "
         "check its SHA-256 checksum and version, keep the previous files and roll back when the new version does not "
         "start.\n- Updates never interrupt running tasks: they can wait until the tasks are done.\n\n### Fixed\n"
         "- The update dialog shows these release notes.")
UPDATE = {"current": "1.4.0", "latest": "1.5.0", "update_available": True, "url": "https://example.invalid/releases/v1.5.0",
          "notes": NOTES, "guard": {"phase": None, "running": 0, "waiting": 0, "last": None}}
BUSY = {"error": "2 tasks are still working.", "code": "busy", "running": 2, "waiting": 1, "can_schedule": True}
DRAIN = {"phase": "drain", "since": 1, "by": "demo", "target": "1.5.0", "last": None, "running": 2, "waiting": 1}
INSTALL = {"phase": "install", "since": 1, "by": "demo", "target": "1.5.0", "last": None, "running": 0, "waiting": 0}
ROLLED_BACK = {"phase": None, "running": 0, "waiting": 0,
               "last": {"code": "10", "at": 2, "text": "rolled back to 1.4.0: new version did not answer on the health URL"}}


def find_dist(arg):
    """The built UI: --dist, frontend/dist of the repo, or a flat copy (index.html + assets side by side) in the stage."""
    for d in (arg, os.path.join(ROOT, "frontend", "dist"), os.environ.get("RUNDGANG_BEILAGE"), HERE):
        if d and os.path.isfile(os.path.join(d, "index.html")):
            return d
    sys.exit("no built UI found: run `cd frontend && npm run build` or pass --dist")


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


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=os.environ.get("RUNDGANG_OUT"), required=not os.environ.get("RUNDGANG_OUT"))
    ap.add_argument("--dist", default="", help="folder of the built UI (default: frontend/dist)")
    ap.add_argument("--breiten", default="390,1512")
    ap.add_argument("--farben", default="hell,dunkel")
    ap.add_argument("--engine", default="", help="force webkit|chromium for all widths (default: webkit at phone width)")
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    from playwright.sync_api import sync_playwright
    srv = serve(find_dist(a.dist))
    root = "http://127.0.0.1:%d" % srv.server_address[1]
    problems, findings, browsers = [], [], set()
    widths = [int(x) for x in a.breiten.split(",")]
    schemes = a.farben.split(",")
    with sync_playwright() as pw:
        for farbe in schemes:
            for b in widths:
                eng_name = a.engine or ("webkit" if b <= 500 else "chromium")
                browsers.add(eng_name)
                br = getattr(pw, eng_name).launch()
                opts = dict(viewport={"width": b, "height": 844 if b <= 500 else 900},
                            color_scheme="dark" if farbe == "dunkel" else "light", reduced_motion="reduce")
                if b <= 500:
                    opts.update(is_mobile=True, has_touch=True, device_scale_factor=2)
                cx = br.new_context(**opts)
                cx.add_init_script("localStorage.setItem('aiw_onboarded','1')")

                def page(update=UPDATE, install=(202, {"ok": True}), status=INSTALL, health="1.4.0"):
                    p = cx.new_page()
                    get = base.answers([])

                    def route(r):
                        req = r.request
                        path = req.url.split(root)[-1].split("?")[0]
                        if path == "/api/update/install" and req.method == "POST":
                            body = json.loads(req.post_data or "{}")
                            st, data = (202, {"ok": True, "scheduled": True}) if body.get("when") == "after_tasks" else install
                        elif path == "/api/update/install" and req.method == "DELETE":
                            st, data = 200, {"ok": True}
                        elif path == "/api/update":
                            st, data = 200, update
                        elif path == "/api/update/status":
                            st, data = 200, status
                        elif path == "/api/health":
                            st, data = 200, {"ok": True, "version": health, "providers": []}
                        else:
                            st, data = get(path)
                        r.fulfill(status=st, content_type="application/json", body=json.dumps(data))
                    p.route("**/api/**", route)
                    return p

                def shot(p, name):
                    p.wait_for_timeout(700)
                    p.evaluate("document.getAnimations().forEach(a => { try { if (a.effect && a.effect.getTiming().iterations !== Infinity) a.finish() } catch (e) {} })")   # headless WebKit may hold a fade-in
                    p.wait_for_timeout(100)
                    p.screenshot(path=os.path.join(a.out, "%s-%d-%s.png" % (name, b, farbe)), full_page=False)
                    txt = p.inner_text("body")
                    for bad in ("Failed to fetch", "HTTP ", "undefined", "NaN", "[object", '{"', "**", "###"):
                        if bad in txt:
                            problems.append("%s %d %s: raw text %r" % (name, b, farbe, bad))
                    for f in layout_check.measure(p, b, eng_name, farbe):
                        f["element"] = "%s: %s" % (name, f.get("element", ""))
                        findings.append(f)

                p = page()
                p.goto(root + "/")
                p.wait_for_selector("text=is available")
                shot(p, "01-update-available")
                p.get_by_role("button", name="What’s new & update").click()
                p.wait_for_selector("text=What’s new in v1.5.0")
                shot(p, "02-update-dialog")
                p.close()

                p = page(install=(409, BUSY), status=DRAIN)
                p.goto(root + "/")
                p.get_by_role("button", name="What’s new & update").click()
                p.get_by_role("button", name="Update now").click()
                p.wait_for_selector("text=Update after current tasks")
                shot(p, "03-update-busy")
                p.get_by_role("button", name="Update after current tasks").click()
                p.wait_for_selector("text=is scheduled", timeout=8000)
                p.close()

                p = page(update=dict(UPDATE, guard=DRAIN), status=DRAIN)
                p.goto(root + "/")
                p.wait_for_selector("text=is scheduled")
                shot(p, "04-update-scheduled")
                p.close()

                p = page()
                p.goto(root + "/")
                p.get_by_role("button", name="What’s new & update").click()
                p.get_by_role("button", name="Update now").click()
                p.wait_for_selector("text=Updating to")
                shot(p, "05-update-running")
                p.close()

                p = page(status=ROLLED_BACK)
                p.goto(root + "/")
                p.get_by_role("button", name="What’s new & update").click()
                p.get_by_role("button", name="Update now").click()
                p.wait_for_selector("text=did not go through", timeout=15000)
                shot(p, "06-update-rolled-back")
                p.close()
                cx.close()
                br.close()
    srv.shutdown()
    data = layout_check.report(findings, [], widths, ["light" if s == "hell" else "dark" for s in schemes],
                               sorted(browsers), "update dialog (fixture)")
    layout_check.write(data, a.out)
    print(data["line"])
    print("PROBLEMS:", problems or "none")
    return 1 if problems or data["open"] else 0


if __name__ == "__main__":
    sys.exit(main())
