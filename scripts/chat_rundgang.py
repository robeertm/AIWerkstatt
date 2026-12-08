"""Walk-through of the chat with the Chief #/chat (fixture + intercepted API answers, no backend).

Scenes: the conversation with every kind of entry (a message that waits for its reply, a seen one, an answered one with
the Chief's reply, a question with option buttons, a proposal that needs a fresh confirmation, an attachment), answering
a question by button, approving the proposal (the confirming route is used), the held message that looks like a key
("Use the credential mask?" / "Send anyway"), the German page, a member whose writing is switched off and a Chief that is
off. Every scene is photographed and measured with scripts/layout_check.py. Extra assertions: the open message is
marked, the composer sits above the bottom bar on the phone and never covers the last message, tap targets are at
least 44 px on the phone, no raw text or catalog keys, a held message is not sent, "Send anyway" sends it forced.
Exit 1 on a failed assertion, raw text or open layout findings.
Run (after `cd frontend && npm run build`):
  python3 scripts/chat_rundgang.py --out OUT [--breiten 390,1512] [--farben hell,dunkel] [--engine webkit|chromium] [--dist DIR]
"""
import argparse
import datetime
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = next((r for r in (os.environ.get("REPO"), os.getcwd(), os.path.dirname(HERE))
             if r and os.path.isfile(os.path.join(r, "scripts", "layout_check.py"))), os.path.dirname(HERE))
sys.path[:0] = [HERE, os.path.join(ROOT, "scripts")]
import errors_rundgang as base  # noqa: E402  (fixtures)
import layout_check  # noqa: E402
import update_rundgang as upd  # noqa: E402  (static server, dist lookup)
import demo_world as world  # noqa: E402  (one demo world for all pictures)

KEYLIKE = "".join(["gh", "p_", "Ab1" * 8])      # a credential look-alike, assembled at run time
PNG = ("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==")


