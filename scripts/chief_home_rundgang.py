"""Walk-through of the Chief home (docs/chief-central.md): fixture + intercepted API answers, no backend.

Scenes: the empty hash opens the Chief (not the projects); a conversation where every message shows the tasks the Chief
made of it (number, project, slot, tier, model and effort, live state, acceptance); the side panel "At work now" with
the busy slots (open on the phone after a tap, always open from 1100 px); the setup card that proposes leading mode
with a daily budget (the click sends mode, budget and setup in one confirmed request); the German page; a member (no
setup card). Every scene is photographed and measured with scripts/layout_check.py. Extra assertions: the Chief is the
first navigation entry, tap targets are at least 44 px on the phone, no raw model ids or catalog keys, the composer
never covers the last entry; on a phone (375×667, 320×568) the first screen is head, chat and composer: the last
message is visible without scrolling, no update line above the head, the settings sit behind the gear in a sheet that
nothing scrolls behind, the setup card is compact and "Later" hides it, a task's state chip sits below its title; the
image of a message shows as a preview (a pixel-sized one as a file tile); the header is opaque (nothing blurs
through it).
Exit 1 on a failed assertion, raw text or open layout findings.
Run (after `cd frontend && npm run build`):
  python3 scripts/chief_home_rundgang.py --out OUT [--breiten 320,375,390,1512] [--farben hell,dunkel] [--engine webkit|chromium]
On the review runner (no node, no built UI): pack the build next to the script and pass it as a supplement,
  tar -C frontend/dist -czf /tmp/dist.tgz . && nas_rundgang.py . --skript scripts/chief_home_rundgang.py --bei /tmp/dist.tgz …
The supplement is flat: also pass chat_rundgang.py, errors_rundgang.py, layout_check.py, update_rundgang.py, demo_world.py and
pyproject.toml with --bei (demo_world.py finds pyproject.toml next to itself, or via AIW_REPO_ROOT).
"""
import argparse
import json
import os
import re
import sys
import tarfile
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import chat_rundgang as cr  # noqa: E402  (messages, chat view, dist lookup)
import errors_rundgang as base  # noqa: E402
import layout_check  # noqa: E402
import update_rundgang as upd  # noqa: E402
import demo_world as world  # noqa: E402  (one demo world for all pictures)

RAW_MODEL = "claude-sonnet-5-5"     # an id that has a label: the page must show the label, never this id
PHONE_H = {320: 568, 375: 667}       # the small phones of the acceptance; other phone widths get 844


def sketch_png(w=240, h=150):
    """A real picture for the image attachment (colour bands of a sketch), so the preview can be judged."""
    import struct  # noqa: PLC0415
    import zlib  # noqa: PLC0415
    bands = [(91, 75, 214), (34, 211, 238), (251, 191, 36), (52, 211, 153), (251, 113, 133)]
    rows = b"".join(b"\x00" + b"".join(bytes(bands[min(len(bands) - 1, x * len(bands) // w)]) if 18 < y < h - 18
                                       else b"\xf4\xf5\xfb" for x in range(w)) for y in range(h))
    chunk = lambda kind, data: struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))  # noqa: E731
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows, 9)) + chunk(b"IEND", b""))


SKETCH = sketch_png()


def work(thread, title, project, project_name, status, slot=None, tier="standard", label="Sonnet 5.5", effort="high",
         accepted=None):
    return {"thread": thread, "actions": ["task"], "tier": tier, "model": RAW_MODEL, "model_label": label, "effort": effort,
            "reason": "", "status": status, "title": title, "project": project, "project_name": project_name, "slot": slot,
            "accepted": accepted}


def messages():
    m = cr.messages()[:4]
    m[0]["work"] = [work(41, "Keep the cart after a reload", "demo-app", "Demo app", "done", tier="light", label="Haiku 5.5",
                         effort="low", accepted={"note": "Reload test green, cart keeps 3 items.", "at": cr.ts(-5)})]
    m[2]["work"] = [work(42, "Translate the checkout", "demo-app", "Demo app", "working", slot=1),
                    work(43, "Check the German texts of the shop", "blog", "Team blog", "queued", tier="trivial",
                         label="Haiku 5.5", effort="low")]
    m[3]["work"] = [work(44, "Keep the sketch colours in the theme", "demo-app", "Demo app", "review", slot=2, tier="hard",
                         label="Opus 5.5", effort="high"),
                    # a slot that asks the Chief (docs/chief-central.md "Questions of a slot")
                    work(45, "Contact page with the shop colours", "demo-app", "Demo app", "question", tier="light",
                         label="Haiku 5.5", effort="low")]
    m.append(cr.chief(9, "I filed #42 (standard, Sonnet) and #43 (trivial, Haiku). #42 runs on slot 1.", 3, -17))
    return m


