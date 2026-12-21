"""Scenes for the README pictures 01-17 (the classic app) in the one demo world (scripts/demo_world.py).

Fixture + intercepted API answers, no backend: the built UI (frontend/dist) is served statically. The version in every
picture is the one of pyproject.toml (demo_world.VERSION). Called by scripts/readme_images.py; can run alone:
  python3 scripts/readme_scenes.py --out DIR [--only 02,03]
Wide pictures: Chromium 1280 px (scale 2), phone pictures: WebKit 390 px (scale 2), light (--scheme dark: the same scenes with a "-dark" name suffix).
"""
import argparse
import datetime
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE]
import demo_world as world  # noqa: E402
import errors_rundgang as base  # noqa: E402  (static server, base fixtures)

NOW = time.time()


def iso(minutes_ago):
    return (datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None) - datetime.timedelta(minutes=minutes_ago)).strftime("%Y-%m-%dT%H:%M:%S")


MODEL = [{"id": "claude-opus-5-5", "label": "Opus 5.5 (strongest)", "context_window": 200000},
         {"id": "claude-sonnet-5-5", "label": "Sonnet 5.5", "context_window": 200000},
         {"id": "claude-haiku-5-5", "label": "Haiku 5.5 (fastest)", "context_window": 200000}]
PROJECTS = [
    ("demo-shop", "Demo shop", "🛒", "A small shop with a cart", "#7c6cf0", 3),
    ("habit-tracker", "Habit Tracker", "🌱", "Track daily habits and streaks", "#7c6cf0", 3),
    ("budget-buddy", "Budget Buddy", "💶", "Split bills, track shared costs", "#3b9ae1", 4),
    ("recipe-box", "Recipe Box", "🍳", "Family recipes, searchable", "#f0a23c", 2),
    ("trip-planner", "Trip Planner", "🧭", "Plan a trip with a packing list", "#3cb88a", 5),
    ("plant-diary", "Plant Diary", "🌿", "Water and light notes per plant", "#7fb23c", 1),
]


def project(i, live=True, model="claude-opus-5-5"):
    pid, name, emoji, descr, accent, n = PROJECTS[i]
    return {"id": pid, "name": name, "emoji": emoji, "descr": descr, "accent": accent, "provider": "claude", "model": model,
            "effort": "", "live_port": 9100 + i if live else None, "live_url": "/live-demo/%s/" % pid if live else None,
            "live_ready": live, "threads": n, "mine": True, "active": i == 0, "unread": 0}


PROJ_LIST = [project(i) for i in range(len(PROJECTS))]
ADMIN = {"logged_in": True, "user": {"name": "admin", "role": "admin", "emoji": "🛠️"}}


def providers(connected=True):
    cred = {"kind": "subscription", "source": "signin", "connected_at": int(NOW - 86400 * 3), "expires_at": int(NOW + 86400 * 200),
            "expires_known": True, "days_left": 200, "renew_soon": False, "expired": False,
            "check": {"result": "ok", "at": int(NOW - 600)}}
    return [{"id": "claude", "label": "Anthropic Claude", "models": MODEL, "default_model": "claude-sonnet-5-5", "efforts": ["low", "medium", "high"],
             "auth_modes": ["subscription", "api_key"], "key_help_url": "https://console.anthropic.com/", "key_help": "Create a key in the console",
             "connected": True, "available": True, "credential": cred, "signin": True},
            {"id": "openai", "label": "OpenAI", "models": [{"id": "gpt-5", "label": "GPT-5", "context_window": 200000}],
             "default_model": "gpt-5", "efforts": ["low", "high"], "auth_modes": ["api_key"], "key_help_url": "https://platform.openai.com/api-keys",
             "key_help": "Create a key on the API keys page", "connected": False, "available": True, "credential": None},
            {"id": "gemini", "label": "Google Gemini", "models": [{"id": "gemini-pro", "label": "Gemini Pro", "context_window": 200000}],
             "default_model": "gemini-pro", "efforts": [], "auth_modes": ["api_key"], "key_help_url": "https://aistudio.google.com/apikey",
             "key_help": "Create a key in the studio", "connected": False, "available": True, "credential": None},
            {"id": "demo", "label": "Demo (no key)", "models": [{"id": "demo", "label": "Demo", "context_window": 1000}], "default_model": "demo",
             "efforts": [], "auth_modes": [], "key_help_url": "", "key_help": "", "connected": True, "available": True, "credential": None}]


