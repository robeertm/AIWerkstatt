"""Walk-through of the whole app on small phones (fixture + intercepted API answers, no backend).

Drives the BUILT UI at real phone sizes (375x812 and 320x568: touch, device pixel ratio 3 and 2, WebKit; wider sizes use
Chromium) through every view and every overlay, with the firm switch on (all areas) and off (the plain app). It is the
inventory tool for "the app is bad on a small phone" and the permanent regression guard for it.

Per scene (width x colour scheme x firm switch) it measures:
  * scripts/layout_check.py (overflow, clipping, tap targets, raw identifiers, ...),
  * own checks: text_too_small (< 11 px), tap_too_small (< 44 px and not already in the layout check), header_too_tall
    (header + banners above the content > 25 % of the screen), bottom_nav_covers_content, js_error, raw_text.
Per overlay (menu, sheets, dialogs, file browser, live log, confirm dialog, ...) the "background must stay put" probe:
  scrolls_behind        the page moves (programmatic scroll, wheel over the backdrop, wheel chaining at the end of the panel)
                        or is still scrollable while the overlay is open
  background_not_inert  what lies behind is neither inside an [inert] subtree nor aria-hidden
  focus_outside         the focus is not inside the overlay after it opened
  panel_too_tall        the panel is taller than the visible screen without scrolling inside
  panel_clipped         its close button lies outside the screen
  overlay_overflow_x    the panel is wider than the screen
  no_escape             Escape does not close a dismissable overlay
  scroll_not_restored   the page is not where it was before the overlay opened
  focus_not_restored    the focus did not return to the opener
Overlay roots are found as `.scrim, .liveoverlay, [data-overlay]`; the panel is the first element child (the live log
is its own panel). Overlays that cannot be reached with fixtures are listed as "not_reached" with the reason.

Run (after `cd frontend && npm run build`):
  python3 scripts/phone_rundgang.py --out OUT [--breiten 375,320] [--farben hell,dunkel] [--firm on,off] [--only TEXT]
                                    [--dist DIR] [--engine webkit|chromium]
Also runs copied flat into a walk-through stage (the helper walk-throughs and a flat copy of the built UI next to it).
Result: OUT/*.png, OUT/layout_findings.json (LAYOUT line), OUT/phone_findings.json (PHONE line); exit 1 on any finding.
"""
import argparse
import copy
import json
import os
import sys
import time
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = next((r for r in (os.environ.get("REPO"), os.getcwd(), os.path.dirname(HERE))
             if r and os.path.isfile(os.path.join(r, "scripts", "layout_check.py"))), os.path.dirname(HERE))
sys.path[:0] = [HERE, os.path.join(ROOT, "scripts")]
import book_rundgang as bk  # noqa: E402
import chat_rundgang as ch  # noqa: E402
import chief_home_rundgang as chh  # noqa: E402  (the Chief home: chat with work per message, panel)
import updates_rundgang as uw  # noqa: E402  (the updates view: watched containers, runs)
import company_rundgang as co  # noqa: E402
import errors_rundgang as base  # noqa: E402
import flow_rundgang as fl  # noqa: E402
import issues_rundgang as iss  # noqa: E402
import knowledge_rundgang as kn  # noqa: E402
import layout_check  # noqa: E402
import plans_rundgang as pl  # noqa: E402
import quota_rundgang as qt  # noqa: E402
import releases_rundgang as rl  # noqa: E402
import reports_rundgang as rp  # noqa: E402
import update_rundgang as upd  # noqa: E402

FORMAT = "phone-findings/1"
HEIGHTS = {375: 812, 320: 568}
SCALES = {375: 3, 320: 2}
AREAS = ("book", "flow", "capacity", "quota", "register", "audit", "events", "accounts", "update_watch", "trains", "tiers",
         "plans", "chief", "knowledge", "issues", "reports", "notify")
OVERLAY_SEL = ".scrim, .liveoverlay, [data-overlay]"
BAD_TEXT = ("Failed to fetch", "undefined", "NaN", "[object", '{"')
PNG = ch.PNG
SECURITY = {"on": True, "csrf": False, "must_enroll": True, "enroll_deadline": None, "passkey_possible": False,
            "factors": {"totp": False, "passkeys": 0, "recovery_left": 0}}

# ----------------------------------------------------------------------------------------------------------- fixtures


def projects():
    out = []
    for i in range(12):
        p = dict(base.PROJ, id="demo-app" if i == 0 else "demo-%d" % i, name="Demo app" if i == 0 else "Demo project %d" % i,
                 threads=3, descr="A small fixture project with a longer description to see how the card wraps")
        out.append(p)
    return out


def thread_summaries():
    st = ["done", "working", "failed", "queued"]
    return [{"id": i + 1, "title": "Task number %d: tidy up the settings page and the order list" % (i + 1), "status": st[i % 4],
             "snippet": "A short note of what the agent did last.", "created_at": "2026-11-30T10:%02d:00" % i} for i in range(10)]


def thread_detail():
    tl = []
    for i in range(7):
        tl.append({"id": "u%d" % i, "type": "user", "author": "demo", "text": "Please change the page so that it reads better on a phone (%d)." % i,
                   "created_at": "2026-11-30T10:%02d:00" % i})
        tl.append({"id": "a%d" % i, "type": "agent", "author": "agent", "text": "Done (%d): I moved the buttons below the text and made the list one column wide." % i,
                   "created_at": "2026-11-30T10:%02d:30" % i})
    return {"id": 1, "title": "Build the page", "status": "working", "project_id": "demo-app", "live_port": None, "live_url": None,
            "live_ready": True, "timeline": tl, "session": {"alive": True, "ctx_pct": 55, "compacting": False}}


def providers():
    model = {"id": "claude-sonnet-5-5", "label": "Sonnet 5.5", "context_window": 200000}
    return [{"id": "claude", "label": "Claude", "models": [model], "default_model": model["id"], "efforts": ["low", "high"],
             "auth_modes": ["oauth", "api_key"], "key_help_url": "", "key_help": "", "connected": True, "available": True, "credential": None},
            {"id": "openai", "label": "OpenAI", "models": [model], "default_model": model["id"], "efforts": [],
             "auth_modes": ["api_key"], "key_help_url": "", "key_help": "", "connected": False, "available": True, "credential": None}]


USERS = [{"name": "demo", "role": "admin", "emoji": "🙂"}, {"name": "maker", "role": "member", "emoji": "🧑", "must_change": 1},
         {"name": "visitor", "role": "member", "emoji": "👀"}]
