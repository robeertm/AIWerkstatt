#!/usr/bin/env python3
"""End-to-end probe of the Chief chain (docs/chief-central.md, "End-to-end probe").

One fresh instance, no API key, no Docker daemon, no real model: the web app runs for real (its routes over HTTP, the
Chief token, the executor, the queue, the orchestrator, the engine), only the container start is replaced by a local
process that runs the real session driver (``agent-runner/session.py``) with the demo provider. The demo provider is
the stand-in model: the demo Chief really files tasks, answers questions and accepts results; the demo builder writes
a small page and, when a task says so, asks the Chief once.

The chain it walks, with one link per line of the protocol:

  1. a person writes two requests in the chat while the only build slot is busy with other work;
  2. the Chief wakes on its own seat anyway (it never waits for a build slot);
  3. it files one task per request with a tier class and answers each message naming its task;
  4. the tasks run on the slot one after the other;
  5. one slot asks the Chief a question; the Chief answers it with a follow-up; the slot finishes;
  6. the results come back to the Chief as events; it reads and accepts them;
  7. the chat shows every task under its message with slot, tier, state and the acceptance.

Usage:  python3 scripts/chief_chain_probe.py [--out DIR]
Prints the protocol as JSON on stdout (and ``protocol.json`` / ``protocol.md`` into ``--out``). Exit 0 = every link
holds, 1 = a link broke (the protocol says which), 2 = the probe could not start.
"""
import argparse
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RUNNER = os.path.join(ROOT, "agent-runner")

REQUEST_1 = "Add a footer with the opening hours to the Shop page."
REQUEST_2 = "Build a contact page for the Shop; ask the chief which colours to use."


class FakeContainer:
    """What the orchestrator needs of a container, backed by a local process (the real session driver)."""

    def __init__(self, probe, name, env, start=True):
        self.probe, self.name, self.id, self.env = probe, name, name, dict(env)
        self.proc = None
        self.status = "created"
        if start:
            self.start()

    def put_archive(self, path, data):
        os.makedirs(path, exist_ok=True)
        with tarfile.open(fileobj=io.BytesIO(data)) as tar:
            for m in tar.getmembers():
                target = os.path.join(path, m.name)
                if m.isdir():
                    os.makedirs(target, mode=0o700, exist_ok=True)
                else:
                    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
                    with os.fdopen(fd, "wb") as f:
                        f.write(tar.extractfile(m).read())
        return True

    def start(self):
        slug = self.env.get("WK_SLUG", "")
        if slug in self.probe.hold:
            argv = [sys.executable, "-c", "import time\nwhile True: time.sleep(1)"]   # other work holding the slot
        else:
            argv = [sys.executable, os.path.join(RUNNER, "session.py")]
        env = {k: v for k, v in os.environ.items() if not k.startswith(("WK_", "AIW_", "AIWERKSTATT_", "CLAUDE"))}
        env.update(self.env)
        env.update({"WK_IDLE_TIMEOUT": "1", "WK_STALL_GUARD": "0", "AIW_CLI": os.path.join(RUNNER, "aiw.py"),
                    "WK_RUNLOG": os.path.join(self.probe.tmp, "runlog-%s.jsonl" % self.name)})
        cwd = env.get("WK_WT") or self.probe.tmp
        os.makedirs(cwd, exist_ok=True)
        log = open(os.path.join(self.probe.tmp, "proc-%s.log" % self.name), "wb")
        self.proc = subprocess.Popen(argv, env=env, cwd=cwd, stdout=log, stderr=subprocess.STDOUT)
        self.status = "running"
        self.probe.launched.append({"slug": slug, "name": self.name, "at": self.probe.elapsed(),
                                    "busy_builds": self.probe.busy_builds()})

    def reload(self):
        if self.proc is not None and self.proc.poll() is not None:
            self.status = "exited"

    def wait(self, timeout=None):
        if self.proc is None:
            return {"StatusCode": 0}
        return {"StatusCode": self.proc.wait(timeout=timeout)}

    def remove(self, force=False):
        if self.proc is not None and self.proc.poll() is None:
            self.proc.kill()
            self.proc.wait(timeout=10)
        self.status = "exited"

    def kill(self):
        self.remove(force=True)


class FakeDocker:
    def __init__(self, probe):
        self.probe = probe
        outer = self

        class Containers:
            def run(self, image, detach=True, name=None, environment=None, **kw):
                return FakeContainer(outer.probe, name, environment or {})

            def create(self, image, detach=True, name=None, environment=None, **kw):
                return FakeContainer(outer.probe, name, environment or {}, start=False)

            def get(self, name):
                raise LookupError(name)

        class Networks:
            def get(self, name):
                return {"name": name}

        self.containers = Containers()
        self.networks = Networks()