def pool(queue=False, review=True):
    runs = []
    for thread, title, proj, model, label, role, minutes in world.RUNS:
        runs.append({"project": "demo-shop", "title": title, "started_at": iso(minutes), "model": model.split("-")[1], "role": role, "thread_id": thread,
                     "eta_s": 540 if role == "build" else 300, "eta_text": "done in ~%d min" % (9 if thread == 11 else 12 if thread == 12 else 5),
                     "phase": "tests" if thread == 11 else "build" if thread == 12 else "review",
                     "run": {"phase": "tests" if thread == 11 else "build", "phase_index": 3 if thread == 11 else 2, "phase_count": 4,
                             "progress": {"done": 18, "total": 40, "share": .45, "estimated": False}, "after": ["review", "release"],
                             "eta_text": "done in ~9 min"}})
    out = {"max": world.SLOTS_MAX, "busy": world.BUSY, "waiting": 0, "runs": runs, "configurable": True, "active": world.BUILD_SLOTS,
           "review_slots": world.REVIEW_SLOTS if review else 0, "busy_review": 1,
           "test_runner": {"fresh": True, "stand": NOW, "load": [1.4, 1.2, 1.0], "cores": 8, "cpu_percent": 37, "test_runs": 1, "max_runs": 2}}
    if queue:
        rows = [(21, "Add a wish list", "demo-shop", True), (22, "Show the delivery time", "habit-tracker", False),
                (23, "Export the list as a file", "recipe-box", False)]
        out["waiting"] = len(rows)
        out["queue"] = [{"thread_id": t, "task_ids": [t], "slug": s, "title": ti, "urgent": u, "position": i + 1, "followups": 0,
                         "can_up": i > 0, "can_down": i < len(rows) - 1, "class_position": 1 if u else i, "class_size": 1 if u else 2}
                        for i, (t, ti, s, u) in enumerate(rows)]
        out["waiting_list"] = [{"project": s, "thread_id": t, "start_in_s": 600 * (i + 1), "start_text": "starts in ~%d min" % (10 * (i + 1))}
                               for i, (t, ti, s, u) in enumerate(rows)]
    return out