FILES = {"": [{"name": "src", "dir": True, "size": 0, "mtime": 1}, {"name": "README.md", "dir": False, "size": 400, "mtime": 1},
              {"name": "logo.png", "dir": False, "size": 400, "mtime": 1},
              ] + [{"name": "notes-%02d.txt" % i, "dir": False, "size": 100, "mtime": 1} for i in range(14)]}
README = "\n".join("Line %d of the read-me file, long enough to wrap on a small phone screen when it is shown." % i for i in range(40))


class State:
    """What the fixtures answer right now (one per browser context)."""

    def __init__(self, firm, widths):
        self.firm = firm
        self.must_change = False
        self.security = False
        self.logged_out = False
        self.second = False
        self.confirm = False
        self.reports = {"2026-12-02": rp.report("2026-12-02"), "2026-12-01": rp.report("2026-12-01")}
        self.docs = copy.deepcopy(kn.ORIG)
        kn.DOCS.clear()
        kn.DOCS.update(self.docs)
        self.plans = pl.view()


def me(st):
    if st.logged_out:
        return {"logged_in": False, "users": [{"name": "demo", "emoji": "🙂"}, {"name": "maker", "emoji": "🧑"}]}
    data = json.loads(json.dumps(base.ADMIN))
    if st.must_change:
        data["user"]["must_change"] = 1
    features = [{"key": k, "title": k, "purpose": "", "label_key": "firm.feature." + k, "env": "X", "enabled": True} for k in AREAS]
    data["firm"] = {"on": st.firm, "env": "AIWERKSTATT_FIRM", "features": features if st.firm else []}
    if st.security:
        data["security"] = SECURITY
    return data


def answer(st, method, path, query, body, headers):
    """-> (status, data) or (status, bytes, content type) for the intercepted /api paths."""
    book = bk.book_answers()
    seg = path.split("/")
    if path == "/api/me":
        return 200, me(st)
    if path == "/api/login" and method == "POST":
        return 200, {"second_factor": {"methods": ["totp"]}}
    if path == "/api/me/factors":
        return 200, {"totp": {"on": False}, "passkeys": [], "recovery_left": 0, "password_set": False}
    if path == "/api/users":
        return 200, {"users": USERS}
    if path == "/api/security/settings":
        return 200, {"require_admin_2fa": False}
    if path == "/api/providers":
        return 200, {"providers": providers()}
    if path == "/api/usage":
        t = {"tokens": 123456, "cost": 0, "runs": 12}
        return 200, {"total": t, "today": {"tokens": 4200, "cost": 0, "runs": 2},
                     "by_provider": [{"provider": "claude", "tokens": 100000, "cost": 0, "runs": 10}]}
    if path == "/api/planlimit":
        return 200, {"available": False}
    if path == "/api/model-usage":
        return 200, {"available": False, "total": 0, "auto_total": 0, "rows": []}
    if path == "/api/update":
        return 200, upd.UPDATE
    if path == "/api/update/status":
        return 200, {"phase": None, "running": 0, "waiting": 0, "last": None}
    if path == "/api/projects":
        return 200, {"projects": projects(), "me": "demo"}
    if len(seg) == 4 and seg[:3] == ["", "api", "projects"]:
        pr = next((p for p in projects() if p["id"] == seg[3]), projects()[0])
        return 200, {"project": pr, "threads": thread_summaries(), "publish": {}}
    if path.startswith("/api/projects/") and path.endswith("/files/raw"):
        name = query.split("path=")[-1]
        if name.endswith("png"):
            return 200, __import__("base64").b64decode(PNG), "image/png"
        return 200, README.encode(), "text/plain"
    if path.startswith("/api/projects/") and path.endswith("/files"):
        return 200, {"available": True, "path": "", "entries": FILES[""]}
    if path == "/api/threads/1":
        return 200, thread_detail()
    if path == "/api/threads/1/comment" and method == "POST":
        if st.confirm and "x-confirm" not in headers:
            return 403, {"confirm_required": True, "purpose": "comment"}
        return 200, {"ok": True}
    if path.startswith("/api/threads/") and path.endswith("/live"):
        first = "offset=0" in query
        return 200, co.LIVE if first else dict(co.LIVE, entries=[])
    if path == "/api/confirm/begin":
        return 200, {"id": "c1", "methods": ["totp"], "passkey": None}
    if not st.firm and path.startswith("/api/firm"):
        return 404, {"error": "off"}
    # ---- company, flow, capacity, quota
    if path == "/api/firm":
        return 200, co.firm()
    if path == "/api/firm/related":
        return 200, {"items": [{"name": "Docs", "url": "https://example.invalid", "health_url": ""}], "can_edit": True,
                     "apps": [{"name": "Docs", "url": "https://example.invalid", "health": "up"}]}
    if path == "/api/firm/flow":
        return 200, fl.flow()
    if path == "/api/firm/capacity":
        return 200, fl.capacity()
    if path == "/api/firm/quota":
        return 200, qt.QUOTA
    if path == "/api/firm/tiers":
        return 200, qt.tiers()
    if path in ("/api/firm/register",):
        return 404, {"error": "nope"}
    # ---- updates view
    if path == "/api/firm/update-watch":
        return 200, uw.watch()
    if path.startswith("/api/firm/update-watch/runs/"):
        return 200, uw.protocol(seg[-1])
    # ---- chat
    if path == "/api/firm/chat":
        return 200, chh.chat_view(setup=False)
    if path == "/api/firm/chat/work":
        return 200, chh.work_view()
    if path == "/api/firm/chat/read":
        return 200, {"upto": 0, "unread": 0}
    if path.startswith("/api/firm/chat/attachments/"):
        return 200, __import__("base64").b64decode(PNG), "image/png"
    # ---- knowledge
    if path.startswith("/api/firm/knowledge"):
        sub = path[len("/api/firm/knowledge"):]
        q = dict(x.split("=", 1) for x in query.split("&") if "=" in x)
        from urllib.parse import unquote
        q = {k: unquote(v) for k, v in q.items()}
        if sub == "":
            return 200, kn.listing()
        if sub == "/search":
            return 200, {"results": []}
        if sub == "/doc":
            return (200, kn.doc_view(q["path"])) if q.get("path") in kn.DOCS else (404, {"error": "No document."})
        if sub == "/index":
            kind = q.get("kind")
            return 200, {"path": "INDEX.md", "kind": kind or None, "content": kn.index_text(kind)}
        if sub == "/revisions":
            return 200, {"path": q.get("path", ""), "revisions": []}
        return 404, {"error": "nope"}
    # ---- plans
    if path == "/api/firm/plans":
        return 200, st.plans
    plans = {p["name"]: p for p in st.plans["plans"]}
    if path.startswith("/api/firm/plans/") and len(seg) == 6 and seg[5] == "schedule" and seg[4] in plans:
        n = int(query.split("=")[1]) if query.startswith("slots=") else 2
        return 200, pl.schedule(plans[seg[4]], n)
    if path.startswith("/api/firm/plans/") and len(seg) == 6 and seg[5] == "diff" and seg[4] in plans:
        return 200, pl.compare(plans[seg[4]])
    # ---- issues
    if path == "/api/firm/issues":
        return 200, iss.listing()
    if path.startswith("/api/firm/issues/cases/") and method == "GET":
        cid = int(seg[-1])
        c = next(x for x in iss.CASES if x["id"] == cid)
        rep = {"forge": "forge.example", "user_id": c["reporter_id"], "login": c["reporter_login"], "trusted": c["reporter_trusted"], "alone": False,
               "note": "", "first_seen": iss.NOW - 90 * iss.H, "last_seen": iss.NOW - iss.H, "ledger": {"issue_opened": 1, "comment": 2}}
        extra = {}
        if cid == 2:
            extra = {"analysis": iss.ANALYSIS, "proofs": [iss.FAILED_PROOF], "proof": None, "analysis_mode": "trusted",
                     "footers": {"human": iss.FOOTER, "alone": iss.FOOTER}}
            c = dict(c, fix_path="src/cart.py", fix_pattern="total = sum(items)", proof_id=None, final_at=None)
        return 200, {"case": c, "reporter": rep, "tasks": [], "drafts": [iss.draft(7, 2, "Thanks, we look at it.")] if cid == 2 else [],
                     "ledger": iss.LEDGER, **extra, "may_act_alone": {s: False for s in ["analysis", "task", "build", "release", "reply", "close"]}}
    if path == "/api/firm/issues/reporters":
        return 200, {"reporters": iss.REPORTERS}
    if path == "/api/firm/issues/ledger":
        return 200, {"ledger": iss.LEDGER}
    # ---- releases
    if path == "/api/firm/releases":
        return 200, rl.document()
    # ---- reports and notifier
    if path == "/api/firm/reports":
        return 200, rp.listing(list(st.reports.values()))
    if path.startswith("/api/firm/reports/") and method == "GET":
        day = seg[-1]
        return (200, st.reports[day]) if day in st.reports else (404, {"error": "No such report."})
    if path == "/api/firm/notify":
        return 200, rp.notify_view()
    # ---- request book and decisions
    if path.startswith("/api/firm/requests") or path in ("/api/firm/decisions", "/api/firm/proposals"):
        return book(method, path + ("?" + query if query else ""), body)
    return base.answers(projects())(path)


