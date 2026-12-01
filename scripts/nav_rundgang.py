"""Walk-through of the navigation shell and the language switch (fixture + intercepted API answers, no backend).

Scenes: the unchanged app with the firm switch off (no navigation drawn, a firm hash falls back to the gallery), the
shell with the switch on (side bar at desktop width, bottom bar with "More" on the phone, exactly one navigation per
width), a firm placeholder page, the More sheet, and the gallery in German. Every scene is photographed and measured with
scripts/layout_check.py. Exit 1 on a failed assertion, raw text or open layout findings.
Run (after `cd frontend && npm run build`):
  python3 scripts/nav_rundgang.py --out OUT [--breiten 390,1512] [--farben hell,dunkel] [--engine webkit|chromium] [--dist DIR]
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = next((r for r in (os.environ.get("REPO"), os.getcwd(), os.path.dirname(HERE))
             if r and os.path.isfile(os.path.join(r, "scripts", "layout_check.py"))), os.path.dirname(HERE))
sys.path[:0] = [HERE, os.path.join(ROOT, "scripts")]
import errors_rundgang as base  # noqa: E402  (fixtures)
import layout_check  # noqa: E402
import update_rundgang as upd  # noqa: E402  (static server, dist lookup)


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

                def page(firm):
                    p = cx.new_page()
                    get = base.answers([base.PROJ])

                    def route(r):
                        path = r.request.url.split(root)[-1].split("?")[0]
                        st, data = get(path)
                        if path == "/api/me":
                            data = dict(base.ADMIN, firm={"on": firm, "env": "AIWERKSTATT_FIRM", "features": []})
                        r.fulfill(status=st, content_type="application/json", body=json.dumps(data))
                    p.route("**/api/**", route)
                    return p

                def shot(p, name):
                    p.wait_for_timeout(700)
                    p.evaluate("document.getAnimations().forEach(a => { try { if (a.effect && a.effect.getTiming().iterations !== Infinity) a.finish() } catch (e) {} })")
                    p.wait_for_timeout(100)
                    p.screenshot(path=os.path.join(a.out, "%s-%d-%s.png" % (name, b, farbe)), full_page=False)
                    txt = p.inner_text("body")
                    for bad in ("Failed to fetch", "HTTP ", "undefined", "NaN", "[object", '{"', "nav.", "firm.", "err."):
                        if bad in txt:
                            problems.append("%s %d %s: raw text %r" % (name, b, farbe, bad))
                    for f in layout_check.measure(p, b, eng_name, farbe):
                        f["element"] = "%s: %s" % (name, f.get("element", ""))
                        findings.append(f)

                def visible_navs(p):
                    return p.evaluate("[...document.querySelectorAll('nav[data-nav]')].filter(n => n.offsetParent !== null || getComputedStyle(n).position === 'fixed' && getComputedStyle(n).display !== 'none').map(n => n.dataset.nav)")

                # 1. switch off: the app as before, no navigation, a firm hash shows the gallery
                p = page(False)
                p.goto(root + "/#/company")
                p.wait_for_selector("text=Demo app")
                if visible_navs(p) or p.locator(".shell").count():
                    problems.append("firm off %d %s: navigation drawn" % (b, farbe))
                shot(p, "01-firm-off")
                p.close()

                # 2. switch on: exactly one navigation per width
                p = page(True)
                p.goto(root + "/")
                p.wait_for_selector("text=Demo app")
                navs = visible_navs(p)
                want = ["bottom"] if b < 900 else ["side"]
                if navs != want:
                    problems.append("firm on %d %s: visible navigation %r, wanted %r" % (b, farbe, navs, want))
                shot(p, "02-gallery-nav")

                # 3. a firm area (placeholder), the "here" marker moves
                p.goto(root + "/#/company")
                p.wait_for_selector(".firmsoon")
                here = p.locator("nav[data-nav] [aria-current=page]:visible").all_inner_texts()
                if not any("Company" in h for h in here):
                    problems.append("firm on %d %s: Company not marked as here (%r)" % (b, farbe, here))
                shot(p, "03-company-placeholder")

                # 4. phone: More sheet, then a target behind it
                if b < 900:
                    p.get_by_role("button", name="More").click()
                    p.wait_for_selector(".moresheet")
                    shot(p, "04-more-sheet")
                    p.locator(".moresheet").get_by_role("link", name="Plans").click()
                    p.wait_for_selector(".firmsoon[data-area=plans]")
                    if p.locator(".moresheet").count():
                        problems.append("more sheet %d %s: stays open after a tap" % (b, farbe))
                    shot(p, "05-plans-placeholder")

                # 5. language switch: German on the same page, remembered after a reload
                p.goto(root + "/#/gallery")
                p.wait_for_selector("text=Demo app")
                p.select_option("select.langsel", "de")
                p.wait_for_selector("text=Neues Projekt")
                shot(p, "06-gallery-de")
                p.reload()
                p.wait_for_selector("text=Neues Projekt")
                if p.evaluate("document.documentElement.lang") != "de":
                    problems.append("language %d %s: <html lang> is not de" % (b, farbe))
                p.close()
                cx.close()
                br.close()
    srv.shutdown()
    data = layout_check.report(findings, [], widths, ["light" if s == "hell" else "dark" for s in schemes],
                               sorted(browsers), "navigation shell (fixture)")
    layout_check.write(data, a.out)
    print(data["line"])
    print("PROBLEMS:", problems or "none")
    return 1 if problems or data["open"] else 0


if __name__ == "__main__":
    sys.exit(main())
