"""Click walk-through QW30 against a REAL instance (throwaway data, demo provider, company part on).

Walks like a person: home (the Chief), gallery, a project page with the new-task form (up to, never including, the
save), company, knowledge, plans, issues, releases, updates, reports, machines, settings, and the header dialogs
(providers, usage, users, account, help). Every scene is photographed and measured with scripts/layout_check.py; the
whole walk is repeated in German. Each click that opens a page or dialog is timed (median of 3, a page that
answers slower than 300 ms is a finding). Exit 1 on a failed step, raw text, a console error, a slow click or open layout findings.

Run (after `cd frontend && npm run build`):
  python3 scripts/qw30_rundgang.py --out OUT [--breiten 390,1440] [--farben hell,dunkel] [--engine webkit] [--sprachen en,de]
"""
import argparse
import os
import statistics
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import acceptance_rundgang as acc  # noqa: E402
import layout_check  # noqa: E402

SLOW_MS = 300
PAGES = [("home", "#/"), ("gallery", "#/gallery"), ("company", "#/company"), ("knowledge", "#/knowledge"),
         ("plans", "#/plans"), ("issues", "#/issues"), ("releases", "#/releases"), ("updates", "#/updates"),
         ("reports", "#/reports"), ("machines", "#/machines"), ("settings", "#/settings")]
EXCEPTIONS = acc.EXCEPTIONS + [{"kind": "foreign_language", "pattern": "p.chatq",
                                "reason": "a question the Chief asked (seeded data in English), not interface text"},
                               {"kind": "siblings_unequal", "pattern": "dialog-users",
                                "reason": "users list: a name beside chips and selects, centred on the row on purpose (text is not a control)"}]


def settle(p):
    p.wait_for_load_state("domcontentloaded")
    p.wait_for_timeout(400)


def wizard_shown(p):
    try:
        p.wait_for_selector("[data-wizard]", timeout=acc.slow(60000), state="attached")
        return True
    except Exception:
        return False


def loaded(p):
    """The page has stopped saying Loading (a slow machine draws the first frame long before the data)."""
    try:
        p.wait_for_function("!/Loading|Lade/.test(document.body.innerText)", timeout=acc.slow(40000))
    except Exception:
        pass
    p.wait_for_timeout(800)


def timed(r, scene, act, ready, runs=3):
    """Median milliseconds from the click (``act``) until ``ready`` is visible; ``back`` is the way out of the scene."""
    ms = []
    for _ in range(runs):
        t0 = time.perf_counter()
        act()
        ready()
        ms.append((time.perf_counter() - t0) * 1000)
    med = statistics.median(ms)
    r.notes.append("click %s %s: %d ms" % (scene, r.tag, med))
    if med > SLOW_MS * acc.FACTOR / 3 * 3 and med > SLOW_MS:
        r.bad("click-" + scene, "%d ms (median of %d) > %d ms" % (med, runs, SLOW_MS))
    return med