def install_routes(page, root, st):
    def route(r):
        req = r.request
        path, _, query = req.url[len(root):].partition("?")
        body = {}
        if req.method in ("POST", "PUT") and req.post_data:
            try:
                body = json.loads(req.post_data)
            except ValueError:
                body = {}
        res = answer(st, req.method, path, query, body, {k.lower(): v for k, v in req.headers.items()})
        if len(res) == 3:
            return r.fulfill(status=res[0], content_type=res[2], body=res[1])
        r.fulfill(status=res[0], content_type="application/json", body=json.dumps(res[1]))
    page.route("**/api/**", route)


# ----------------------------------------------------------------------------------------------------------- browser JS

DESC_JS = r"""
const desc = (el) => {
  if (!el || !el.tagName) return '';
  let s = el.tagName.toLowerCase();
  const tid = el.getAttribute && el.getAttribute('data-testid');
  if (tid) s += '[' + tid + ']';
  else if (el.id) s += '#' + el.id;
  else if (typeof el.className === 'string' && el.className.trim()) s += '.' + el.className.trim().split(/\s+/)[0];
  return s.slice(0, 80);
};
const snip = (el) => ((el && (el.innerText || el.textContent)) || el.getAttribute('aria-label') || el.getAttribute('title') || '').replace(/\s+/g, ' ').trim().slice(0, 60);
const shown = (el) => { const r = el.getBoundingClientRect(); if (r.width < 1 || r.height < 1) return false;
  try { return el.checkVisibility({checkOpacity: true, checkVisibilityCSS: true}); } catch (e) { return getComputedStyle(el).visibility !== 'hidden'; } };
"""

OWN_JS = "(opt) => {" + DESC_JS + r"""
  const scope = opt.scope ? document.querySelector(opt.scope) : document.body;
  const out = [];
  const seen = new Set();
  const add = (kind, detail, key) => { const k = kind + '|' + key; if (seen.has(k)) return; seen.add(k);
    if (out.filter((o) => o.kind === kind).length < 10) out.push({kind, detail}); };
  // text below 11 px
  const walker = document.createTreeWalker(scope, NodeFilter.SHOW_TEXT);
  for (let n = walker.nextNode(); n; n = walker.nextNode()) {
    if (!n.nodeValue.trim()) continue;
    const el = n.parentElement;
    if (!el || el.closest('svg, script, style, option, noscript') || !shown(el)) continue;
    const fs = parseFloat(getComputedStyle(el).fontSize);
    if (fs < 11) add('text_too_small', desc(el) + ' ' + fs.toFixed(1) + ' px: "' + n.nodeValue.trim().slice(0, 40) + '"', desc(el) + fs);
  }
  // interactive elements below 44 x 44
  const SEL = 'a[href], button, input:not([type=hidden]), select, textarea, summary, [role=button], [role=tab], [role=link], [role=checkbox], [role=switch], [role=menuitem]';
  for (const el of scope.querySelectorAll(SEL)) {
    if (!shown(el)) continue;
    const cs = getComputedStyle(el);
    if (el.tagName === 'A' && cs.display === 'inline' && el.closest('p, li, span, td, dd, label')) continue;
    let target = el;
    if (el.tagName === 'INPUT' && /(checkbox|radio)/.test(el.type)) { const l = el.closest('label'); if (l) target = l; }
    const r = target.getBoundingClientRect();
    if (r.width < 2 || r.height < 2) continue;
    if (r.width < 43.5 || r.height < 43.5) {
      const text = snip(el);
      add('tap_too_small', desc(el) + ' "' + text + '" ' + Math.round(r.width) + ' x ' + Math.round(r.height) + ' px', desc(el) + '|' + text);
    }
  }
  return out;
}"""