def flow():
    def step(st, a, b, res=None):
        return {"stage": st, "from": int(NOW - a * 60), "to": int(NOW - b * 60) if b is not None else None, "result": res}
    items = [
        {"thread_id": 11, "title": "Add a shopping cart", "project": "demo-shop", "stage": "build", "since": int(NOW - 14 * 60), "job": None, "round": 1,
         "rounds_max": 3, "job_phase": None, "commit": None, "branch": None, "release": None, "checks_green": None, "findings": 0,
         "reviewer_thread": None, "working": True, "waiting": False, "steps": [step("plan", 30, 14, "ok"), step("build", 14, None)]},
        {"thread_id": 13, "title": "Check the cart", "project": "demo-shop", "stage": "review", "since": int(NOW - 4 * 60), "job": None, "round": 1,
         "rounds_max": 3, "job_phase": None, "commit": "a1b2c3d", "branch": None, "release": None, "checks_green": True, "findings": 2,
         "reviewer_thread": 13, "working": True, "waiting": False,
         "steps": [step("plan", 60, 40, "ok"), step("build", 40, 5, "ok"), step("review", 4, None)]},
        {"thread_id": 9, "title": "Fix the total on the order page", "project": "habit-tracker", "stage": "rework", "since": int(NOW - 50 * 60), "job": None,
         "round": 2, "rounds_max": 3, "job_phase": None, "commit": "e4f5a6b", "branch": None, "release": None, "checks_green": True, "findings": 1,
         "reviewer_thread": None, "working": False, "waiting": True,
         "steps": [step("plan", 200, 150, "ok"), step("build", 150, 90, "ok"), step("review", 90, 60, "findings"), step("rework", 50, None)]},
        {"thread_id": 7, "title": "Dark mode toggle", "project": "budget-buddy", "stage": "live", "since": int(NOW - 5 * 3600), "job": None, "round": 1,
         "rounds_max": 3, "job_phase": None, "commit": "c0ffee1", "branch": None, "release": "v1.4.0", "checks_green": True, "findings": 0,
         "reviewer_thread": None, "working": False, "waiting": False,
         "steps": [step("plan", 400, 380, "ok"), step("build", 380, 340, "ok"), step("review", 340, 330, "ok"), step("release", 320, 310, "ok"),
                   step("live", 310, None)]},
    ]
    stages = ["plan", "build", "review", "rework", "release", "live", "escalated"]
    counts = {s: sum(1 for i in items if i["stage"] == s) for s in stages}
    return {"format": "review-flow/1", "time": NOW, "mode": "on", "settings": {"review_slots": 1, "rounds_max": 3, "reviewer": "agent", "probe_max": 3},
            "slots": {"max": world.SLOTS_MAX, "active": world.BUILD_SLOTS, "review_slots": 1, "build_slots": world.BUILD_SLOTS - 1,
                      "busy_build": 2, "busy_review": 1},
            "stages": stages, "counts": counts, "items": items, "jobs": {}, "review_lead_median_s": 420}


def quota():
    def pts(f, n=8):
        return [{"ts": int(NOW - 4 * 86400 + i * 86400 * 7 / (n - 1)), "pct": f(i / (n - 1))} for i in range(n)]
    start, reset = int(NOW - 4 * 86400), int(NOW + 3 * 86400)
    return {"format": "quota-controller/1", "mode": "on", "mode_source": "setting", "state": "on_plan",
            "sentence": "Right on plan: %d of %d build slots are in use." % (world.BUSY - 1, world.BUILD_SLOTS), "stale": False, "readable": True,
            "short_window": False, "source_in_use": "cli", "plan": "max", "setting_invalid": False,
            "week": {"actual_pct": 52, "target_pct": 54, "gap_pct": -2, "reset": iso(-3 * 1440) + "Z", "goal": iso(-2.5 * 1440) + "Z",
                     "goal_pct": 95, "pace_actual": 13, "pace_target": 13.5, "forecast_goal_pct": 93, "forecast_reset_pct": 97, "estimated": False},
            "measurement": {"measured": iso(5) + "Z", "age_s": 300, "calculated_age_s": 60}, "window": None,
            "slots": {"build_active": world.BUILD_SLOTS, "build_target": world.BUILD_SLOTS, "build_min": 1, "build_max": world.BUILD_SLOTS,
                      "busy": world.BUSY, "review_reserved": 1, "hand_cap": None, "reserve": 0, "urgent_waiting": 0, "urgent_before_plan": 0},
            "curve": {"start_ts": start, "goal_ts": int(NOW + 2.5 * 86400), "reset_ts": reset, "target_pct": 95, "now_ts": int(NOW),
                      "target": pts(lambda x: round(x * 100, 1)), "actual": [p for p in pts(lambda x: round(x * 52 / .57, 1)) if p["ts"] <= NOW][:5],
                      "forecast": [{"ts": int(NOW), "pct": 52}, {"ts": reset, "pct": 97}]},
            "events": []}


