"""Plans inside the app (docs/firm-plans.md, blueprint 4.5, decision AD-8).

The ``projectplan/2`` engine of ``scripts/chain/projectplan.py`` is used as a library: the command line tool stays
as it is (same tests), and this module runs the very same engine on top of the app's database instead of files and
over an internal task function instead of an HTTP token. Nothing is copied: the engine is loaded from the repository
(``scripts/chain``) or, in the container image, from ``chainlib`` next to this package.

What this adds on top of the engine:

* plans live in the tables ``plans`` and ``plan_entry_state`` (state of the engine = rows, not a JSON file);
* a **draft** comes from a file in ``<data>/firm/plans/drafts`` or from the API (the Chief may write drafts);
* **approval** freezes the SHA-256 of the exact text, who approved and when. It is a human act: the API route needs an
  admin, a fresh confirmation (the admin's own PIN) and the hash of the draft that was looked at. No token can approve;
* pause / resume, withdraw (the approval is taken back, running entries go on), plan priority, options, hand controls;
* waves: ``<plan>:<project>/<ID>`` dependencies, with a list of those whose plan does not exist (yet);
* the ``firm`` worker calls ``check()`` on every round: it reads finished entries and files every ready entry through
  ``engine.create_thread`` (no chain token needed);
* the runway warning uses the pace measured per model from the real start of the slot, and a **configurable horizon**
  (default 24 h); a running entry counts only with the time it still needs.

Everything is behind the master switch and the area switch ``plans``. Standard library plus the app's ``engine`` module,
which is imported lazily (only when an entry is filed or read), so ``import firm.plans`` stays light.
"""
import fcntl
import hashlib
import importlib.util
import json
import os
import re
import sys
import time

from . import audit, events, register, store, switches

NAME = "firm-plans"
AREA = "plans"
EVERY_S = 60
DRAFT_MAX_BYTES = 512 * 1024
DRAFTS_MAX = 100
HORIZON_DEFAULT_H = 24.0
HORIZON_MIN_H, HORIZON_MAX_H = 1.0, 240.0
ACTOR_DEFAULT = "firm-plans"
PLAN_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")

_here = os.path.dirname(os.path.abspath(__file__))


def _load_engine():
    """Load projectplan.py once: from the repository (scripts/chain) or from the image copy (chainlib)."""
    if "aiw_projectplan" in sys.modules:
        return sys.modules["aiw_projectplan"]
    for d in (os.path.join(_here, "..", "..", "scripts", "chain"), os.path.join(_here, "..", "chainlib")):
        path = os.path.join(d, "projectplan.py")
        if os.path.isfile(path):
            spec = importlib.util.spec_from_file_location("aiw_projectplan", path)
            mod = importlib.util.module_from_spec(spec)
            sys.modules["aiw_projectplan"] = mod
            try:
                spec.loader.exec_module(mod)
            except BaseException:
                sys.modules.pop("aiw_projectplan", None)
                raise
            return mod
    raise ImportError("projectplan.py not found (scripts/chain or chainlib)")


pp = _load_engine()
chain = pp.chain
Refused = pp.Refused


def enabled():
    return switches.enabled(AREA)


def canonical(plan):
    """The text that is hashed and frozen: stable key order is NOT applied (the plan keeps its order), but the layout is."""
    return json.dumps(plan, indent=1, ensure_ascii=False) + "\n"