LAYOUT_PAGE_JS = "() => {" + DESC_JS + r"""
  const vh = window.innerHeight, res = {};
  window.scrollTo(0, 0);
  const hdr = document.querySelector('.hdr');
  const content = document.querySelector('main, .wrap, .center');
  if (hdr && content) {
    const top = content.getBoundingClientRect().top;
    res.header = {top: Math.round(top), hdr: Math.round(hdr.getBoundingClientRect().height), vh};
  }
  const nav = document.querySelector('nav[data-nav=bottom]');
  const main = document.querySelector('main');
  if (nav && main && shown(nav)) {
    window.scrollTo(0, document.scrollingElement.scrollHeight);
    const navTop = nav.getBoundingClientRect().top;
    let worst = null, bottom = 0;
    for (const el of main.querySelectorAll('*')) {
      if (!shown(el) || getComputedStyle(el).position === 'fixed') continue;
      const r = el.getBoundingClientRect();
      if (r.bottom > bottom) { bottom = r.bottom; worst = el; }
    }
    res.nav = {navTop: Math.round(navTop), bottom: Math.round(bottom), el: worst ? desc(worst) + ' "' + snip(worst) + '"' : ''};
    window.scrollTo(0, 0);
  }
  return res;
}"""

ENSURE_JS = r"""() => {
  const se = document.scrollingElement;
  let padded = false;
  if (se.scrollHeight - window.innerHeight < 200) {
    const pad = document.createElement('div'); pad.id = 'probe-pad'; pad.style.cssText = 'height:1600px;width:1px';
    document.body.appendChild(pad); padded = true;
  }
  window.scrollTo(0, Math.floor((se.scrollHeight - window.innerHeight) / 2));
  let ref = null;
  for (const el of document.querySelectorAll('#root *')) {
    if (el.closest('.hdr, nav, .scrim, .liveoverlay, .banner')) continue;
    const r = el.getBoundingClientRect(), cs = getComputedStyle(el);
    if (r.top >= 0 && r.bottom <= window.innerHeight && r.height >= 16 && r.width >= 20 && !/fixed|sticky/.test(cs.position)
        && (el.innerText || '').trim().length > 0) { ref = el; break; }
  }
  window.__ref = ref;
  return {padded, y: window.scrollY, ref: ref ? Math.round(ref.getBoundingClientRect().top) : null, sh: se.scrollHeight, ih: window.innerHeight};
}"""

STATE_JS = r"""() => {
  const se = document.scrollingElement, b = getComputedStyle(document.body);
  return {y: window.scrollY, ref: window.__ref && window.__ref.isConnected ? Math.round(window.__ref.getBoundingClientRect().top) : null,
          doc: se.scrollHeight > window.innerHeight + 1 && b.position !== 'fixed', bodyPos: b.position, sh: se.scrollHeight, ih: window.innerHeight};
}"""

OVERLAY_JS = "(sel) => {" + DESC_JS + r"""
  const list = [...new Set([...document.querySelectorAll(sel)])].filter((e) => e.getClientRects().length);
  const root = list[list.length - 1];
  if (!root) return null;
  const isLive = root.classList.contains('liveoverlay');
  const panel = isLive ? root : (root.firstElementChild || root);
  root.setAttribute('data-probe-top', '1');
  const r = panel.getBoundingClientRect();
  const vv = window.visualViewport, vh = vv ? vv.height : window.innerHeight;
  const cs = getComputedStyle(panel);
  const scrollable = /(auto|scroll)/.test(cs.overflowY) && panel.scrollHeight > panel.clientHeight + 1;
  const inner = !!panel.querySelector('*') && [...panel.querySelectorAll('*')].some((e) => /(auto|scroll)/.test(getComputedStyle(e).overflowY) && e.scrollHeight > e.clientHeight + 1);
  const close = [...panel.querySelectorAll('button, [role=button], a')].find((e) => /✕|×|close|cancel|schlie|abbrech/i.test((e.innerText || '') + ' ' + (e.getAttribute('aria-label') || '')));
  let closeRect = null;
  if (close) { const c = close.getBoundingClientRect(); closeRect = {top: c.top, bottom: c.bottom, left: c.left, right: c.right}; }
  const behind = [];
  const inertOf = (el) => !!el.closest('[inert], [aria-hidden="true"]');
  const refs = [['content', window.__ref], ['header', document.querySelector('.hdr')], ['bottom nav', document.querySelector('nav[data-nav=bottom]')]];
  for (const [name, el] of refs) { if (el && el.isConnected && !root.contains(el) && !el.contains(root) && !inertOf(el)) behind.push(name); }
  const rootEl = document.getElementById('root');
  return {panel: {top: r.top, bottom: r.bottom, left: r.left, right: r.right, height: r.height, scrollable: scrollable || inner, scrollW: panel.scrollWidth, clientW: panel.clientWidth},
          vh, vw: window.innerWidth, ih: window.innerHeight, closeRect, notInert: behind, rootInert: rootEl ? inertOf(rootEl) : null, count: list.length,
          active: (() => { const a = document.activeElement; return {inside: !!a && root.contains(a), tag: a ? desc(a) : ''}; })(),
          pos: {panelTop: r.top, panelBottom: r.bottom, panelLeft: r.left, panelRight: r.right}};
}"""


# ----------------------------------------------------------------------------------------------------------- runner