def work_view(mode="leading"):
    """The work panel of the Chief home, from the demo world: the same slots, tasks and open questions as the company page."""
    runs = [{"slot": i + 1, "thread": r[0], "project": "demo-shop", "project_name": r[2], "title": r[1], "model": r[3],
             "model_label": r[4], "role": r[5], "started_at": cr.ts(-r[6])} for i, r in enumerate(world.RUNS)]
    tiers = {"build": "standard", "review": "hard"}
    recent = [dict(work(r[0], r[1], "demo-shop", r[2], "review" if r[5] == "review" else "working", i + 1, tiers[r[5]], r[4]), message=3 + (i == 2))
              for i, r in reversed(list(enumerate(world.RUNS)))]
    return {"slots": {"max": world.SLOTS_MAX, "busy": world.BUSY, "waiting": world.WAITING_FOR_SLOT, "runs": runs},
            "recent": recent, "waiting": {"questions": world.OPEN_QUESTIONS, "proposals": world.OPEN_PROPOSALS, "messages": world.OPEN_MESSAGES},
            "mode": mode, "budget": {"daily": 20, "left": 17}}


# the page lock of the shared overlay stack (frontend/src/overlay/stack.ts, docs/phone-layout.md): <html> overflow hidden,
# <body> position fixed with top = -scroll position, html[data-scroll-locked]; "any" = a trace of it is left
LOCKED_JS = """(() => { const h = document.documentElement, s = document.body.style;
  const flag = h.hasAttribute('data-scroll-locked'), ov = h.style.overflow === 'hidden', fx = s.position === 'fixed';
  return {locked: flag && ov && fx, any: flag || ov || fx || s.overflow === 'hidden', top: s.top} })()"""


SETUP = {"needed": True, "recommended": "leading", "daily_actions": 20, "actions_left": 20, "choices": [5, 10, 20, 50, 100],
         "never": ["release", "publish"], "done": None}


def chat_view(setup=True, role="admin", mode="observer"):
    v = cr.view(messages(), mode=mode, is_admin=role == "admin")
    v["setup"] = dict(SETUP) if setup and role == "admin" else None
    v["budget"] = {"daily": 20, "left": 17}
    return v