def thread(tid, title, status, entries, live=None):
    return {"id": tid, "title": title, "status": status, "timeline": entries, "session": {"alive": status == "working", "ctx_pct": 38, "pending": 0, "compacting": False},
            "project_id": "demo-shop", "live_port": 9100 if live else None, "live_url": "/live-demo/demo-shop/" if live else None, "live_ready": bool(live)}


def entry(i, typ, author, text, ago):
    return {"id": "e%d" % i, "type": typ, "author": author, "text": text, "created_at": iso(ago)}


DONE_THREAD = thread(10, "Add a shopping cart", "done", [
    entry(1, "user", "admin", "Add a shopping cart: items, quantities and a total, kept when the page reloads.", 40),
    entry(2, "agent", "agent", "Done. The cart lives in the header; it keeps its items in the browser storage and shows the total. "
                               "I added tests for adding, removing and the total.", 30)], live=True)
WORK_THREAD = thread(11, "Add a shopping cart", "working", [
    entry(1, "user", "admin", "Add a shopping cart: items, quantities and a total, kept when the page reloads.", 14)])
LIVE_ENTRIES = [("read", "Reading src/cart.ts", 840), ("read", "Reading src/products.ts", 800), ("edit", "Editing src/cart.ts", 700),
                ("edit", "Creating src/cart.test.ts", 560), ("bash", "Running the tests", 300), ("edit", "Editing src/checkout.ts", 120)]


def live_feed(vitals=False, offset=0):
    entries = [{"seq": i + 1, "act": a, "text": t, "at": int(NOW - s)} for i, (a, t, s) in enumerate(LIVE_ENTRIES)]
    out = {"entries": entries, "offset": len(entries), "live": True, "model": "claude-sonnet-5-5", "effort": "high"}
    if vitals:
        out.update({"last_activity": int(NOW - 40), "quiet_s": 40, "now": int(NOW), "started": int(NOW - 14 * 60), "task_since": int(NOW - 14 * 60),
                    "run_since": int(NOW - 14 * 60), "state": "command", "command_since": int(NOW - 60), "command": "npm test"})
    return out