class Ctx:
    """One browser context: width x scheme x firm switch."""

    def __init__(self, br, eng, width, scheme, firm, args, root, out, sink):
        self.br, self.eng, self.b, self.scheme, self.firm = br, eng, width, scheme, firm
        self.a, self.root, self.out, self.sink = args, root, out, sink
        self.n = 0
        self.st = State(firm == "on", width)
        opts = dict(viewport={"width": width, "height": HEIGHTS.get(width, 844 if width <= 500 else 900)},
                    color_scheme="dark" if scheme == "dunkel" else "light", reduced_motion="reduce")
        if width <= 500:
            opts.update(is_mobile=True, has_touch=True, device_scale_factor=SCALES.get(width, 2))
        self.cx = br.new_context(**opts)
        self.cx.add_init_script("localStorage.setItem('aiw_onboarded','1')")
        self.cx.set_default_timeout(25000)     # a loaded test machine answers slowly
        self.phone = width <= 500
        self.page_name = ""

    def add(self, kind, scene, detail):
        if kind == "tap_too_small" and self.b > 500:
            return        # 44 px is the touch rule of phone widths (like layout_check); a mouse needs less
        self.sink.findings.append({"kind": kind, "scene": scene, "width": self.b, "scheme": self.scheme, "firm": self.firm, "detail": detail})

    def page(self, scene):
        p = self.cx.new_page()
        install_routes(p, self.root, self.st)
        p.on("pageerror", lambda e: self.add("js_error", scene, str(e)[:240]))
        return p

    def settle(self, p):
        p.wait_for_timeout(600)
        p.evaluate("document.getAnimations().forEach(a => { try { if (a.effect && a.effect.getTiming().iterations !== Infinity) a.finish() } catch (e) {} })")
        p.wait_for_timeout(100)

    def shot(self, p, scene):
        self.n += 1
        name = "%02d-%s-%d-%s-firm-%s.png" % (self.n, scene, self.b, self.scheme, self.firm)
        p.screenshot(path=os.path.join(self.out, name), full_page=False)

    def go(self, p, hash_, ready):
        p.goto(self.root + "/" + hash_)
        if ready:
            p.wait_for_selector(ready, timeout=8000)

    # ---- a view
    def scene(self, name, hash_, ready, prep=None, st=None):
        if self.a.only and self.a.only not in name:
            return
        for k, v in (st or {}).items():
            setattr(self.st, k, v)
        p = self.page(name)
        try:
            try:
                self.go(p, hash_, ready)
            except Exception:  # noqa: BLE001 (one retry: a slow machine, not a defect)
                p.close()
                p = self.page(name)
                self.go(p, hash_, ready)
            if prep:
                prep(p)
            self.settle(p)
            self.measure(p, name)
        except Exception as e:  # noqa: BLE001 (one broken scene must not hide the others)
            self.add("scene_failed", name, (str(e).splitlines() or ["error"])[0][:240])
            try:
                self.shot(p, name)
            except Exception:  # noqa: BLE001
                pass
        finally:
            for k in (st or {}):
                setattr(self.st, k, False)
            p.close()

    def measure(self, p, name):
        self.shot(p, name)
        txt = p.inner_text("body")
        for bad in BAD_TEXT:
            if bad in txt:
                self.add("raw_text", name, "visible text contains %r" % bad)
        lay = layout_check.measure(p, self.b, self.eng, self.scheme)
        known = set()
        for f in lay:
            known.add('%s "%s"' % (f.get("element", ""), f.get("text", "")))
            f["element"] = "%s [%s/firm %s]: %s" % (name, self.scheme, self.firm, f.get("element", ""))
            self.sink.layout.append(f)
        for o in p.evaluate(OWN_JS, {"scope": None}):
            if o["kind"] == "tap_too_small" and (self.b > 500 or any(o["detail"].startswith(k) for k in known)):
                continue      # 44 px is the touch rule of phone widths (like layout_check); a mouse needs less
            self.add(o["kind"], name, o["detail"])
        res = p.evaluate(LAYOUT_PAGE_JS)
        h = res.get("header")
        if h and h["top"] > 0.25 * h["vh"]:
            self.add("header_too_tall", name, "header + banners take %d px of %d px (%.0f %%); the header itself is %d px" % (
                h["top"], h["vh"], 100.0 * h["top"] / h["vh"], h["hdr"]))
        nv = res.get("nav")
        if nv and nv["bottom"] > nv["navTop"] + 1:
            self.add("bottom_nav_covers_content", name, "after scrolling to the end the last content (%s) ends at %d px, the bar starts at %d px"
                     % (nv["el"], nv["bottom"], nv["navTop"]))

    # ---- an overlay
    def overlay(self, ov):
        name = ov["name"]
        if self.a.only and self.a.only not in name:
            return
        if ov.get("phone_only") and not self.phone:
            self.sink.not_reached.setdefault(name, "phone only: the element is not drawn at this width")
            return
        if ov.get("firm") and ov["firm"] != self.firm:
            return
        for k, v in ov.get("st", {}).items():
            setattr(self.st, k, v)
        t0 = time.time()
        p = self.page(name)
        n0, f0 = self.n, len(self.sink.findings)
        try:
            try:
                self.probe(p, ov)
            except Exception:  # noqa: BLE001 (one retry: a slow machine, not a defect)
                p.close()
                p = self.page(name)
                self.n = n0
                del self.sink.findings[f0:]
                self.probe(p, ov)
        except Exception as e:  # noqa: BLE001
            reason = (str(e).splitlines() or ["error"])[0][:200]
            self.add("overlay_not_opened", name, reason)
            self.sink.not_reached.setdefault(name, "could not be opened with the fixtures: " + reason)
            if os.environ.get("RUNDGANG_TRACE"):
                traceback.print_exc()
        finally:
            for k in ov.get("st", {}):
                setattr(self.st, k, False)
            p.close()
            self.sink.timings.append("%s %d %s %s: %.0f s" % (name, self.b, self.scheme, self.firm, time.time() - t0))

    def top(self, p):
        return p.evaluate(OVERLAY_JS, OVERLAY_SEL)

    def probe(self, p, ov):
        name = ov["name"]
        self.go(p, ov["hash"], ov["ready"])
        p.wait_for_timeout(500)
        pre = p.evaluate(ENSURE_JS)
        if pre["padded"]:
            self.sink.padded.add(name)
        # the opener: focused explicitly (WebKit does not focus a button on click), tagged for the focus check
        opener = None
        if ov.get("opener"):
            loc = p.locator(ov["opener"]).first
            # focus without scrolling: Playwright's focus()/click() scroll a sticky header "into view" first, the page
            # then jumps before the overlay opens and the restore check compares with a position nobody saw
            loc.evaluate("e => { e.focus({ preventScroll: true }); window.__opener = e }")
            opener = ov["opener"]
        pre["y"] = p.evaluate("window.scrollY")
        ov["open"](p)
        p.wait_for_selector(OVERLAY_SEL, state="attached", timeout=8000)
        if ov.get("after"):
            p.wait_for_selector(ov["after"], timeout=8000)
        self.settle(p)
        p.wait_for_timeout(300)
        info = self.top(p)
        if not info:
            raise RuntimeError("no overlay found after opening")
        self.shot(p, name)
        for o in p.evaluate(OWN_JS, {"scope": "[data-probe-top]"}):
            self.add(o["kind"], name, o["detail"])
        self.check_geometry(name, info)
        # 3d/3c focus (the focus may move a moment after the overlay appears)
        inside = info["active"]["inside"]
        for _ in range(6):
            if inside:
                break
            p.wait_for_timeout(100)
            inside = self.top(p)["active"]["inside"]
        if not inside:
            self.add("focus_outside", name, "after opening the focus is on %s, not inside the overlay" % self.top(p)["active"]["tag"])
        if info["notInert"]:
            self.add("background_not_inert", name, "not inert and not aria-hidden behind the overlay: %s" % ", ".join(info["notInert"]))
        self.scroll_probe(p, name, pre, info)
        # 3f close: Escape first
        p.evaluate("window.scrollTo(0, %d)" % pre["y"])
        before = self.top(p)["count"]
        p.keyboard.press("Escape")
        p.wait_for_timeout(500)
        after = p.evaluate(OVERLAY_JS, OVERLAY_SEL)
        closed = (after["count"] if after else 0) < before
        exempt = ov.get("exempt_escape")
        if not closed:
            if exempt:
                self.sink.exempt.append({"overlay": name, "check": "no_escape", "reason": exempt})
            else:
                self.add("no_escape", name, "Escape does not close the overlay")
            if ov.get("close"):
                ov["close"](p)
            else:
                btn = p.locator("[data-probe-top] button, [data-probe-top] [role=button]").filter(has_text=__import__("re").compile("✕|×|close|cancel", __import__("re").I))
                if btn.count():
                    btn.first.click()
            p.wait_for_timeout(500)
        if ov.get("no_restore"):
            return
        # a nested overlay (file preview over the file browser): the page stays locked until the last one closes
        for _ in range(3):
            left = p.evaluate(OVERLAY_JS, OVERLAY_SEL)
            if not left or not left.get("count"):
                break
            p.keyboard.press("Escape")
            p.wait_for_timeout(400)
        y = p.evaluate("window.scrollY")
        if abs(y - pre["y"]) > 2:
            self.add("scroll_not_restored", name, "the page was at %d px before, it is at %d px after closing" % (pre["y"], y))
        want = ov.get("restore_sel")
        if want:
            ok = p.evaluate("(s) => { const a = document.activeElement; return !!a && !!a.closest(s) }", want)
        elif opener:
            ok = p.evaluate("() => { const a = document.activeElement, o = window.__opener; return !!a && !!o && (a === o || o.contains(a)) }")
        else:
            ok = True
        if not ok:
            self.add("focus_not_restored", name, "after closing the focus is on %s instead of the opener" %
                     p.evaluate("(() => { const a = document.activeElement; return a ? a.tagName.toLowerCase() + (a.className ? '.' + String(a.className).split(' ')[0] : '') : 'nothing' })()"))

    def check_geometry(self, name, info):
        pn, vh, vw = info["panel"], info["vh"], info["vw"]
        if (pn["height"] > vh + 1 or pn["bottom"] > info["ih"] + 1 or pn["top"] < -1) and not pn["scrollable"]:
            self.add("panel_too_tall", name, "the panel is %d px high on a %d px screen (top %d, bottom %d) and does not scroll inside" % (
                pn["height"], vh, pn["top"], pn["bottom"]))
        c = info["closeRect"]
        if c and (c["top"] < -1 or c["bottom"] > info["ih"] + 1 or c["left"] < -1 or c["right"] > vw + 1):
            self.add("panel_clipped", name, "the close button lies at %d..%d px (screen height %d)" % (c["top"], c["bottom"], info["ih"]))
        if pn["left"] < -1 or pn["right"] > vw + 1 or pn["scrollW"] > pn["clientW"] + 1:
            self.add("overlay_overflow_x", name, "the panel spans %d..%d px on a %d px wide screen (content %d px, box %d px)" % (
                pn["left"], pn["right"], vw, pn["scrollW"], pn["clientW"]))

    def scroll_probe(self, p, name, pre, info):
        moved = []
        pn = info["panel"]

        def delta(label, action):
            s0 = p.evaluate(STATE_JS)
            try:
                action()
            except Exception as e:  # noqa: BLE001 (the wheel can be missing in a touch emulation)
                self.sink.notes.add("%s: %s" % (label, (str(e).splitlines() or ["error"])[0][:80]))
                return
            p.wait_for_timeout(150)
            s1 = p.evaluate(STATE_JS)
            if s0["ref"] is not None and s1["ref"] is not None and abs(s1["ref"] - s0["ref"]) > 1:
                moved.append("%s moved the page by %d px" % (label, s0["ref"] - s1["ref"]))
            elif s0["ref"] is None and abs(s1["y"] - s0["y"]) > 1:
                moved.append("%s moved the page by %d px" % (label, s1["y"] - s0["y"]))
        delta("window.scrollBy(300)", lambda: p.evaluate("window.scrollBy(0, 300)"))
        delta("scrollingElement.scrollTop += 300", lambda: p.evaluate("document.scrollingElement.scrollTop += 300"))
        vw, vh = info["vw"], info["ih"]
        if pn["top"] > 12:
            x, y = vw / 2, pn["top"] / 2
        elif pn["left"] > 6:
            x, y = pn["left"] / 2, vh / 2
        elif pn["right"] < vw - 6:
            x, y = (pn["right"] + vw) / 2, vh / 2
        elif pn["bottom"] < vh - 12:
            x, y = vw / 2, (pn["bottom"] + vh) / 2
        else:
            x, y = None, None

        def wheel(px, py, label, times=1):
            def act():
                p.mouse.move(px, py)
                for _ in range(times):
                    p.mouse.wheel(0, 600)
                    p.wait_for_timeout(80)
            delta(label, act)
        if self.eng == "webkit" and self.phone:
            self.sink.notes.add("wheel probes skipped: mobile WebKit has no mouse wheel (programmatic scrolling and the scrollable-document check still run)")
        elif x is not None:
            wheel(x, y, "wheel over the backdrop")
        else:
            self.sink.notes.add("%s: the panel fills the screen, no backdrop to put the wheel on" % name)
        if not (self.eng == "webkit" and self.phone):
            wheel((pn["left"] + pn["right"]) / 2, max(2, min(vh - 2, (pn["top"] + pn["bottom"]) / 2)), "wheel over the panel (chaining at its end)", 4)
        s = p.evaluate(STATE_JS)
        if s["doc"]:
            moved.append("the document is still scrollable (scroll height %d > %d px, body is %s)" % (s["sh"], s["ih"], s["bodyPos"]))
        if moved:
            self.add("scrolls_behind", name, "; ".join(moved))