def sha_of(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def excluded():
    return pp.excluded_default()


# ------------------------------------------------------------------ settings (runway horizon)

def settings():
    """{"horizon_h": hours} from the table ``plan_meta`` (default 24; a junk value falls back to the default)."""
    row = store.query_one("SELECT value FROM plan_meta WHERE key='settings'")
    d = _loads(row["value"], {}) if row else {}
    try:
        h = clean_horizon(d.get("horizon_h"))
    except Refused:
        h = HORIZON_DEFAULT_H
    return {"horizon_h": h}


def clean_horizon(v):
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not HORIZON_MIN_H <= float(v) <= HORIZON_MAX_H:
        raise Refused("the runway horizon must be %g-%g hours" % (HORIZON_MIN_H, HORIZON_MAX_H))
    return round(float(v), 2)


def set_horizon(hours, by=ACTOR_DEFAULT):
    h = clean_horizon(hours)
    with store.tx() as c:
        c.execute("INSERT INTO plan_meta(key, value) VALUES('settings', ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                  (json.dumps({"horizon_h": h}),))
    audit.append(_actor(by), "plans.horizon", "", {"horizon_h": h})
    return h


# ------------------------------------------------------------------ internal task function

class InternalApi:
    """What the engine needs from the task system, without a token or HTTP: file a task, read one, comment on one.
    Plan tasks run like coordinator tasks (no review gate): a plan is approved by an admin, that is the gate."""

    ORIGIN = "plan:firm"
    AUTHOR = "Project plan"

    def __init__(self):
        self._engine = None

    @property
    def engine(self):
        if self._engine is None:
            import engine      # noqa: PLC0415 - lazy: only the worker/app round that really files or reads a task
            self._engine = engine
        return self._engine

    def create_in(self, project, title, request, model="", effort=""):
        eng = self.engine
        p = eng.get_project(project)
        if not p:
            raise chain.ChainError("project %s not found" % pp.clean(project, 64))
        res = eng.create_thread(p, title, request, self.AUTHOR, model=model or None, effort=effort or None,
                                origin=self.ORIGIN, profile=eng.COORDINATOR)
        return int(res["thread_id"])

    def get(self, thread):
        tl = self.engine.thread_timeline(int(thread))
        if not tl:
            raise chain.ChainError("task %s not found" % thread)
        return tl

    def comment(self, thread, text):
        import db      # noqa: PLC0415
        eng = self.engine
        th = db.query_one("SELECT project_id FROM threads WHERE id=?", (int(thread),))
        if not th:
            raise chain.ChainError("task %s not found" % thread)
        eng.create_comment(eng.get_project(th["project_id"]), int(thread), text, self.AUTHOR, origin=self.ORIGIN)


def _load_info():
    """Switched-on worker slots for the runway (the engine reads ``slots_active`` / ``slots_total``)."""
    try:
        import pool_slots      # noqa: PLC0415
        cap = int(os.environ.get("AIWERKSTATT_MAX_PARALLEL_RUNS", "0") or 0)
        n = pool_slots.limit(cap)
        return {"slots_total": n if n else pp.LIMITS_MAX["total"]}
    except Exception:   # noqa: BLE001 - an unknown pool never stops the plans
        return None


def _actor(by):
    a = re.sub(r"[^A-Za-z0-9_.:@/-]", "-", str(by or ACTOR_DEFAULT))[:64].strip("-")
    return a if a and re.match(r"^[A-Za-z0-9]", a) else ACTOR_DEFAULT


def _snap(v):
    return json.dumps(v, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


class DbPlans(pp.ProjectPlans):
    """The engine on the database. Every public operation runs under one lock file shared by the app and the worker,
    reads the state, acts, writes back what changed. The engine's own methods are unchanged."""

    def __init__(self, api=None, clock=None, load=None, release_state=None, notify=None, out=None):
        st = settings()
        root = store.ensure_data_dir()
        super().__init__(root, api or InternalApi(), prefix=pp.DEFAULT_PREFIX, excluded=excluded(), clock=clock,
                         load=load or _load_info, release_state=release_state, out=out or (lambda *_: None),
                         notify=notify or self._notify_event, horizon_h=st["horizon_h"], running_remaining=True)
        self._snapshot = {}
        self._lockf = None

    # ---- the engine's files become rows
    def _notify_event(self, text):
        """The early warning becomes an event on the bus (never a command line, never a token)."""
        events.emit("plans.runway", {"text": text[:400]})
        return True

    def lock(self):
        os.makedirs(self.base, exist_ok=True)
        f = open(self.path("lock"), "w")
        fcntl.flock(f, fcntl.LOCK_EX)
        return f

    def killed(self):
        why = super().killed()
        if why:
            return why
        if register.is_off(NAME):
            return "kill switch file OFF-%s is on" % NAME
        return None

    def load_state(self):
        s = {"plans": {}, "tasks": {}, "created": [], "log": []}
        snap = {}
        for r in store.query_all("SELECT name, ps FROM plans"):
            v = _loads(r["ps"], {})
            s["plans"][r["name"]] = v
            snap[("p", r["name"])] = _snap(v)
        for r in store.query_all("SELECT plan, entry_key, data FROM plan_entry_state"):
            v = _loads(r["data"], {})
            s["tasks"]["%s:%s" % (r["plan"], r["entry_key"])] = v
            snap[("t", r["plan"], r["entry_key"])] = _snap(v)
        for r in store.query_all("SELECT key, value FROM plan_meta WHERE key<>'settings'"):
            v = _loads(r["value"], None)
            if r["key"] in ("created", "log") and isinstance(v, list):
                s[r["key"]] = v
            elif r["key"] in ("pace",) and isinstance(v, list):
                s["pace"] = v
            elif r["key"] in ("runway", "idle") and isinstance(v, dict):
                s[r["key"]] = v
            snap[("m", r["key"])] = _snap(v)
        self._snapshot = snap
        self.s = s
        return s

    def save_state(self):
        s = self.s
        s["log"] = s["log"][-pp.LOG_MAX:]
        s["created"] = [c for c in s["created"] if self.now() - c.get("ts", 0) < 14 * 86400]
        stamp = store.iso(self.now())
        with store.tx() as c:
            for name, v in s["plans"].items():
                if self._snapshot.get(("p", name)) != _snap(v):
                    c.execute("UPDATE plans SET ps=?, updated_at=? WHERE name=?", (json.dumps(v), stamp, name))
            for key, v in s["tasks"].items():
                plan, entry = key.split(":", 1)
                if self._snapshot.get(("t", plan, entry)) != _snap(v):
                    c.execute("INSERT INTO plan_entry_state(plan, entry_key, state, data, updated_at) VALUES(?,?,?,?,?) "
                              "ON CONFLICT(plan, entry_key) DO UPDATE SET state=excluded.state, data=excluded.data, "
                              "updated_at=excluded.updated_at", (plan, entry, v.get("state") or "", json.dumps(v), stamp))
            for key in ("created", "log", "pace", "runway", "idle"):
                if key in s and self._snapshot.get(("m", key)) != _snap(s[key]):
                    c.execute("INSERT INTO plan_meta(key, value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET "
                              "value=excluded.value", (key, json.dumps(s[key])))

    def load_plans(self, folder):
        """'active' = approved plans, 'drafts' = drafts and withdrawn plans (shown, never run)."""
        want = ("approved",) if folder == "active" else ("draft", "withdrawn")
        out = {}
        for r in store.query_all("SELECT name, json, sha, sha256, state FROM plans WHERE state IN (%s) ORDER BY name"
                                 % ",".join("?" * len(want)), want):
            plan = _loads(r["json"], None)
            if not isinstance(plan, dict) or pp.validate_plan(plan, self.excluded) or plan.get("name") != r["name"]:
                self.note("plan_invalid", folder=folder, file=r["name"])
                continue
            if r["state"] == "approved" and sha_of(canonical(plan)) != r["sha256"]:
                # the approved text must be exactly the text whose hash was frozen at the approval
                self.note("plan_hash_mismatch", folder=folder, file=r["name"])
                continue
            out[r["name"]] = (plan, r["sha"] or sha_of(canonical(plan))[:16])
        return out

    # ---- one locked operation
    def op(self, fn):
        f = self.lock()
        try:
            self.load_state()
            r = fn()
            self.save_state()
            return r
        finally:
            f.close()

    # ---- drafts
    def save_draft(self, plan, by):
        """Validate and store a draft (replaces an older draft of the same name; an approved plan is never replaced)."""
        if isinstance(plan, (str, bytes)):
            if len(plan) > DRAFT_MAX_BYTES:
                raise Refused("the plan is larger than %d KB" % (DRAFT_MAX_BYTES // 1024))
            try:
                plan = json.loads(plan)
            except ValueError as e:
                raise Refused("the plan is not JSON: %s" % pp.clean(str(e), 120))
        err = pp.validate_plan(plan, self.excluded)
        if err:
            raise Refused("plan rejected: " + "; ".join(err[:8]))
        name = plan["name"]
        text = canonical(plan)
        if len(text.encode("utf-8")) > DRAFT_MAX_BYTES:
            raise Refused("the plan is larger than %d KB" % (DRAFT_MAX_BYTES // 1024))
        sha = sha_of(text)
        stamp = store.iso()

        def go():
            row = store.query_one("SELECT state FROM plans WHERE name=?", (name,))
            if row and row["state"] == "approved":
                raise Refused("plan %s is approved: withdraw it first or use another name" % name)
            if not row and store.query_one("SELECT COUNT(*) AS n FROM plans WHERE state<>'approved'")["n"] >= DRAFTS_MAX:
                raise Refused("too many drafts (%d): delete one first" % DRAFTS_MAX)
            with store.tx() as c:
                c.execute("INSERT INTO plans(name, title, json, state, sha, sha256, drafted_by, drafted_at, updated_at) "
                          "VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(name) DO UPDATE SET title=excluded.title, "
                          "json=excluded.json, state='draft', sha=excluded.sha, sha256=excluded.sha256, "
                          "drafted_by=excluded.drafted_by, drafted_at=excluded.drafted_at, approved_by=NULL, "
                          "approved_at=NULL, updated_at=excluded.updated_at",
                          (name, pp.clean(plan.get("title") or name, 160), text, "draft", sha[:16], sha, pp.clean(by, 40),
                           stamp, stamp))
            self.note("drafted", plan=name, by=pp.clean(by, 40), sha=sha[:16])
            return {"name": name, "sha256": sha, "state": "draft"}
        r = self.op(go)
        audit.append(_actor(by), "plans.draft", name, {"sha256": sha})
        events.emit("plans.drafted", {"plan": name, "by": pp.clean(by, 40), "sha256": sha})
        return r

    def delete_draft(self, name, by):
        def go():
            row = store.query_one("SELECT state FROM plans WHERE name=?", (name,))
            if not row:
                raise Refused("plan %s not found" % pp.clean(name, 64))
            if row["state"] == "approved":
                raise Refused("plan %s is approved: withdraw it first" % name)
            with store.tx() as c:
                c.execute("DELETE FROM plans WHERE name=?", (name,))
                c.execute("DELETE FROM plan_entry_state WHERE plan=?", (name,))
                c.execute("DELETE FROM plan_approved WHERE name=?", (name,))
            self.note("draft_deleted", plan=name)
        self.op(go)
        audit.append(_actor(by), "plans.draft_delete", name)

    def import_drafts_dir(self, by="drafts-folder"):
        """Drafts placed as files in ``<data>/firm/plans/drafts`` are stored as drafts (a file never approves anything).
        A file is read when it is new or changed; the result per file is written to ``<file>.result``."""
        d = os.path.join(store.data_dir(), "plans", "drafts")
        out = []
        try:
            names = sorted(n for n in os.listdir(d) if n.endswith(".json"))
        except OSError:
            return out
        for n in names:
            path = os.path.join(d, n)
            mark = ""
            try:
                if os.path.getsize(path) > DRAFT_MAX_BYTES:
                    raise Refused("the file is larger than %d KB" % (DRAFT_MAX_BYTES // 1024))
                with open(path, "r", encoding="utf-8") as f:
                    raw = f.read()
                mark = sha_of(raw)
                res_path = path + ".result"
                prev = _loads(_read(res_path), {})
                if prev.get("file_sha256") == mark:
                    continue
                r = self.save_draft(raw, by)
                res = {"file_sha256": mark, "ok": True, "name": r["name"], "sha256": r["sha256"]}
            except Refused as e:
                res = {"file_sha256": mark, "ok": False, "error": pp.clean(str(e), 300)}
            except OSError as e:
                res = {"file_sha256": "", "ok": False, "error": pp.clean(str(e), 200)}
            try:
                chain.write_atomic(path + ".result", json.dumps(res) + "\n")
            except OSError:
                pass
            out.append((n, res))
        return out

    # ---- approval and the other controls (the engine does the plan arithmetic)
    def approve_plan(self, name, by, expect_sha256=None):
        """Draft (or withdrawn plan) -> approved. Freezes the SHA-256 of the exact text, who and when. ``expect_sha256``
        (the hash the approver looked at) must match, so a draft rewritten in between is never approved by accident."""
        if not PLAN_RE.match(str(name or "")):
            raise Refused("malformed plan name: %s" % pp.clean(name, 80))

        def go():
            row = store.query_one("SELECT * FROM plans WHERE name=?", (name,))
            if not row:
                raise Refused("plan %s not found" % name)
            if row["state"] == "approved":
                raise Refused("plan %s is already approved" % name)
            if expect_sha256 is not None and expect_sha256 != row["sha256"]:
                raise Mismatch("the plan changed since you looked at it (expected %s, now %s)"
                               % (pp.clean(expect_sha256, 64), row["sha256"]))
            plan = _loads(row["json"], None)
            err = pp.validate_plan(plan, self.excluded) if isinstance(plan, dict) else ["not a plan"]
            if err:
                raise Refused("plan rejected: " + "; ".join(err[:8]))
            text = canonical(plan)
            full = sha_of(text)
            if full != row["sha256"]:
                raise Refused("the stored plan does not match its hash: save it again as a draft")
            stamp = store.iso(self.now())
            with store.tx() as c:
                c.execute("UPDATE plans SET state='approved', approved_by=?, approved_at=?, updated_at=? WHERE name=?",
                          (pp.clean(by, 40), stamp, stamp, name))
                c.execute("INSERT INTO plan_approved(name, json, sha256, approved_by, approved_at) VALUES(?,?,?,?,?) "
                          "ON CONFLICT(name) DO UPDATE SET json=excluded.json, sha256=excluded.sha256, "
                          "approved_by=excluded.approved_by, approved_at=excluded.approved_at",
                          (name, text, full, pp.clean(by, 40), stamp))
            ps = self.s["plans"].setdefault(name, {})
            ps.update({"approved": chain.iso(self.now()), "approved_ts": self.now(), "by": pp.clean(by, 40),
                       "sha": full[:16], "sha256": full, "source": "app", "withdrawn": None, "withdrawn_reason": None})
            ps.setdefault("paused", False)
            self.note("approved", plan=name, by=pp.clean(by, 40), sha=full[:16])
            sim = pp.simulate(plan)
            return {"name": name, "sha256": full, "approved_by": pp.clean(by, 40), "approved_at": stamp,
                    "tasks": len(pp.flatten(plan)[0]), "sum_h": sim["sum_h"], "dry_run_h": sim["end_h"]}
        r = self.op(go)
        audit.append(_actor(by), "plans.approve", name, {"sha256": r["sha256"]})
        events.emit("plans.approved", {"plan": name, "by": pp.clean(by, 40), "sha256": r["sha256"]})
        return r

    def withdraw_plan(self, name, by, reason=""):
        def go():
            self.withdraw(name, reason)
            with store.tx() as c:
                c.execute("UPDATE plans SET state='withdrawn', updated_at=? WHERE name=?", (store.iso(self.now()), name))
        self.op(go)
        audit.append(_actor(by), "plans.withdraw", name, {"reason": pp.clean(reason, 200)})
        events.emit("plans.withdrawn", {"plan": name, "by": pp.clean(by, 40)})

    def pause_plan(self, name, by, paused=True):
        def go():
            ps = self.s["plans"].get(name)
            if not ps or not ps.get("approved") or ps.get("withdrawn"):
                raise Refused("plan %s is not approved" % pp.clean(name, 64))
            ps["paused"] = bool(paused)
            self.note("paused" if paused else "resumed", plan=name, by=pp.clean(by, 40))
        self.op(go)
        audit.append(_actor(by), "plans.pause" if paused else "plans.resume", name)
        events.emit("plans.paused" if paused else "plans.resumed", {"plan": name, "by": pp.clean(by, 40)})

    def set_priority(self, name, value, by):
        def go():
            if not store.query_one("SELECT 1 FROM plans WHERE name=?", (name,)):
                raise Refused("plan %s not found" % pp.clean(name, 64))
            self.s["plans"].setdefault(name, {})
            self.set_plan_priority(name, value)
        self.op(go)
        audit.append(_actor(by), "plans.priority", name, {"value": value})
        events.emit("plans.priority", {"plan": name, "value": value, "by": pp.clean(by, 40)})

    def hand(self, kind, target, by, reason=""):
        """option | done | retry on one entry ``<plan>:<project>/<ID>``."""
        if kind not in ("option", "done", "retry"):
            raise Refused("unknown control %s" % pp.clean(kind, 20))
        plan, key = self.target(target)

        def go():
            row = store.query_one("SELECT state FROM plans WHERE name=?", (plan,))
            if not row or row["state"] != "approved":
                raise Refused("plan %s is not approved" % pp.clean(plan, 64))
            if key not in pp.flatten(_loads(store.query_one("SELECT json FROM plans WHERE name=?", (plan,))["json"], {}))[0]:
                raise Refused("%s has no entry %s" % (plan, pp.clean(key, 80)))
            {"option": lambda: self.option(target), "done": lambda: self.mark_done(target, reason),
             "retry": lambda: self.retry(target)}[kind]()
        self.op(go)
        audit.append(_actor(by), "plans." + kind, target, {"reason": pp.clean(reason, 200)} if reason else "")
        events.emit("plans." + kind, {"target": target, "by": pp.clean(by, 40)})

    # ---- the worker round and the view
    def run_check(self):
        """One round for the worker: read finished entries, file ready ones, measure, warn. Returns a one-line summary."""
        if self.killed():
            return "held: %s" % self.killed()
        self.import_drafts_dir()
        filed = []

        def go():
            filed.extend(self.check())
        self.op(go)
        for k in filed:
            events.emit("plans.filed", {"entry": k})
        return "filed %d" % len(filed) if filed else "nothing to file"

    def view(self):
        """Status of the engine plus what the app adds (hash, who, when, drafted by, unresolved wave dependencies)."""
        f = self.lock()
        try:
            self.load_state()
            st = self.status()
        finally:
            f.close()
        rows = {r["name"]: r for r in store.query_all("SELECT name, sha256, drafted_by, drafted_at, approved_by, approved_at, "
                                                       "state FROM plans")}
        names = {r["name"] for r in rows.values()}
        for pl in st["plans"]:
            r = rows.get(pl["name"])
            if r:
                pl.update({"sha256": r["sha256"], "state": r["state"], "drafted_by": r["drafted_by"] or None,
                           "drafted_at": r["drafted_at"], "approved_by": r["approved_by"], "approved_at": r["approved_at"],
                           "drafted_kind": author_kind(r["drafted_by"])})
            wave = sorted({d.split(":", 1)[0] for t in pl["tasks"] for d in t["depends_on"] if ":" in str(d)})
            pl["waves"] = [{"plan": w, "known": w in names,
                            "state": (rows[w]["state"] if w in rows else None)} for w in wave]
        st["settings"] = {"horizon_h": self.warn_h()}
        return st


def author_kind(by):
    """Who wrote a draft: ``chief`` (a Chief token), ``folder`` (the drafts folder), ``cli`` (the command line) or ``human``
    (a signed-in admin). Only a label for the view; approval never depends on it."""
    by = str(by or "")
    if by.startswith("chief:"):
        return "chief"
    return {"drafts-folder": "folder", "cli": "cli"}.get(by, "human" if by else "unknown")


SLOTS_MAX = 16
_FIELDS = ("title", "track", "model", "effort", "hours", "priority", "optional", "release", "release_fix", "live")


def _entry_view(e):
    t = e["t"]
    out = {f: t.get(f) for f in _FIELDS if f in t}
    out["depends_on"] = sorted(e["deps"])
    out["prompt_sha"] = sha_of(str(t.get("prompt") or ""))[:12]
    out["prompt_lines"] = len(str(t.get("prompt") or "").splitlines())
    return out


def diff_plans(old, new):
    """Structural difference of two plans (never prompt text, only that it changed):
    ``{same, plan: [{field, old, new}], added, removed, changed: [{key, fields: [{field, old, new}]}], hours: {old, new}}``."""
    a, _ = pp.flatten(old) if isinstance(old, dict) else ({}, [])
    b, order = pp.flatten(new) if isinstance(new, dict) else ({}, [])
    head = []
    for f in ("title", "date"):
        x, y = (old or {}).get(f), (new or {}).get(f)
        if x != y:
            head.append({"field": f, "old": x, "new": y})
    changed = []
    for k in order:
        if k not in a:
            continue
        x, y = _entry_view(a[k]), _entry_view(b[k])
        fields = [{"field": f, "old": x.get(f), "new": y.get(f)} for f in sorted(set(x) | set(y))
                  if f not in ("prompt_sha", "prompt_lines") and x.get(f) != y.get(f)]
        if x["prompt_sha"] != y["prompt_sha"]:
            fields.append({"field": "prompt", "old": x["prompt_lines"], "new": y["prompt_lines"]})
        if fields:
            changed.append({"key": k, "fields": fields})
    added = [k for k in order if k not in a]
    removed = [k for k in a if k not in b]
    hours = {"old": round(sum(float(e["t"]["hours"]) for e in a.values()), 2),
             "new": round(sum(float(e["t"]["hours"]) for e in b.values()), 2)}
    return {"same": not (head or added or removed or changed), "plan": head, "added": added, "removed": removed,
            "changed": changed, "hours": hours}


def compare(name):
    """Draft (or withdrawn plan) against the text that was approved: ``{name, state, has_base, base_sha256, sha256,
    base_approved_by, base_approved_at, diff}``; ``None`` for an unknown plan. An approved plan equals its base."""
    row = plan_text(name)
    if not row:
        return None
    base = store.query_one("SELECT json, sha256, approved_by, approved_at FROM plan_approved WHERE name=?", (name,))
    out = {"name": name, "state": row["state"], "sha256": row["sha256"], "has_base": bool(base), "base_sha256": None,
           "base_approved_by": None, "base_approved_at": None, "diff": None}
    if base:
        out.update(base_sha256=base["sha256"], base_approved_by=base["approved_by"], base_approved_at=base["approved_at"],
                   diff=diff_plans(_loads(base["json"], {}), row["plan"]))
    return out


def schedule(name, slots=None, engine=None):
    """The dry schedule of one stored plan (the simulation of the engine): one row per entry with start and end in plan
    hours, the pace factor of the pool for the real-time estimate, and the entries that never start (optional ones).
    ``slots`` 1-16, default the switched-on worker slots. ``None`` for an unknown plan."""
    row = plan_text(name)
    if not row:
        return None
    e = engine or DbPlans()
    if slots is None:
        slots = e.slots_on()
    slots = max(1, min(int(slots), SLOTS_MAX))
    plan = row["plan"]
    sim = pp.simulate(plan, slots)
    allt, order = pp.flatten(plan)
    rows = []
    for k in order:
        span = sim["tasks"].get(k)
        t = allt[k]["t"]
        rows.append({"key": k, "project": allt[k]["project"]["id"], "id": t["id"], "track": t["track"],
                     "title": pp.clean(t["title"], 160), "hours": float(t["hours"]), "optional": bool(t.get("optional")),
                     "model": pp.clean(t.get("model") or "", 80) or None, "effort": pp.clean(t.get("effort") or "", 20) or None,
                     "priority": t.get("priority"), "depends_on": list(allt[k]["deps"]), "start_h": span[0] if span else None,
                     "end_h": span[1] if span else None})
    try:
        pace = e.runway()["pace_factor"]
    except Exception:   # noqa: BLE001 - a pace that cannot be read is 1.0, never an error page
        pace = 1.0
    return {"name": name, "state": row["state"], "sha256": row["sha256"], "slots": slots, "slots_on": e.slots_on(),
            "end_h": sim["end_h"], "sum_h": sim["sum_h"], "pace_factor": pace if isinstance(pace, (int, float)) else 1.0,
            "entries": rows, "unscheduled": list(sim["unscheduled"]), "per_project": sim["per_project"]}


class Mismatch(Refused):
    """The hash the approver looked at is not the one stored (HTTP 409)."""


def _loads(text, default):
    try:
        v = json.loads(text)
    except (TypeError, ValueError):
        return default
    return v if default is None or isinstance(v, type(default)) else default


def _read(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return f.read()
    except OSError:
        return ""


def plan_text(name):
    """(row dict, plan json) of one stored plan, or None."""
    r = store.query_one("SELECT name, json, state, sha256, drafted_by, drafted_at, approved_by, approved_at FROM plans WHERE name=?",
                        (name,))
    if not r:
        return None
    d = {k: r[k] for k in r.keys() if k != "json"}
    d["plan"] = _loads(r["json"], {})
    return d


def validate_text(plan):
    """Check a plan without storing anything: {ok, errors, tasks, sum_h, dry_run_h, sha256}."""
    if isinstance(plan, (str, bytes)):
        try:
            plan = json.loads(plan)
        except ValueError as e:
            return {"ok": False, "errors": ["the plan is not JSON: %s" % pp.clean(str(e), 120)]}
    err = pp.validate_plan(plan, excluded())
    if err:
        return {"ok": False, "errors": err[:20]}
    sim = pp.simulate(plan)
    return {"ok": True, "errors": [], "name": plan["name"], "tasks": len(pp.flatten(plan)[0]), "sum_h": sim["sum_h"],
            "dry_run_h": sim["end_h"], "sha256": sha_of(canonical(plan))}


def job():
    """The worker job: returns the one-line detail for the register."""
    return DbPlans().run_check()


def main(argv=None):
    """python -m firm.plans import <file> | list | validate <file>   (drafts only; approval stays a human act in the app)."""
    argv = sys.argv[1:] if argv is None else argv
    if not argv or argv[0] not in ("import", "list", "validate"):
        print(main.__doc__)
        return 2
    if argv[0] == "list":
        for r in store.query_all("SELECT name, state, sha256 FROM plans ORDER BY name"):
            print("%-40s %-10s %s" % (r["name"], r["state"], r["sha256"][:16]))
        return 0
    if len(argv) < 2:
        print(main.__doc__)
        return 2
    raw = _read(argv[1])
    if argv[0] == "validate":
        r = validate_text(raw)
        print(json.dumps(r, indent=1))
        return 0 if r["ok"] else 1
    if not enabled():
        print("plans are switched off (AIWERKSTATT_FIRM and AIWERKSTATT_FIRM_PLANS)")
        return 3
    try:
        r = DbPlans().save_draft(raw, "cli")
    except Refused as e:
        print("refused: %s" % e)
        return 1
    print("draft %s stored, sha256 %s (approve it in the app)" % (r["name"], r["sha256"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