def ts(minutes):
    return (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")


def human(i, text, state, minutes, open_=True, atts=None, by="demo"):
    return {"id": i, "author": "human", "by": by, "kind": "text", "text": text, "reply_to": None, "state": state, "at": ts(minutes),
            "seen_at": None, "answered_at": None, "open": open_, "attachments": atts or []}


def chief(i, text, reply_to, minutes):
    return {"id": i, "author": "chief", "by": "Chief", "kind": "text", "text": text, "reply_to": reply_to, "state": None, "at": ts(minutes),
            "seen_at": None, "answered_at": None, "open": False, "attachments": []}


QUESTION = {"id": 5, "author": "chief", "by": "Chief", "kind": "question", "text": "Should the checkout get its own task or ride along with the cart?",
            "reply_to": None, "state": None, "at": ts(-9), "seen_at": None, "answered_at": None, "open": False, "attachments": [],
            "card": {"id": 1, "options": ["Own task", "Ride along"], "state": "open", "answer": None, "answered_by": None}}
PROPOSAL = {"id": 6, "author": "chief", "by": "Chief", "kind": "proposal", "text": "The cart is the next step of the shop plan.",
            "reply_to": None, "state": None, "at": ts(-8), "seen_at": None, "answered_at": None, "open": False, "attachments": [],
            "card": {"id": 1, "action": "task", "state": "pending", "reason": "The cart is the next step of the shop plan.", "critical": True,
                     "summary": "demo-app: Add a shopping cart", "decided_by": None}}
FILE = {"id": 11, "name": "cart-notes.txt", "mime": "text/plain", "size": 1843, "image": False, "url": "/api/firm/chat/attachments/11"}
IMG = {"id": 12, "name": "cart-sketch.png", "mime": "image/png", "size": 4102, "image": True, "url": "/api/firm/chat/attachments/12"}


def messages():
    return [
        human(1, "Please look at the cart bug in the shop and tell me what it needs.", "answered", -30, open_=False, atts=[FILE]),
        chief(2, "The cart loses items after a reload. It needs a small fix in the storage code; I will queue it.", 1, -28),
        human(3, "Thanks. Is the checkout translated as well?", "seen", -20),
        human(4, "One more thing: keep the colours of the sketch.", "sent", -18, atts=[IMG]),
        QUESTION, PROPOSAL,
    ]


def view(msgs, mode="observer", state="thinking", can_write=True, is_admin=True, member_write=True):
    return {"messages": msgs, "unread": 0, "open": len([m for m in msgs if m["author"] == "human" and m["open"]]), "can_write": can_write,
            "is_admin": is_admin, "member_write": member_write, "state": state, "mode": mode, "modes": ["off", "observer", "leading"],
            "killed": False,
            "chief": {"set_up": True, "provider": "claude", "model": "claude-opus-5-5", "effort": "high",
                      "models": [{"id": "claude-opus-5-5", "label": "Opus 5.5"}, {"id": "claude-sonnet-5-5", "label": "Sonnet 5.5"}],
                      "efforts": ["low", "medium", "high"]},
            "limits": {"text": 4000, "attachments": 3, "bytes": 2097152,
                       "types": ["application/json", "image/gif", "image/jpeg", "image/png", "image/webp", "text/csv", "text/markdown", "text/plain"]}}


def find_dist(arg):
    for d in (arg, os.path.join(ROOT, "frontend", "dist"), os.environ.get("RUNDGANG_BEILAGE"), HERE, "/beilage"):
        if d and os.path.isfile(os.path.join(d, "index.html")):
            return d
    sys.exit("no built UI found: run `cd frontend && npm run build` or pass --dist")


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
    srv = upd.serve(find_dist(a.dist))
    root = "http://127.0.0.1:%d" % srv.server_address[1]
    problems, findings, browsers = [], [], set()
    widths = [int(x) for x in a.breiten.split(",")]
    schemes = a.farben.split(",")
    png = __import__("base64").b64decode(PNG)
    with sync_playwright() as pw:
        for farbe in schemes:
            for b in widths:
                eng_name = a.engine or ("webkit" if b <= 500 else "chromium")
                browsers.add(eng_name)
                br = getattr(pw, eng_name).launch()
                opts = dict(viewport={"width": b, "height": 844 if b <= 500 else int(os.environ.get("RUNDGANG_HOEHE", "900"))},
                            color_scheme="dark" if farbe == "dunkel" else "light", reduced_motion="reduce")
                if b <= 500:
                    opts.update(is_mobile=True, has_touch=True, device_scale_factor=2)
                cx = br.new_context(**opts)
                cx.add_init_script("localStorage.setItem('aiw_onboarded','1')")
                sent = []

                def page(chat_view, role="admin"):
                    p = cx.new_page()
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
                            return js(200, chat_view)
                        if path == "/api/firm/chat/work":      # the Chief home side panel (docs/chief-central.md)
                            return js(200, {"slots": {"max": world.SLOTS_MAX, "busy": world.BUSY, "waiting": world.WAITING_FOR_SLOT,
                                                    "runs": [{"slot": i + 1, "thread": r[0], "project": "demo-shop", "project_name": r[2],
                                                              "title": r[1], "model": r[3], "model_label": r[4], "role": r[5],
                                                              "started_at": ts(-r[6])} for i, r in enumerate(world.RUNS)]},
                                            "recent": [], "waiting": {"questions": world.OPEN_QUESTIONS, "proposals": world.OPEN_PROPOSALS,
                                                                      "messages": world.OPEN_MESSAGES}, "mode": chat_view["mode"],
                                            "budget": {"daily": 20, "left": 20}})
                        if path == "/api/firm/chat/read":
                            return js(200, {"upto": 0, "unread": 0})
                        if path == "/api/firm/chat/messages":
                            body = json.loads(r.request.post_data or "{}")
                            sent.append((path, body))
                            if KEYLIKE in body.get("text", "") and not body.get("force"):
                                return js(409, {"error": "This looks like a key.", "looks_secret": True, "rules": ["github-token"]})
                            return js(201, {"message": human(20, body.get("text", ""), "sent", 0), "event": 1})
                        if path.startswith("/api/firm/chat/attachments/"):
                            return r.fulfill(status=200, content_type="image/png", body=png)
                        if path.startswith("/api/firm/chat/questions/") or path.startswith("/api/firm/chat/proposals/") \
                                or path.startswith("/api/firm/chief/"):
                            sent.append((path, json.loads(r.request.post_data or "{}")))
                            return js(200, {"ok": True})
                        st, data = get(path)
                        r.fulfill(status=st, content_type="application/json", body=json.dumps(data))
                    p.route("**/api/**", route)
                    return p

                def shot(p, name):
                    p.wait_for_timeout(700)
                    p.evaluate("document.getAnimations().forEach(a => { try { if (a.effect && a.effect.getTiming().iterations !== Infinity) a.finish() } catch (e) {} })")
                    p.wait_for_timeout(100)
                    p.screenshot(path=os.path.join(a.out, "%s-%d-%s.png" % (name, b, farbe)))
                    txt = p.inner_text("body")
                    for bad in ("Failed to fetch", "HTTP ", "undefined", "NaN", "[object", '{"', "thread_id", "looks_secret"):
                        if bad in txt:
                            problems.append("%s %d %s: raw text %r" % (name, b, farbe, bad))
                    key = re.search(r"\b(?:chat|nav|firm|err|app|confirm)\.[a-z][A-Za-z.]+", txt)
                    if key:
                        problems.append("%s %d %s: raw catalog key %r" % (name, b, farbe, key.group(0)))
                    for f in layout_check.measure(p, b, eng_name, farbe):
                        f["element"] = "%s: %s" % (name, f.get("element", ""))
                        findings.append(f)

                def box(p, selector):
                    return p.evaluate("(s) => { const e = document.querySelector(s); if (!e) return null; const r = e.getBoundingClientRect(); return {top: r.top, bottom: r.bottom, left: r.left, right: r.right, h: r.height} }", selector)

                def small(p, selector):
                    return p.evaluate("(s) => [...document.querySelectorAll(s)].filter(e => e.offsetParent !== null).map(e => ({t: (e.innerText || e.getAttribute('aria-label') || '').slice(0, 20), h: Math.round(e.getBoundingClientRect().height), w: Math.round(e.getBoundingClientRect().width)})).filter(x => x.h < 44)", selector)

                # 1. the conversation
                p = page(view(messages()))
                p.goto(root + "/#/chat")
                p.wait_for_selector(".chatlist [data-id]")
                p.wait_for_selector("[data-card=proposal]")
                if p.locator("[data-author=human][data-open=true]").count() != 2:
                    problems.append("conversation %d %s: open messages not marked (%d)" % (b, farbe, p.locator("[data-author=human][data-open=true]").count()))
                if p.locator("[data-msg-state=answered]").count() != 1 or p.locator("[data-msg-state=seen]").count() != 1:
                    problems.append("conversation %d %s: message states not drawn" % (b, farbe))
                if "Waiting for a reply" not in p.inner_text("[data-id='3']"):
                    problems.append("conversation %d %s: waiting marker missing on message 3" % (b, farbe))
                if not p.locator(".chatquote").count():
                    problems.append("conversation %d %s: reply does not show what it answers" % (b, farbe))
                if p.locator("[data-chat-state=thinking]").count() != 1:
                    problems.append("conversation %d %s: state line missing" % (b, farbe))
                if b <= 500:
                    comp, nav = box(p, ".chatcomposer"), box(p, ".bottomnav")
                    if comp and nav and comp["bottom"] > nav["top"] + 1:
                        problems.append("conversation %d %s: composer (bottom %d) covers the bottom bar (top %d)" % (b, farbe, comp["bottom"], nav["top"]))
                    bad = small(p, ".chatcomposer .btn, .chatcomposer textarea, [data-card] .btn, .chatchip select, .chatcheck")
                    if bad:
                        problems.append("conversation %d %s: tap targets under 44 px %r" % (b, farbe, bad))
                p.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                p.wait_for_timeout(300)
                lastb, comp = box(p, ".chatlist > li:last-child"), box(p, ".chatcomposer")
                if lastb and comp and b <= 500 and lastb["bottom"] > comp["top"] + 1:
                    problems.append("conversation %d %s: the composer covers the last entry (%d > %d)" % (b, farbe, lastb["bottom"], comp["top"]))
                p.evaluate("window.scrollTo(0, 0)")
                shot(p, "01-conversation")

                p.locator("[data-card=proposal]").scroll_into_view_if_needed()
                p.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                shot(p, "02-cards")

                # 2. answer the question by button, approve the critical proposal on the confirming route
                p.locator("[data-card=question] .btn", has_text="Own task").click()
                p.wait_for_timeout(300)
                if not any(x[0] == "/api/firm/chat/questions/1/answer" and x[1].get("answer") == "Own task" for x in sent):
                    problems.append("question %d %s: answer not sent (%r)" % (b, farbe, sent))
                p.locator("[data-card=proposal] .btn.primary").click()
                p.wait_for_timeout(300)
                if not any(x[0] == "/api/firm/chat/proposals/1/approve" for x in sent):
                    problems.append("proposal %d %s: critical approval did not use the confirming route (%r)" % (b, farbe, sent))
                p.locator("[data-card=proposal] .btn.ghost").click()
                p.wait_for_timeout(300)
                if not any(x[0] == "/api/firm/chief/proposals/1/decide" and x[1].get("approve") is False for x in sent):
                    problems.append("proposal %d %s: reject not sent" % (b, farbe))
                p.close()

                # 3. a message that looks like a key is held, "send anyway" sends it forced
                sent.clear()
                p = page(view(messages()))
                p.goto(root + "/#/chat")
                p.wait_for_selector(".chatcomposer textarea")
                p.fill(".chatcomposer textarea", "my key is " + KEYLIKE)
                p.locator(".chatcomposer button[type=submit]").click()
                p.wait_for_selector("[data-hold=secret]")
                if "Use the credential mask?" not in p.inner_text("[data-hold=secret]"):
                    problems.append("secret %d %s: warning text missing" % (b, farbe))
                if len(sent) != 1 or sent[0][1].get("force"):
                    problems.append("secret %d %s: first send must not be forced (%r)" % (b, farbe, sent))
                if b <= 500:
                    bad = small(p, "[data-hold=secret] .btn")
                    if bad:
                        problems.append("secret %d %s: tap targets under 44 px %r" % (b, farbe, bad))
                shot(p, "03-secret-hold")
                p.locator("[data-hold=secret] .btn.ghost").click()
                p.wait_for_function("document.querySelectorAll('[data-hold=secret]').length === 0")
                if not (len(sent) == 2 and sent[1][1].get("force") is True):
                    problems.append("secret %d %s: send anyway did not send forced (%r)" % (b, farbe, sent))
                p.close()

                # 4. a plain message goes out as typed; an oversized or wrong attachment is refused in the page
                sent.clear()
                p = page(view(messages()))
                p.goto(root + "/#/chat")
                p.wait_for_selector(".chatcomposer textarea")
                p.fill(".chatcomposer textarea", "Please start with the cart.")
                p.locator(".chatcomposer button[type=submit]").click()
                p.wait_for_timeout(400)
                if not (len(sent) == 1 and sent[0][1].get("text") == "Please start with the cart." and not sent[0][1].get("force")):
                    problems.append("send %d %s: plain message (%r)" % (b, farbe, sent))
                p.set_input_files(".chatcomposer input[type=file]", files=[{"name": "tool.exe", "mimeType": "application/octet-stream", "buffer": b"MZ"}])
                p.wait_for_selector(".chatcomposer .chaterr")
                p.set_input_files(".chatcomposer input[type=file]", files=[{"name": "log.txt", "mimeType": "text/plain", "buffer": b"hello"}])
                p.wait_for_selector(".chatpend")
                shot(p, "04-attachment-pending")
                p.close()

                # 5. German
                p = page(view(messages()))
                p.goto(root + "/#/chat")
                p.wait_for_selector(".chatlist [data-id]")
                if b <= 500:
                    p.locator("[data-hdr=menu]").click()
                    p.select_option(".hdrsheet select.langsel", "de")
                    p.keyboard.press("Escape")
                else:
                    p.select_option("select.langsel", "de")
                p.wait_for_selector("text=Dein Chef")
                german = p.inner_text("body")
                for en in ("Waiting for a reply", "Question", "Proposal", "Send", "Approve", "Reject", "Your Chief"):
                    if re.search(r"\b%s\b" % re.escape(en), german):
                        problems.append("german %d %s: English text %r" % (b, farbe, en))
                for need in ("Wartet auf Antwort", "Frage", "Vorschlag", "Freigeben", "Ablehnen"):
                    if need not in german:
                        problems.append("german %d %s: %r missing" % (b, farbe, need))
                shot(p, "05-german")
                p.evaluate("localStorage.setItem('aiw_lang', 'en')")
                p.close()

                # 6. a member while writing is switched off: reads, cannot write
                p = page(view(messages(), can_write=False, is_admin=False, member_write=False), role="member")
                p.goto(root + "/#/chat")
                p.wait_for_selector(".chatreadonly")
                if p.locator(".chatcomposer textarea").count() or p.locator("[data-card] .btn").count():
                    problems.append("member %d %s: write controls shown" % (b, farbe))
                if p.locator(".chatchip select").count():
                    problems.append("member %d %s: admin chips shown" % (b, farbe))
                shot(p, "06-member-readonly")
                p.close()

                # 7. the Chief is off
                p = page(view([], mode="off", state="off"))
                p.goto(root + "/#/chat")
                p.wait_for_selector(".chatempty")
                if not p.locator(".chatreadonly").count():
                    problems.append("off %d %s: no note that the Chief is off" % (b, farbe))
                shot(p, "07-off")
                p.close()
                cx.close()
                br.close()
    srv.shutdown()
    data = layout_check.report(findings, [], widths, ["light" if s == "hell" else "dark" for s in schemes],
                               sorted(browsers), "chat view (fixture)")
    layout_check.write(data, a.out)
    print(data["line"])
    print("PROBLEMS:", problems or "none")
    return 1 if problems or data["open"] else 0


if __name__ == "__main__":
    sys.exit(main())