class Sink:
    def __init__(self):
        self.findings, self.layout, self.not_reached, self.exempt = [], [], {}, []
        self.padded, self.notes, self.timings = set(), set(), []


# ----------------------------------------------------------------------------------------------------------- the tour

def via_header(c, label, after=None):
    """Open a header action: phone = menu button, then the entry; wide = the button in the row."""
    def open_(p):
        if c.phone:
            p.locator("[data-hdr=menu]").dispatch_event("click")
            p.wait_for_selector(".hdrsheet [role=dialog]")
            p.locator(".hdrsheet .menuitem").filter(has_text=label).first.click()
        else:
            p.locator(".hdrwide button").filter(has_text=label).first.dispatch_event("click")
    return open_


def overlays(c):
    menu = "[data-hdr=menu]" if c.phone else None
    wide = lambda text: ".hdrwide button:has-text('%s')" % text  # noqa: E731
    dialog = ".scrim:not(.hdrsheet):not(.moresheet), .liveoverlay"

    def hdr(label):
        return {"hash": "#/gallery", "ready": ".card", "opener": menu or wide(label), "open": via_header(c, label), "after": dialog}

    UPDATE_OPENER = ".banner button.btn.primary:visible"

    def click(sel, text=None):
        def open_(p):
            loc = p.locator(sel)
            if text:
                loc = loc.filter(has_text=text)
            loc.first.dispatch_event("click")
        return open_

    def help_(p):
        p.locator(".hdrphone button[aria-label=Help]" if c.phone else ".hdrwide button[aria-label=Help]").first.dispatch_event("click")

    def account(p):
        if c.phone:
            p.locator("[data-hdr=menu]").dispatch_event("click")
            p.wait_for_selector(".hdrsheet [role=dialog]")
            p.locator(".hdrsheet .menuitem").filter(has_text="demo").first.click()
        else:
            p.locator(".hdrwide button[title^='Account']").first.dispatch_event("click")

    def security(p):
        account(p)
        p.wait_for_selector(".scrim:not(.hdrsheet) input")
        p.locator(".scrim button").filter(has_text="Sign-in security").first.click()
        p.wait_for_selector(".scrim .sec")

    def files(p):
        p.locator("button.chip").filter(has_text="Files").first.dispatch_event("click")
        p.wait_for_selector(".filerow")

    def preview(p):
        files(p)
        p.locator(".filerow").filter(has_text="README.md").first.click()
        p.wait_for_selector("pre.code")

    def confirm(p):
        p.locator("textarea.area").fill("A follow up")
        p.locator("button.btn.primary").filter(has_text="Send").first.dispatch_event("click")
        p.wait_for_selector("[aria-label='Confirm this action'], .scrim .sec", timeout=8000)

    def live(p):
        p.locator("button.chip[aria-label='Full screen']").first.dispatch_event("click")

    def forced(p):
        pass

    out = [
        dict(name="overlay-header-menu", phone_only=True, hash="#/gallery", ready=".card", opener="[data-hdr=menu]",
             open=click("[data-hdr=menu]"), after=".hdrsheet [role=dialog]"),
        dict(name="overlay-more-sheet", phone_only=True, firm="on", hash="#/company", ready="[data-view=company]",
             opener="nav[data-nav=bottom] button", open=click("nav[data-nav=bottom] button"), after=".moresheet"),
        dict(hdr("Providers"), name="overlay-providers"),
        dict(hdr("Usage"), name="overlay-usage"),
        dict(hdr("Users"), name="overlay-users"),
        dict(hdr("demo"), name="overlay-account", open=account),
        dict(hdr("demo"), name="overlay-security", open=security, st={"security": True}, after=".scrim .sec"),
        dict(name="overlay-help", hash="#/gallery", ready=".card", opener=".hdrphone button[aria-label=Help]" if c.phone else wide("❔"),
             open=help_, after=dialog),
        dict(name="overlay-forced-pin", hash="#/gallery", ready=".scrim", st={"must_change": True}, open=forced, no_restore=True,
             exempt_escape="the forced PIN change cannot be dismissed (the person has to choose a PIN)"),
        # the update banner: the short text is the button on a phone, "What's new & update" on a wide screen
        dict(name="overlay-update", hash="#/gallery", ready=".card", opener=UPDATE_OPENER,
             open=click(UPDATE_OPENER), after=dialog),
        dict(name="overlay-files", hash="#/project/demo-app", ready=".card", opener="button.chip:has-text('Files')", open=files, after=".filerow"),
        dict(name="overlay-file-preview", hash="#/project/demo-app", ready=".card", opener="button.chip:has-text('Files')",
             open=preview, after="pre.code"),     # both close before the check: focus back on "Files"
        dict(name="overlay-live-fullscreen", hash="#/thread/1", ready=".livebox", opener="button.chip[aria-label='Full screen']",
             open=live, after=".liveoverlay"),
        dict(name="overlay-confirm", hash="#/thread/1", ready="textarea.area", opener="textarea.area", restore_sel="textarea.area, .btn", open=confirm,
             st={"confirm": True}, after=".scrim .sec",
             exempt_escape="the confirmation dialog is answered with its own Cancel button, never dismissed by accident",
             close=lambda p: p.locator(".scrim button").filter(has_text="Cancel").first.click()),
        dict(name="overlay-company-sheet", firm="on", hash="#/company", ready="[data-tile=busy]", opener="[data-tile=busy]",
             open=click("[data-tile=busy]"), after="[data-sheet]"),
        dict(name="overlay-company-kill", firm="on", hash="#/company", ready="[data-service=update-watch] .btn",
             opener="[data-service=update-watch] .btn", open=click("[data-service=update-watch] .btn"), after="form[role=dialog]"),
        dict(name="overlay-company-related", firm="on", hash="#/company", ready="[data-node=related] button.chip",
             opener="[data-node=related] button.chip", open=click("[data-node=related] button.chip"), after="form[role=dialog]"),
        dict(name="overlay-capacity", firm="on", hash="#/company/capacity", ready="[data-dept=build] [data-action=off]",
             opener="[data-dept=build] [data-action=off]", open=click("[data-dept=build] [data-action=off]"), after="form[role=dialog]"),
        dict(name="overlay-plans-ask", firm="on", hash="#/plans/settings-rework", ready="[data-action=approve]",
             opener="[data-action=approve]", open=click("[data-action=approve]"), after="form[role=dialog]"),
        dict(name="overlay-updates-apply", firm="on", hash="#/updates/i-ready", ready="[data-action=apply-now]",
             opener="[data-action=apply-now]", open=click("[data-action=apply-now]"), after="[data-confirm=apply]"),
        dict(name="overlay-updates-kill", firm="on", hash="#/updates", ready="[data-action=kill]",
             opener="[data-action=kill]", open=click("[data-action=kill]"), after="[role=dialog] input[type=password]"),
        dict(name="overlay-chief-settings", firm="on", hash="#/chat", ready=".chatgear", opener=".chatgear",
             open=click(".chatgear"), after="[data-sheet=chief] select"),
    ]
    return out