def walk(r, root, lang):
    cx, p = r.new_page(lang)
    r.pin_sign_in(p, root, acc.ADMIN)
    p.wait_for_selector(".hdr", timeout=acc.slow(60000))
    settle(p)
    tag = lang
    if wizard_shown(p):
        r.shot(p, "wizard-%s" % tag)
        p.locator("[data-wizard] button.chip").first.click()      # Skip for now (the wizard has its own walk, setup_rundgang.py)
        p.wait_for_selector("[data-wizard]", state="detached", timeout=acc.slow(15000))
    for name, hs in PAGES:
        p.goto(root + "/" + hs)
        settle(p)
        loaded(p)
        r.shot(p, "%s-%s" % (name, tag))
        r.check_errors(p, name)
    # nav clicks: the page answers within the limit (side bar or bottom bar; the More sheet on a phone)
    p.goto(root + "/#/chat")
    settle(p)
    for name, hs in (("gallery", "#/gallery"), ("company", "#/company")):
        link = p.locator("nav a[href='%s']" % hs).first
        if link.count() and link.is_visible():
            def other():
                p.locator("nav a[href='#/chat']").first.click()
                p.wait_for_selector(".chatcomposer, .chatreadonly, .chatempty, .chatview", timeout=acc.slow(15000))
            other()
            timed(r, "nav-" + name, lambda l=link: l.click(), lambda: p.wait_for_selector(
                "button.proj" if name == "gallery" else "h2, h1, .wrap", timeout=acc.slow(15000)))
    # project page and the new-task form (never saved)
    p.goto(root + "/#/gallery")
    p.wait_for_selector("button.proj", timeout=acc.slow(30000))
    p.locator("button.proj").filter(has_text="Weather").first.click()
    p.get_by_role("button", name="New task" if lang == "en" else "Neuer Auftrag").first.click()
    p.wait_for_selector("textarea", timeout=acc.slow(30000))
    loaded(p)
    r.shot(p, "project-%s" % tag)
    r.check_errors(p, "project")
    ta = p.locator("textarea").first
    if ta.count():
        ta.fill("Add a small forecast chart to the weather board")
        r.shot(p, "project-task-%s" % tag)
    p.evaluate("window.scrollTo(0, document.body.scrollHeight)")
    p.wait_for_timeout(500)
    r.shot(p, "project-bottom-%s" % tag)
    r.check_errors(p, "project-tabs")
    # header dialogs
    p.goto(root + "/#/")
    settle(p)
    for label in ("Providers", "Usage", "Users", "Account", "Help"):
        try:
            if r.b <= 500:
                p.locator("[data-hdr=menu]").click()
                btn = p.locator(".hdrsheet button, .hdrsheet a").filter(has_text=label).first
                if not btn.count():
                    btn = p.locator(".hdrsheet button").filter(has_text=acc_label(lang, label)).first
                btn.click()
            else:
                btn = p.locator(".hdrwide button").filter(has_text=acc_label(lang, label)).first
                if label == "Account":
                    btn = p.locator(".hdrwide button[title]").filter(has_text=acc.ADMIN).first
                if label == "Help":
                    btn = p.locator(".hdrwide button[aria-label]").first
                btn.click()
            p.wait_for_selector(".scrim", timeout=acc.slow(10000))
            r.shot(p, "dialog-%s-%s" % (label.lower(), tag))
            r.close_dialogs(p)
        except Exception as e:
            r.bad("dialog-" + label, str(e).splitlines()[0][:160])
            r.close_dialogs(p)
    r.check_errors(p, "dialogs")
    cx.close()


LABELS = {"de": {"Providers": "Anbieter", "Usage": "Verbrauch", "Users": "Nutzer", "Account": "Konto", "Help": "Hilfe"}}


def acc_label(lang, label):
    return LABELS.get(lang, {}).get(label, label)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--dist", default="")
    ap.add_argument("--breiten", default="390,1440")
    ap.add_argument("--farben", default="hell,dunkel")
    ap.add_argument("--engine", default="webkit")
    ap.add_argument("--sprachen", default="en,de")
    ap.add_argument("--python", default="")
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    dist = a.dist or os.path.join(acc.ROOT, "frontend", "dist")
    from playwright.sync_api import sync_playwright
    acc.patch_clicks()
    problems, findings, notes = [], [], []
    widths = [int(x) for x in a.breiten.split(",")]
    schemes = a.farben.split(",")
    py = acc.python_with_flask(a.python)
    with sync_playwright() as pw:
        for farbe in schemes:
            for b in widths:
                br = getattr(pw, a.engine).launch()
                r = acc.Round(br, a.engine, b, farbe, a.out, problems, findings, notes)
                proc, port, data = acc.start_backend(py, dist, True)
                try:
                    for lang in a.sprachen.split(","):
                        try:
                            walk(r, "http://localhost:%d" % port, lang)
                        except Exception as e:
                            r.dump_failure()
                            problems.append("walk %s %s: %s" % (r.tag, lang, (str(e).splitlines() or ["error"])[0][:300]))
                finally:
                    acc.stop_backend(proc, data)
                    br.close()
    data = layout_check.report(findings, EXCEPTIONS, widths, ["light" if s == "hell" else "dark" for s in schemes],
                               [a.engine], "QW30 click walk (real instance)")
    layout_check.write(data, a.out)
    print(data["line"])
    for n in notes:
        print("NOTE:", n)
    print("PROBLEMS:", problems or "none")
    return 1 if problems or data["open"] else 0


if __name__ == "__main__":
    sys.exit(main())