class Probe:
    def __init__(self):
        self.tmp = tempfile.mkdtemp(prefix="aiw-chain-")
        self.t0 = time.time()
        self.hold = set()
        self.launched = []
        self.links = {}
        self.notes = []

    def elapsed(self):
        return round(time.time() - self.t0, 1)

    def busy_builds(self):
        try:
            return self.orch._live_by_role()[0]
        except Exception:   # noqa: BLE001
            return None

    def link(self, key, name, ok, detail=""):
        old = self.links.get(key)
        if old and old["ok"]:
            return
        self.links[key] = {"id": key, "name": name, "ok": bool(ok), "detail": detail, "at_s": self.elapsed()}

    # ------------------------------------------------------------------ setup

    def setup(self):
        d = self.tmp
        for sub in ("data", "ws", "events", "vault", "inbox", "home"):
            os.makedirs(os.path.join(d, sub), exist_ok=True)
        os.environ.update({
            "AIWERKSTATT_DATA": os.path.join(d, "data"), "AIWERKSTATT_WORKSPACES": os.path.join(d, "ws"),
            "AIWERKSTATT_EVENTS_DIR": os.path.join(d, "events"), "AIWERKSTATT_VAULT_DIR": os.path.join(d, "vault"),
            "AIWERKSTATT_BACKGROUND": "off", "AIWERKSTATT_FIRM": "on", "AIWERKSTATT_FIRM_CHIEF": "on",
            "AIWERKSTATT_CHIEF_DEBOUNCE_S": "0", "AIWERKSTATT_CHIEF_MAX_WAIT_S": "0",
            "AIWERKSTATT_CHIEF_PROVIDER": "demo", "AIWERKSTATT_MAX_PARALLEL_RUNS": "1",
            "AIWERKSTATT_REVIEW_MODE": "off", "AIWERKSTATT_UPDATE_CHECK": "off",
        })
        sys.path.insert(0, os.path.join(ROOT, "backend"))
        try:
            import docker   # noqa: F401,PLC0415
            from unittest import mock   # noqa: PLC0415
            patch = mock.patch.object(docker, "from_env", lambda *a, **k: None)
        except ImportError:
            patch = None
        if patch:
            patch.start()
        import app as wk          # noqa: PLC0415
        if patch:
            patch.stop()
        import engine             # noqa: PLC0415
        import orchestrator       # noqa: PLC0415
        from firm import chat, chief, chief_work, store   # noqa: PLC0415
        self.wk, self.engine, self.orchestrator = wk, engine, orchestrator
        self.chat, self.chief, self.chief_work, self.store = chat, chief, chief_work, store
        # The daily handover wake is due by the clock (default 22:30 local) and would start the Chief in the very first
        # round, before any other work holds the slot: the walk would then depend on the time of day. Mark today's
        # handover as done, so this probe only sees the wakes its own events cause.
        with store.tx() as c:
            chief._kv_set(c, chief.chief_events.HANDOVER_KEY, chief.local_day(time.time()))
        # the folders a container would see under fixed paths are plain folders of this probe
        orchestrator.EVENTS_BIND = engine.EVENTS_DIR
        orchestrator.AGENTHOME_BIND = os.path.join(engine.EVENTS_DIR, "agenthome")
        orchestrator.INBOX_BIND = orchestrator.FIRST_DIR = os.path.join(d, "inbox")
        orchestrator.VAULT_BIND = os.path.join(d, "vault")
        orchestrator.WORKSPACES_BIND = os.path.join(d, "ws")
        orchestrator.CHIEF_HOME = os.path.join(d, "home")
        orchestrator.CHIEF_TOKEN_FILE = os.path.join(d, "home", ".aiw", "token")
        orchestrator.MAX_PARALLEL_RUNS = 1
        self.orch = wk.ORCH
        self.orch._client = FakeDocker(self)
        self.orch.account_gate = None
        # the web app over HTTP: the Chief's `aiw` calls the real routes with its own token
        from werkzeug.serving import make_server   # noqa: PLC0415
        self.srv = make_server("127.0.0.1", 0, wk.app, threaded=True)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        os.environ["AIWERKSTATT_CHIEF_API"] = "http://127.0.0.1:%d" % self.srv.server_address[1]

    # ------------------------------------------------------------------ the walk

    def tick(self):
        self.chief.run_once()
        self.orch.poll_once()
        self.engine.ingest_once()

    def wait_for(self, what, fn, limit):
        end = time.time() + limit
        while time.time() < end:
            self.tick()
            v = fn()
            if v:
                return v
            time.sleep(0.3)
        self.notes.append("timed out waiting for: %s" % what)
        return None

    def q1(self, sql, args=()):
        return self.store.query_one(sql, args)

    def walk(self):
        e, chief, chat, cw = self.engine, self.chief, self.chat, self.chief_work
        shop = e.create_project("Shop", "x", "A small shop page", "admin", provider="demo")
        busy = e.create_project("Busy", "x", "Other work that holds the only build slot", "admin", provider="demo")
        self.hold.add(busy["id"])
        chief.set_mode("leading", "probe", daily=20)
        chief.run_once()                                   # the first round only sets the event cursor
        e.create_thread(busy, "Long running work", "Keep the slot busy.", "admin")
        self.wait_for("other work holds the slot", lambda: self.busy_builds() == 1, 30)
        self.link("slot_busy", "The only build slot is busy with other work", self.busy_builds() == 1,
                  "busy builds: %s, slots: 1" % self.busy_builds())

        m1 = chat.post(REQUEST_1, "admin")["message"]["id"]
        m2 = chat.post(REQUEST_2, "admin")["message"]["id"]
        wake = self.wait_for("a wake with the messages", lambda: self.q1(
            "SELECT id FROM chief_wakes WHERE human=1 AND state='filed' ORDER BY id LIMIT 1"), 30)
        self.link("wake", "The messages wake the Chief at once", bool(wake), "wake %s" % (wake["id"] if wake else "-"))

        def chief_launch():
            return next((x for x in self.launched if x["slug"] == chief.PROJECT), None)
        run = self.wait_for("a Chief run", chief_launch, 40)
        self.link("own_seat", "The Chief starts on its own seat while the build slot is busy",
                  bool(run) and run["busy_builds"] == 1,
                  "started after %ss with %s busy build(s)" % (run["at"], run["busy_builds"]) if run
                  else "the Chief run did not start while the only slot was busy")

        def links_for(mid):
            return [r for r in cw.links_for([mid]).get(mid, []) if r["action"] == "task"]
        filed = self.wait_for("tasks for both messages", lambda: links_for(m1) and links_for(m2), 60)
        t1 = links_for(m1)[0]["thread_id"] if links_for(m1) else None
        t2 = links_for(m2)[0]["thread_id"] if links_for(m2) else None
        tiers = [r["tier"] for r in links_for(m1) + links_for(m2)]
        self.link("filed", "The Chief splits the work: one task per request, each with a tier class",
                  bool(filed) and t1 != t2 and all(tiers),
                  "message %d -> task %s, message %d -> task %s, tiers %s" % (m1, t1, m2, t2, tiers))
        if not filed:
            # release the slot so the rest of the protocol still says where else the chain breaks
            self.hold.clear()

        def replies():
            rows = self.store.query_all("SELECT reply_to, body FROM chat_messages WHERE reply_to IN (?,?)", (m1, m2))
            return {r["reply_to"]: r["body"] for r in rows}
        self.wait_for("replies to both messages", lambda: len(replies()) == 2, 30)
        got = replies()
        self.link("replied", "Every message gets its own reply that names its task",
                  bool(t1 and t2) and "#%s" % t1 in got.get(m1, "") and "#%s" % t2 in got.get(m2, ""),
                  json.dumps(got, ensure_ascii=False)[:300])

        # the other work ends: the slot is free for the Chief's tasks
        self.hold.clear()
        for slug, info in list(self.orch._running.items()):
            if slug == busy["id"]:
                info["container"].remove(force=True)

        info = self.wk._chief_task_info

        seen = {"asking": False}

        def question_reached():
            if t2 and (info()(t2) or {}).get("status") == "question":
                seen["asking"] = True      # the chat shows the task as asking until the Chief answers
            return self.q1("SELECT payload FROM chief_wake_events WHERE kind='task.question' ORDER BY event_id LIMIT 1")
        qev = self.wait_for("the slot's question reaches the Chief", question_reached, 90)
        self.link("question", "A slot asks the Chief; the chat shows the task as asking until it is answered",
                  bool(qev) and seen["asking"],
                  ("%s; shown as asking: %s" % (qev["payload"][:200], seen["asking"])) if qev
                  else "no task.question event reached the Chief")

        def answered():
            r = self.q1("SELECT text FROM events WHERE thread_id=? AND type='user' AND author=? ORDER BY id DESC LIMIT 1",
                        (t2, chief.AUTHOR)) if t2 else None
            first = self.q1("SELECT MIN(id) AS i FROM events WHERE thread_id=? AND type='user'", (t2,)) if t2 else None
            last = self.q1("SELECT MAX(id) AS i FROM events WHERE thread_id=? AND type='user'", (t2,)) if t2 else None
            return r and first and last and last["i"] != first["i"]
        a = self.wait_for("the Chief's answer", answered, 60)
        self.link("answered", "The Chief answers the question with a follow-up in the task", bool(a))

        def accepted():
            return {t: v for t, v in cw.accepted([x for x in (t1, t2) if x]).items()}
        self.wait_for("both tasks accepted", lambda: len(accepted()) == 2, 150)
        acc = accepted()
        page = os.path.isfile(os.path.join(self.tmp, "ws", shop["id"], "index.html"))
        done_ev = [r["payload"] for r in self.store.query_all(
            "SELECT payload FROM chief_wake_events WHERE kind='task.done' ORDER BY event_id")]
        self.link("ran", "The tasks ran on the slot and wrote their result", page,
                  "index.html in the workspace: %s" % page)
        self.link("back", "Results come back to the Chief as events", len(done_ev) >= 2,
                  "%d task.done event(s) in the Chief's wakes" % len(done_ev))
        self.link("accepted", "The Chief reads each result and accepts it", len(acc) == 2,
                  json.dumps(acc, ensure_ascii=False)[:300])

        rows = []
        for mid in (m1, m2):
            rows += cw.work_rows(cw.links_for([mid]).get(mid, []), info())
        visible = len(rows) == 2 and all(r["status"] == "done" and r["accepted"] and r["tier"] and r["title"]
                                         for r in rows)
        self.link("visible", "The chat shows each task under its message: title, tier, state, acceptance", visible,
                  json.dumps([{"thread": r.get("thread"), "tier": r.get("tier"), "status": r.get("status"),
                               "slot": r.get("slot"), "accepted": bool(r.get("accepted"))} for r in rows]))

    def protocol(self):
        order = ["slot_busy", "wake", "own_seat", "filed", "replied", "question", "answered", "ran", "back",
                 "accepted", "visible"]
        links = [self.links.get(k) or {"id": k, "name": k, "ok": False, "detail": "not reached"} for k in order]
        return {"probe": "chief-chain/1", "ok": all(x["ok"] for x in links), "duration_s": self.elapsed(),
                "links": links, "runs": self.launched, "notes": self.notes}

    def close(self):
        for slug, info in list(getattr(self, "orch", None)._running.items() if getattr(self, "orch", None) else []):
            try:
                info["container"].remove(force=True)
            except Exception:   # noqa: BLE001
                pass
        if getattr(self, "srv", None):
            self.srv.shutdown()
        if not os.environ.get("AIW_PROBE_KEEP"):
            shutil.rmtree(self.tmp, ignore_errors=True)