NOT_REACHED = [
    ("overlay-company-release-dialog", "the release approval is an inline panel in this build (scene releases-approve), not an overlay"),
    ("overlay-subscription-signin", "needs a running guided sign-in on the server (a provider with signin) - no fixture for its steps"),
    ("overlay-delete-and-stop-questions", "these are the browser's own confirm() boxes (thread stop, project delete, user removal): no page element to measure"),
]


def tour(c):
    on = c.firm == "on"
    if c.a.part == "overlays":
        on = False
        c.scene = lambda *a, **k: None
    # ---- sign-in screens
    c.scene("login", "", ".tiles", st={"logged_out": True})

    def pin_step(p):
        p.locator(".tile").first.click()
        p.wait_for_selector(".pinpad")
    c.scene("login-pin", "", ".tiles", prep=pin_step, st={"logged_out": True})

    def second_step(p):
        pin_step(p)
        p.locator(".pinpad .btn.key.primary").click()
        p.wait_for_selector("input[autocomplete=one-time-code]")
    c.scene("login-second-factor", "", ".tiles", prep=second_step, st={"logged_out": True})
    # ---- the plain views
    c.scene("gallery", "#/gallery", ".card")
    c.scene("project", "#/project/demo-app", ".card")
    c.scene("thread", "#/thread/1", ".livebox")
    if on:
        c.scene("company", "#/company", "[data-node=build]")
        c.scene("company-flow", "#/company/flow", "[data-flow], .flowfilters, .wrap")
        c.scene("company-capacity", "#/company/capacity", "[data-dept=build]")
        c.scene("company-quota", "#/company/quota", ".card")
        c.scene("company-decisions", "#/company/decisions", ".card")
        c.scene("company-requests", "#/company/requests", ".card")
        c.scene("chat", "#/chat", ".chatlist [data-id]")
        c.scene("knowledge", "#/knowledge", "[data-testid=knowledge-list] .rp-entry")
        c.scene("knowledge-doc", "#/knowledge/doc/memory/dark-mode.md", "[data-testid=knowledge-md]")
        c.scene("plans", "#/plans", "[data-plan]")
        c.scene("plans-detail", "#/plans/shop-q4", "[data-section=timeline]")
        c.scene("issues", "#/issues", ".card")
        c.scene("issues-case", "#/issues/case/2", ".card")
        c.scene("releases", "#/releases", "[data-repo]")

        def approve(p):
            p.locator("[data-repo=shop] [data-act=approve]").click()
            p.wait_for_selector("[data-act=approve-panel]")
        c.scene("releases-approve", "#/releases", "[data-repo=shop] [data-act=approve]", prep=approve)
        c.scene("updates", "#/updates", "[data-action=kill], .firmsoon")
        c.scene("reports", "#/reports", "[data-testid=report-list]")
        c.scene("reports-detail", "#/reports/2026-12-02", "[data-testid=report-detail] [data-section]")
        c.scene("reports-notifier", "#/reports/notifier", "[data-testid=notifier]")
    if c.a.part == "scenes":
        return
    for ov in overlays(c):
        if c.firm == "off" and ov["name"] not in ("overlay-header-menu", "overlay-providers", "overlay-files", "overlay-live-fullscreen",
                                                  "overlay-confirm", "overlay-help", "overlay-forced-pin"):
            continue
        c.overlay(ov)