def packed_dist():
    """A build packed as ``dist.tgz`` next to this script (supplement of the review runner): unpacked into a temporary
    directory, only plain files and directories, nothing outside it."""
    tgz = os.path.join(HERE, "dist.tgz")
    if not os.path.isfile(tgz):
        return ""
    out = tempfile.mkdtemp(prefix="aiw-dist-")
    with tarfile.open(tgz) as t:
        for m in t.getmembers():
            if not (m.isfile() or m.isdir()) or m.name.startswith("/") or ".." in m.name.split("/"):
                continue
            if hasattr(tarfile, "data_filter"):
                t.extract(m, out, filter="data")
            else:
                t.extract(m, out)
    return out if os.path.isfile(os.path.join(out, "index.html")) else ""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=os.environ.get("RUNDGANG_OUT"), required=not os.environ.get("RUNDGANG_OUT"))
    ap.add_argument("--dist", default="")
    ap.add_argument("--breiten", default="320,375,390,1512")
    ap.add_argument("--farben", default="hell,dunkel")
    ap.add_argument("--engine", default="")
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    from playwright.sync_api import sync_playwright
    srv = upd.serve(cr.find_dist(a.dist or packed_dist()))
    root = "http://127.0.0.1:%d" % srv.server_address[1]
    problems, findings, browsers, notes = [], [], set(), []
    widths = [int(x) for x in a.breiten.split(",")]
    schemes = a.farben.split(",")
    with sync_playwright() as pw:
        for farbe in schemes:
            for b in widths:
                eng_name = a.engine or ("webkit" if b <= 500 else "chromium")
                browsers.add(eng_name)
                B = {"br": getattr(pw, eng_name).launch()}     # replaced after a browser crash (see home())
                opts = dict(viewport={"width": b, "height": PHONE_H.get(b, 844) if b <= 500 else 900},
                            color_scheme="dark" if farbe == "dunkel" else "light", reduced_motion="reduce")
                if b <= 500:
                    opts.update(is_mobile=True, has_touch=True, device_scale_factor=2)
                # one fresh context per page: WebKit on the review runner crashes now and then (also on main, without any
                # overlay) when a page of a context is closed and the next one opens in the same context
                ctxs = []
                sent = []

                def page(view, role="admin", picture=SKETCH):
                    while ctxs:
                        ctxs.pop().close()
                    cx = B["br"].new_context(**opts)
                    cx.add_init_script("localStorage.setItem('aiw_onboarded','1')")
                    ctxs.append(cx)
                    p = cx.new_page()
                    p.set_default_navigation_timeout(90000)    # a busy runner: a cold page may take longer than 30 s
                    get = base.answers([base.PROJ])

                    def route(r):
                        path = r.request.url.split(root)[-1].split("?")[0]
                        js = lambda status, body: r.fulfill(status=status, content_type="application/json", body=json.dumps(body))  # noqa: E731
                        if path == "/api/me":
                            me = json.loads(json.dumps(base.ADMIN))
                            me["user"]["role"] = role
                            me["firm"] = {"on": True, "env": "AIWERKSTATT_FIRM", "features": [{"key": "chief", "enabled": True}]}
                            return js(200, me)
                        if path == "/api/firm/chat" and r.request.method == "GET":
                            return js(200, view)
                        if path == "/api/firm/chat/work":
                            return js(200, work_view())
                        if path == "/api/firm/chat/read":
                            return js(200, {"upto": 0, "unread": 0})
                        if path.startswith("/api/firm/chat/attachments/"):
                            return r.fulfill(status=200, content_type="image/png", body=picture)
                        if path.startswith("/api/firm/chief/") or path.startswith("/api/firm/chat/"):
                            sent.append((path, r.request.method, json.loads(r.request.post_data or "{}")))
                            return js(200, {"ok": True})
                        st, data = get(path)
                        r.fulfill(status=st, content_type="application/json", body=json.dumps(data))
                    p.route("**/api/**", route)
                    return p

                def home(view, role="admin", picture=SKETCH, ready=".chatlist [data-id]"):
                    """The Chief home, ready. WebKit on the review runner crashes now and then while a page opens (measured:
                    main without this change too, 5 of 10 runs); then once more in a fresh browser, noted, not a finding."""
                    for attempt in range(3):
                        p = page(view, role=role, picture=picture)
                        try:
                            p.goto(root + "/", wait_until="domcontentloaded")
                            p.wait_for_selector(ready)
                            return p
                        except Exception as e:  # noqa: BLE001
                            msg = (str(e).splitlines() or ["error"])[0]
                            if attempt == 2:
                                raise
                            notes.append("%d %s: page opened again after %r" % (b, farbe, msg[:80]))
                            try:
                                p.close()
                            except Exception:  # noqa: BLE001
                                pass
                            if "crash" in msg.lower():
                                while ctxs:
                                    try:
                                        ctxs.pop().close()
                                    except Exception:  # noqa: BLE001
                                        pass
                                try:
                                    B["br"].close()
                                except Exception:  # noqa: BLE001
                                    pass
                                B["br"] = getattr(pw, eng_name).launch()

                def shot(p, name):
                    p.wait_for_timeout(700)
                    p.evaluate("document.getAnimations().forEach(a => { try { if (a.effect && a.effect.getTiming().iterations !== Infinity) a.finish() } catch (e) {} })")
                    p.wait_for_timeout(100)
                    # viewport photos (a full-page photo draws the fixed header and composer in the middle of the page)
                    p.evaluate("window.scrollTo(0, 0)")
                    p.wait_for_timeout(150)
                    p.screenshot(path=os.path.join(a.out, "%s-top-%d-%s.png" % (name, b, farbe)))
                    p.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                    p.wait_for_timeout(250)
                    p.screenshot(path=os.path.join(a.out, "%s-%d-%s.png" % (name, b, farbe)))
                    txt = p.inner_text("body")
                    for bad in ("Failed to fetch", "HTTP ", "undefined", "NaN", "[object", '{"', "thread_id", RAW_MODEL, "claude-opus"):
                        if bad in txt:
                            problems.append("%s %d %s: raw text %r" % (name, b, farbe, bad))
                    key = re.search(r"\b(?:chat|nav|chief|firm|err|app)\.[a-z][A-Za-z.]+", txt)
                    if key:
                        problems.append("%s %d %s: raw catalog key %r" % (name, b, farbe, key.group(0)))
                    for f in layout_check.measure(p, b, eng_name, farbe):
                        f["element"] = "%s: %s" % (name, f.get("element", ""))
                        findings.append(f)

                def small(p, selector):
                    return p.evaluate("(s) => [...document.querySelectorAll(s)].filter(e => e.offsetParent !== null).map(e => ({t: (e.innerText || e.getAttribute('aria-label') || '').slice(0, 24), h: Math.round(e.getBoundingClientRect().height)})).filter(x => x.h < 44)", selector)

                def box(p, selector):
                    return p.evaluate("(s) => { const e = document.querySelector(s); if (!e) return null; const r = e.getBoundingClientRect(); return {top: r.top, bottom: r.bottom} }", selector)

                # 1. the empty hash is the Chief: conversation with the work of every message, panel, setup card
                p = home(chat_view())
                p.wait_for_selector(".workpanel .worksum")
                if not p.locator(".chatpage").count():
                    problems.append("home %d %s: the empty hash did not open the Chief" % (b, farbe))
                if p.locator(".worklist .workrow").count() != 5:
                    problems.append("home %d %s: work rows under the messages: %d (want 5)" % (b, farbe, p.locator(".worklist .workrow").count()))
                # a slot that asks the Chief shows its own state chip (docs/chief-central.md "Questions of a slot")
                if p.locator(".worklist .workstate[data-state=question]").count() != 1:
                    problems.append("home %d %s: the asking task has no question chip" % (b, farbe))
                if "Accepted" not in p.inner_text("[data-id='1']"):
                    problems.append("home %d %s: acceptance not shown under message 1" % (b, farbe))
                if not p.locator("[data-card=setup]").count():
                    problems.append("home %d %s: setup card missing for the admin" % (b, farbe))
                # the first screen as it opens, before anybody scrolls: the last message above the composer. The view
                # follows the page while the work panel and pictures arrive; a slow runner needs more than half a second
                # for the last step (measured at 320: 98 px short after 0.5 s, at the end after 3 s), so wait up to 3 s
                for _ in range(12):
                    p.wait_for_timeout(250)
                    lastb, comp = box(p, ".chatlist > li:last-child"), box(p, ".chatcomposer")
                    hdr = box(p, ".hdr")
                    seen = lastb and comp and hdr and lastb["bottom"] <= comp["top"] + 1 and lastb["top"] >= hdr["bottom"] - 1
                    if seen:
                        break
                if not seen:
                    problems.append("home %d %s: the last message is not visible on the first screen (%r, composer %r, header %r)"
                                    % (b, farbe, lastb, comp, hdr))
                if p.locator(".updcheck:not(.hush)").count():
                    problems.append("home %d %s: the idle update line stands on the Chief's page" % (b, farbe))
                if p.evaluate("(() => { const h = document.querySelector('.hdr'); const c = getComputedStyle(h); return h.classList.contains('solid') && (c.backdropFilter || c.webkitBackdropFilter || 'none') === 'none' })()") is not True:
                    problems.append("home %d %s: the header is not opaque on the Chief's page" % (b, farbe))
                if p.locator(".chathdr select, .chathdr input[type=checkbox]").count():
                    problems.append("home %d %s: settings stand in the head instead of behind the gear" % (b, farbe))
                img = p.evaluate("(() => { const i = document.querySelector('.chatimg img'); return i ? [i.naturalWidth, Math.round(i.getBoundingClientRect().height)] : null })()")
                if not img or img[0] < 100 or img[1] < 40:
                    problems.append("home %d %s: the image of message 4 shows no preview (%r)" % (b, farbe, img))
                if b <= 500:
                    head, card = box(p, ".chathdrrow"), box(p, "[data-card=setup]")
                    if head and head["bottom"] - head["top"] > 100:
                        problems.append("home %d %s: the head row is %d px high" % (b, farbe, head["bottom"] - head["top"]))
                    if card and card["bottom"] - card["top"] > 200:
                        problems.append("home %d %s: the setup card is %d px high (compact: one sentence, two buttons)" % (b, farbe, card["bottom"] - card["top"]))
                    below = p.evaluate("[...document.querySelectorAll('.worklist .workrow')].every(r => r.querySelector('.workstate').getBoundingClientRect().top >= r.querySelector('.worktitle').getBoundingClientRect().bottom - 1)")
                    if below is not True:
                        problems.append("home %d %s: a state chip squeezes the task title instead of sitting below it" % (b, farbe))
                first = p.locator("[data-nav=side] .navitem, [data-nav=bottom] .navtab").first.get_attribute("href")
                if first != "#/chat":
                    problems.append("home %d %s: first navigation entry is %r, not the Chief" % (b, farbe, first))
                if b <= 500:
                    bad = small(p, ".workrow, .worksum, [data-card=setup] .btn, [data-card=setup] .linkbtn, .chatgear, .chatcomposer .btn")
                    if bad:
                        problems.append("home %d %s: tap targets under 44 px %r" % (b, farbe, bad))
                    if p.locator(".workbody").first.is_visible():
                        problems.append("home %d %s: the panel should start folded on the phone" % (b, farbe))
                elif not p.locator(".workpanel .slotrow").first.is_visible():
                    problems.append("home %d %s: the panel must be open on a wide screen" % (b, farbe))
                shot(p, "01-home")
                p.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                p.wait_for_timeout(300)
                lastb, comp = box(p, ".chatlist > li:last-child"), box(p, ".chatcomposer")
                if b <= 500 and lastb and comp and lastb["bottom"] > comp["top"] + 1:
                    problems.append("home %d %s: the composer covers the last entry" % (b, farbe))

                # 2. phone: open the panel; everybody: the setup card sends mode, budget and setup in one request
                if b <= 500:
                    p.evaluate("window.scrollTo(0, 0)")
                    p.locator(".worksum").click()
                    p.wait_for_selector(".workbody .slotrow")
                    bad = small(p, ".slotrow, .worklinks .chip")
                    if bad:
                        problems.append("panel %d %s: tap targets under 44 px %r" % (b, farbe, bad))
                    shot(p, "02-panel-open")
                p.evaluate("window.scrollTo(0, 0)")
                p.locator("[data-card=setup] .linkbtn", has_text="Rules and budget").click()
                p.wait_for_selector("[data-card=setup] select")
                if b <= 500:
                    bad = small(p, "[data-card=setup] select")
                    if bad:
                        problems.append("setup %d %s: tap targets under 44 px %r" % (b, farbe, bad))
                shot(p, "05-setup-more")
                p.select_option("[data-card=setup] select", "50")
                p.locator("[data-card=setup] .btn.primary").click()
                p.wait_for_timeout(400)
                if not any(x[0] == "/api/firm/chief/mode" and x[1] == "PUT" and x[2] == {"mode": "leading", "daily_actions": 50, "setup": True}
                           for x in sent):
                    problems.append("setup %d %s: leading not sent as one request (%r)" % (b, farbe, sent))
                p.locator("[data-card=setup] .linkbtn", has_text="Later").click()
                p.wait_for_timeout(200)
                if p.locator("[data-card=setup]").count():
                    problems.append("setup %d %s: Later did not hide the card" % (b, farbe))
                p.reload()
                p.wait_for_selector(".chatlist [data-id]")
                if p.locator("[data-card=setup]").count():
                    problems.append("setup %d %s: the card is back after a reload despite Later" % (b, farbe))
                p.evaluate("localStorage.removeItem('aiw_chief_setup_later')")

                # 2b. the gear opens the settings sheet; nothing scrolls behind it; Escape closes it
                # dispatch, not click(): the test tool's own scroll-into-view would move the page before the sheet opens
                # the view still follows the page to its end on a slow runner: measure from a resting position
                y_pre = p.evaluate("window.scrollY")
                for _ in range(12):
                    p.wait_for_timeout(250)
                    y_now = p.evaluate("window.scrollY")
                    if abs(y_now - y_pre) <= 1:
                        break
                    y_pre = y_now
                p.locator(".chatgear").dispatch_event("click")
                p.wait_for_selector("[data-sheet=chief] select")
                if p.locator("[data-sheet=chief] select").count() < 2 or not p.locator("[data-sheet=chief] input[type=checkbox]").count():
                    problems.append("settings %d %s: mode, model or member switch missing in the sheet" % (b, farbe))
                p.wait_for_timeout(400)
                sb = p.evaluate("(() => { const r = document.querySelector('[data-sheet=chief]').getBoundingClientRect(); const s = getComputedStyle(document.querySelector('[data-sheet=chief]')); return {top: Math.round(r.top), bottom: Math.round(r.bottom), h: innerHeight, op: s.opacity, tr: s.transform, vis: s.visibility} })()")
                if not (sb["top"] >= 0 and sb["bottom"] <= sb["h"] + 1 and float(sb["op"]) > 0.9):
                    problems.append("settings %d %s: the sheet is not on the screen (%r)" % (b, farbe, sb))
                y0 = p.evaluate("window.scrollY")
                try:
                    p.mouse.wheel(0, 600)
                except Exception:   # noqa: BLE001  (no wheel in mobile WebKit: a touch swipe is not scripted, the style decides)
                    pass
                p.wait_for_timeout(250)
                lk = p.evaluate(LOCKED_JS)
                if not lk["locked"] or abs(p.evaluate("window.scrollY") - y0) > 1:
                    problems.append("settings %d %s: the page scrolls behind the sheet (%r)" % (b, farbe, lk))
                if b <= 500:
                    bad = small(p, "[data-sheet=chief] select, [data-sheet=chief] .chip, [data-sheet=chief] .chatcheck")
                    if bad:
                        problems.append("settings %d %s: tap targets under 44 px %r" % (b, farbe, bad))
                p.wait_for_timeout(500)
                p.screenshot(path=os.path.join(a.out, "06-settings-%d-%s.png" % (b, farbe)))
                for f in layout_check.measure(p, b, eng_name, farbe):
                    f["element"] = "06-settings: %s" % f.get("element", "")
                    findings.append(f)
                p.keyboard.press("Escape")
                p.wait_for_timeout(200)
                lk = p.evaluate(LOCKED_JS)
                if p.locator("[data-sheet=chief]").count() or lk["any"] or abs(p.evaluate("window.scrollY") - y_pre) > 1:
                    problems.append("settings %d %s: Escape did not close the sheet cleanly (%r, y %s -> %s, end %s)"
                                    % (b, farbe, lk, y_pre, p.evaluate("window.scrollY"),
                                       p.evaluate("document.documentElement.scrollHeight - innerHeight")))
                p.close()

                # 2c. a pixel-sized image becomes a clean file tile with its name, never an empty box
                p = home(chat_view(), picture=__import__("base64").b64decode(cr.PNG), ready="[data-image=plain]")
                if "cart-sketch.png" not in p.inner_text("[data-id='4']"):
                    problems.append("image %d %s: the file tile does not name the image" % (b, farbe))
                p.close()

                # 3. German
                p = home(chat_view())
                if b <= 500:
                    p.locator("[data-hdr=menu]").click()
                    p.select_option(".hdrsheet select.langsel", "de")
                    p.keyboard.press("Escape")
                else:
                    p.select_option("select.langsel", "de")
                p.wait_for_selector("text=Dein Chef")
                german = p.inner_text("body")
                ui = " ".join(p.locator(".worklist, .workpanel, [data-card=setup], .chathdr").all_inner_texts())   # not the chat texts
                for en in ("At work now", "Accepted", "Waiting for a slot", "Let the Chief lead", "Your Chief", "slot 1"):
                    if en in ui:
                        problems.append("german %d %s: English text %r" % (b, farbe, en))
                for need in ("Gerade in Arbeit", "Abgenommen", "Wartet auf einen Platz", "Soll der Chef führen?", "Platz 1"):
                    if need not in german:
                        problems.append("german %d %s: %r missing" % (b, farbe, need))
                shot(p, "03-german")
                p.evaluate("localStorage.setItem('aiw_lang', 'en')")
                p.close()

                # 4. a member: the same home, no setup card, no admin chips
                p = home(chat_view(role="member"), role="member")
                if p.locator("[data-card=setup]").count() or p.locator(".chatgear").count():
                    problems.append("member %d %s: setup card or settings gear shown" % (b, farbe))
                if not p.locator(".chathdr [data-chip=mode]").count():
                    problems.append("member %d %s: the mode plaque is missing" % (b, farbe))
                shot(p, "04-member")
                p.close()
                while ctxs:
                    ctxs.pop().close()
                B["br"].close()
    srv.shutdown()
    data = layout_check.report(findings, [], widths, ["light" if s == "hell" else "dark" for s in schemes],
                               sorted(browsers), "Chief home (fixture)")
    layout_check.write(data, a.out)
    print(data["line"])
    print("PROBLEMS:", problems or "none")
    print("NOTES:", notes or "none")
    return 1 if problems or data["open"] else 0


if __name__ == "__main__":
    sys.exit(main())