class Scene:
    def __init__(self):
        self.me = ADMIN
        self.projects = PROJ_LIST
        self.threads = {10: DONE_THREAD, 11: WORK_THREAD}
        self.pool = pool()
        self.activity = []
        self.flow = None
        self.quota = None
        self.vitals = False
        self.publish = {}
        self.github = {"connected": True, "login": "demo-user"}
        self.update = {"current": world.VERSION, "latest": None, "update_available": False, "url": ""}
        self.users = [{"name": "admin", "role": "admin", "emoji": "🛠️"}, {"name": "maker", "role": "member", "emoji": "🧑"},
                      {"name": "guest-reader", "role": "member", "emoji": "👀"}]
        self.proj_threads = [{"id": 10, "title": "Add a shopping cart", "status": "done", "snippet": "The cart keeps its items and shows the total.", "created_at": iso(30)},
                             {"id": 9, "title": "Dark mode", "status": "done", "snippet": "add a dark theme with a toggle", "created_at": iso(14 * 60)},
                             {"id": 8, "title": "First version", "status": "done", "snippet": "a simple product list", "created_at": iso(22 * 60)}]

    def answer(self, path, method, query=""):
        if path == "/api/me":
            return 200, self.me
        if path == "/api/health":
            return 200, {"ok": True, "version": world.VERSION, "providers": ["claude"]}
        if path == "/api/projects":
            return 200, {"projects": self.projects, "me": "admin"}
        if path.startswith("/api/projects/") and path.count("/") == 3:
            pid = path.rsplit("/", 1)[1]
            p = next((x for x in self.projects if x["id"] == pid), self.projects[0])
            return 200, {"project": p, "threads": self.proj_threads, "publish": self.publish}
        if path.startswith("/api/threads/"):
            parts = path.split("/")
            tid = int(parts[3])
            if len(parts) == 5 and parts[4] == "live":
                return 200, live_feed(self.vitals) if "offset=0" in query else dict(live_feed(self.vitals), entries=[])
            return 200, self.threads.get(tid, DONE_THREAD)
        if path == "/api/providers":
            return 200, {"providers": providers()}
        if path == "/api/users":
            return 200, {"users": self.users}
        if path == "/api/usage":
            return 200, {"total": {"tokens": 1843200, "cost": 12.4, "runs": 61}, "today": {"tokens": 212400, "cost": 1.9, "runs": 7},
                         "by_provider": [{"provider": "claude", "tokens": 1700000, "cost": 11.0, "runs": 55},
                                         {"provider": "demo", "tokens": 143200, "cost": 1.4, "runs": 6}]}
        if path == "/api/planlimit":
            return 200, {"available": False}
        if path == "/api/model-usage":
            return 200, {"available": True, "total": 61, "auto_total": 12, "top": None,
                         "rows": [{"model": "claude-sonnet-5-5", "effort": "high", "label": "Sonnet 5.5 · high", "count": 31, "auto": 8},
                                  {"model": "claude-opus-5-5", "effort": "high", "label": "Opus 5.5 · high", "count": 18, "auto": 3},
                                  {"model": "claude-haiku-5-5", "effort": "low", "label": "Haiku 5.5 · low", "count": 12, "auto": 1}]}
        if path == "/api/pool":
            return 200, self.pool
        if path == "/api/review/flow":
            return (200, self.flow) if self.flow else (404, {"error": "nope"})
        if path == "/api/quota":
            return (200, self.quota) if self.quota else (404, {"error": "nope"})
        if path == "/api/github":
            return 200, self.github
        if path == "/api/update":
            return 200, self.update
        if path == "/api/limit":
            return 200, {"active": False}
        if path == "/api/machines/choices":
            return 200, {"machines": []}
        if path.endswith("/activity"):
            return 200, {"activity": self.activity}
        if path.endswith("/vault"):
            return 200, {"available": False, "files": []}
        if path.endswith("/publish/scan") or path.endswith("/scan"):
            return 200, {"scan": {"ok": True, "blocking": 0, "review": 0, "findings": []}}
        return 200, {}


LIVE_APP = """<!doctype html><meta charset=utf-8><title>Demo shop</title><style>
body{font:16px system-ui;margin:0;background:#f6f7fb;color:#1c1f33}header{background:#7c6cf0;color:#fff;padding:14px 20px;display:flex;justify-content:space-between}
main{max-width:720px;margin:20px auto;padding:0 16px}.p{background:#fff;border-radius:12px;padding:14px 16px;margin:10px 0;display:flex;justify-content:space-between;align-items:center;box-shadow:0 1px 3px #0001}
button{background:#7c6cf0;color:#fff;border:0;border-radius:8px;padding:8px 14px;font:inherit}</style>
<header><b>🛒 Demo shop</b><span>Cart: 2 items · 18.50</span></header><main><h2>Products</h2>
<div class=p><span>Coffee beans, 250 g<br><small>9.50</small></span><button>Add</button></div>
<div class=p><span>Ceramic mug<br><small>9.00</small></span><button>Add</button></div>
<div class=p><span>Tea sampler<br><small>12.00</small></span><button>Add</button></div></main>"""