def find_dist(arg):
    for d in (arg, os.path.join(ROOT, "frontend", "dist"), os.environ.get("RUNDGANG_BEILAGE"), HERE, "/beilage"):
        if d and os.path.isfile(os.path.join(d, "index.html")):
            return d
    sys.exit("no built UI found: run `cd frontend && npm run build` or pass --dist")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=os.environ.get("RUNDGANG_OUT"), required=not os.environ.get("RUNDGANG_OUT"))
    ap.add_argument("--dist", default="")
    ap.add_argument("--breiten", default="375,320")
    ap.add_argument("--farben", default="hell,dunkel")
    ap.add_argument("--firm", default="on,off")
    ap.add_argument("--only", default="", help="only scenes and overlays whose name contains this text")
    ap.add_argument("--part", default="all", help="scenes | overlays | all")
    ap.add_argument("--engine", default="", help="force webkit|chromium for all widths (default: webkit at phone width)")
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    from playwright.sync_api import sync_playwright
    srv = upd.serve(find_dist(a.dist))
    root = "http://127.0.0.1:%d" % srv.server_address[1]
    widths = [int(x) for x in a.breiten.split(",")]
    schemes = a.farben.split(",")
    firms = a.firm.split(",")
    sink, browsers = Sink(), set()
    with sync_playwright() as pw:
        for farbe in schemes:
            for b in widths:
                eng = a.engine or ("webkit" if b <= 500 else "chromium")
                try:
                    br = getattr(pw, eng).launch()
                except Exception as e:  # noqa: BLE001 (browser missing on this machine)
                    if a.engine or eng != "webkit":
                        raise
                    print("webkit not available (%s), using chromium" % str(e).splitlines()[0])
                    eng = "chromium"
                    br = pw.chromium.launch()
                browsers.add(eng)
                for firm in firms:
                    c = Ctx(br, eng, b, farbe, firm, a, root, a.out, sink)
                    t0 = time.time()
                    try:
                        tour(c)
                    finally:
                        c.cx.close()
                    print("done %d %s firm-%s in %.0f s" % (b, farbe, firm, time.time() - t0), flush=True)
                br.close()
    srv.shutdown()
    for name, why in NOT_REACHED:
        sink.not_reached.setdefault(name, why)
    layout = layout_check.report(sink.layout, [], widths, ["light" if s == "hell" else "dark" for s in schemes], sorted(browsers),
                                 "phone tour (fixture)")
    layout_check.write(layout, a.out)
    counts, by_width = {}, {}
    for f in sink.findings:
        counts[f["kind"]] = counts.get(f["kind"], 0) + 1
        by_width.setdefault(str(f["width"]), {}).setdefault(f["kind"], 0)
        by_width[str(f["width"])][f["kind"]] += 1
    data = {"format": FORMAT, "widths": widths, "counts": counts, "by_width": by_width, "findings": sink.findings,
            "not_reached": [{"overlay": k, "reason": v} for k, v in sorted(sink.not_reached.items())], "exempt": sink.exempt,
            "timings": sink.timings, "padded": sorted(sink.padded), "notes": sorted(sink.notes)}
    with open(os.path.join(a.out, "phone_findings.json"), "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    print(layout["line"])
    print("PHONE: findings %d (%s)" % (len(sink.findings), ", ".join("%s %d" % (k, v) for k, v in sorted(counts.items())) or "-"))
    for k, v in sorted(sink.not_reached.items()):
        print("NOT REACHED: %s: %s" % (k, v))
    problems = ["%s %s %d %s firm-%s: %s" % (f["kind"], f["scene"], f["width"], f["scheme"], f["firm"], f["detail"]) for f in sink.findings]
    print("PROBLEMS:", problems[:40] or "none")
    return 1 if sink.findings or layout["open"] else 0


if __name__ == "__main__":
    sys.exit(main())