def markdown(p):
    out = ["# Chief chain probe", "", "Result: **%s** in %ss" % ("all links hold" if p["ok"] else "the chain breaks",
                                                                 p["duration_s"]), "",
           "| # | Link | Holds | Detail |", "|---|---|---|---|"]
    for i, x in enumerate(p["links"], 1):
        out.append("| %d | %s | %s | %s |" % (i, x["name"], "yes" if x["ok"] else "**no**",
                                             str(x.get("detail", "")).replace("|", "/")[:200]))
    if p["notes"]:
        out += ["", "Notes:"] + ["- " + n for n in p["notes"]]
    return "\n".join(out) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", default="")
    a = ap.parse_args(argv)
    probe = Probe()
    try:
        probe.setup()
    except Exception as e:   # noqa: BLE001
        print(json.dumps({"probe": "chief-chain/1", "ok": False, "error": "setup: %r" % e}))
        probe.close()
        return 2
    try:
        probe.walk()
    except Exception as e:   # noqa: BLE001
        probe.notes.append("walk stopped: %r" % e)
    p = probe.protocol()
    probe.close()
    if a.out:
        os.makedirs(a.out, exist_ok=True)
        with open(os.path.join(a.out, "protocol.json"), "w", encoding="utf-8") as f:
            json.dump(p, f, indent=2, ensure_ascii=False)
        with open(os.path.join(a.out, "protocol.md"), "w", encoding="utf-8") as f:
            f.write(markdown(p))
    print(json.dumps(p, ensure_ascii=False))
    return 0 if p["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