def run(out, only=None, widths=("wide", "phone"), scheme="light"):
    from playwright.sync_api import sync_playwright
    os.makedirs(out, exist_ok=True)
    srv = base.serve()
    root = "http://127.0.0.1:%d" % srv.server_address[1]
    want = set(only.split(",")) if only else None

    def wanted(n):
        return want is None or n.split("-")[0] in want or n in want

    with sync_playwright() as pw:
        for kind in widths:
            wide = kind == "wide"
            try:
                br = (pw.chromium if wide else pw.webkit).launch()
            except Exception:  # noqa: BLE001 (WebKit missing on this machine)
                br = pw.chromium.launch()
            opts = dict(viewport={"width": 1280 if wide else 390, "height": 900 if wide else 844}, color_scheme=scheme, reduced_motion="reduce",
                        device_scale_factor=2)
            if not wide:
                opts.update(is_mobile=True, has_touch=True)

            def page(sc, onboarded=True):
                cx = br.new_context(**opts)
                if onboarded:
                    cx.add_init_script("localStorage.setItem('aiw_onboarded','1')")
                cx.add_init_script("localStorage.setItem('aiw_lang','en')")
                p = cx.new_page()

                def route(r):
                    path = r.request.url.split(root)[-1].split("?")[0]
                    if path.startswith("/live-demo/"):
                        return r.fulfill(status=200, content_type="text/html", body=LIVE_APP)
                    if r.request.method != "GET":
                        st, body = 200, {"ok": True, "scan": {"ok": True, "blocking": 0, "review": 0, "findings": []}}
                    else:
                        st, body = sc.answer(path, "GET", r.request.url.partition("?")[2])
                    r.fulfill(status=st, content_type="application/json", body=json.dumps(body))
                p.route("**/api/**", route)
                p.route("**/live-demo/**", route)
                return p

            def shot(p, name, locator=None, full=False, height=None):
                p.wait_for_timeout(900)
                p.evaluate("document.getAnimations().forEach(a => { try { a.finish() } catch (e) {} })")
                p.wait_for_timeout(150)
                path = os.path.join(out, name + ("-dark" if scheme == "dark" else "") + ".png")
                if locator:
                    p.locator(locator).first.screenshot(path=path)
                elif height:
                    p.screenshot(path=path, clip={"x": 0, "y": 0, "width": opts["viewport"]["width"], "height": height})
                else:
                    p.screenshot(path=path, full_page=full)
                p.context.close()

            suffix = "" if wide else "-phone"
            # 01 login (wide only)
            if wide and wanted("01"):
                sc = Scene()
                sc.me = {"logged_in": False, "users": [{"name": "admin", "emoji": "🛠️"}, {"name": "maker", "emoji": "🧑"}]}
                p = page(sc); p.goto(root + "/"); p.wait_for_timeout(500); shot(p, "01-login")
            # 02 gallery
            if wide and wanted("02"):
                sc = Scene(); p = page(sc); p.goto(root + "/"); p.wait_for_selector("text=Agents at work"); shot(p, "02-gallery")
            # 03 project (+ phone)
            if wanted("03"):
                sc = Scene(); sc.projects = PROJ_LIST; p = page(sc)
                p.goto(root + "/#/project/habit-tracker"); p.wait_for_selector("text=New task"); shot(p, "03-project" + suffix)
            # 04 thread
            if wide and wanted("04"):
                sc = Scene(); p = page(sc); p.goto(root + "/#/thread/%d" % 10)
                p.wait_for_selector("text=Open live"); shot(p, "04-thread")
            # 05 providers
            if wide and wanted("05"):
                sc = Scene(); p = page(sc); p.goto(root + "/"); p.click(".hdrwide >> text=Providers"); p.wait_for_selector("text=OpenAI"); shot(p, "05-providers")
            # 06 live app
            if wide and wanted("06"):
                sc = Scene(); p = page(sc); p.goto(root + "/#/thread/%d" % 10)
                p.goto(root + "/live-demo/demo-shop/"); p.wait_for_selector("text=Products"); shot(p, "06-live-app")
            # 07 onboarding
            if wide and wanted("07"):
                sc = Scene(); p = page(sc, onboarded=False); p.goto(root + "/"); p.wait_for_timeout(600); shot(p, "07-onboarding")
            # 08 usage
            if wide and wanted("08"):
                sc = Scene(); p = page(sc); p.goto(root + "/"); p.click(".hdrwide >> text=Usage"); p.wait_for_selector("text=Today"); shot(p, "08-usage")
            # 09 users
            if wide and wanted("09"):
                sc = Scene(); p = page(sc); p.goto(root + "/"); p.click(".hdrwide >> text=Users"); p.wait_for_selector("text=Add user"); shot(p, "09-users")
            # 10 publish (+ phone crop of the panel)
            if wanted("10"):
                sc = Scene(); p = page(sc); p.goto(root + "/#/project/demo-shop")
                p.click("text=Publish & release"); p.click("text=Scan for secrets"); p.wait_for_selector("text=GitHub")
                p.wait_for_timeout(500)
                if wide:
                    p.locator("text=Publish & release").first.scroll_into_view_if_needed(); p.evaluate("window.scrollBy(0, -90)")
                    shot(p, "10-publish", full=False)
                else:
                    shot(p, "10-publish-phone", locator="text=Publish & release >> xpath=ancestor::div[contains(@class,'card')][1]")
            # 11 account (wide only)
            if wide and wanted("11"):
                sc = Scene(); p = page(sc); p.goto(root + "/"); p.click(".hdrwide >> text=admin"); p.wait_for_selector("text=Save PIN"); shot(p, "11-account")
            # 12 new task with model
            if wanted("12"):
                sc = Scene(); p = page(sc); p.goto(root + "/#/project/demo-shop"); p.click("text=New task")
                p.wait_for_selector("text=Model")
                if wide:
                    shot(p, "12-task-model")
                else:
                    shot(p, "12-task-model-phone", locator="form, .newtask, .card:has(textarea)")
            if wide and wanted("12"):
                sc = Scene(); sc.vitals = False; p = page(sc); p.goto(root + "/#/thread/%d" % 11)
                p.wait_for_timeout(600); shot(p, "12-working")
            # 13 activity
            if wide and wanted("13"):
                sc = Scene()
                sc.activity = [{"thread_id": 11, "title": "Add a shopping cart", "status": "working", "session": {"alive": True, "ctx_pct": 38, "pending": 0, "compacting": False},
                                "last": {"type": "agent", "text": "Editing src/checkout.ts", "created_at": iso(1)}}]
                sc.proj_threads[0]["unread"] = 2
                p = page(sc); p.goto(root + "/#/project/demo-shop"); p.wait_for_selector("text=Editing src/checkout.ts"); shot(p, "13-activity")
            # 14 live agent (vital signs)
            if wide and wanted("14"):
                sc = Scene(); sc.vitals = True; sc.threads[11] = WORK_THREAD
                p = page(sc); p.goto(root + "/#/thread/%d" % 11)
                p.wait_for_selector("text=Running the tests"); p.wait_for_selector("text=command running"); p.wait_for_timeout(1500); shot(p, "14-live-agent")
            # 15 queue + 16 review flow + 17 quota
            if wide and wanted("15"):
                sc = Scene(); sc.pool = pool(queue=True); p = page(sc); p.goto(root + "/"); p.wait_for_selector("[data-testid=queue]")
                shot(p, "15-queue-priority", locator="[data-testid=queue]")
            if wide and wanted("16"):
                sc = Scene(); sc.flow = flow(); p = page(sc); p.goto(root + "/"); p.wait_for_selector("[data-testid=flow-card]")
                shot(p, "16-review-flow", full=True)
            if wide and wanted("17"):
                sc = Scene(); sc.quota = quota(); p = page(sc); p.goto(root + "/"); p.wait_for_selector("[data-testid=quota-card]")
                shot(p, "17-quota-controller", locator="[data-testid=quota-card]")
            br.close()
    srv.shutdown()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--only", default="")
    ap.add_argument("--scheme", default="light", choices=["light", "dark"], help="colour scheme emulated in the browser (prefers-color-scheme)")
    a = ap.parse_args()
    run(a.out, a.only or None, scheme=a.scheme)
