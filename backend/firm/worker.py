"""The ``firm`` worker: a long-lived process for the company schedulers.

Runs in its own container (same image as ``web``, entry ``python -m firm.worker``, see
docker-compose.yml), so background work no longer has to live inside ``import app``. Jobs:

  firm-worker            heartbeat of the worker itself in the service register (every tick)
  firm-events-retention  deletes events older than 30 days (every hour)
  update-watch           update watch of opted-in containers (every minute, docs/update-watch.md)
  firm-book-deadlines    deadline watch of the request book, one bundled event per round (every 15 minutes)
  issue-watch            issue watch of the watched repos (every minute; each repo at its poll period, docs/issue-watch.md)
  firm-plans             project plans: read finished entries, file ready ones (every minute, docs/firm-plans.md)
  firm-notify            events to messages by level, delivery with quiet hours and bundling (every 30 seconds)
  firm-night-report      builds the night report once its time has come (every minute, docs/notify.md)
  firm-knowledge         file watcher of the knowledge store: index, revisions, INDEX.md (every tick, docs/knowledge-store.md)
  chief                  Chief runtime: collect events, wake per batch, nightly compaction (every tick, docs/chief-runtime.md)

Every tick the worker writes a heartbeat file ``<data>/firm/worker.alive`` (also while the master
switch is off; that is all it does then, it never opens the database). ``--health`` checks that file
and is the container health check. A job is skipped and reported ``off`` while its area switch is
off or its kill switch file ``<data>/firm/OFF-<name>`` exists. A failing job is reported ``error``
with the first line of the message and retried at its next period; it never stops the worker.

    python -m firm.worker            run until SIGTERM / SIGINT
    python -m firm.worker --once     one tick (tests, manual check)
    python -m firm.worker --health   exit 0 when the heartbeat is fresh, else 1

Environment: AIWERKSTATT_FIRM (master switch), AIWERKSTATT_FIRM_TICK (seconds, default 30).
"""
import os
import signal
import sys
import threading
import time

from . import audit, book, events, night_report, notify, register, store, switches

NAME = "firm-worker"


def tick_s():
    try:
        return max(1.0, float(os.environ.get("AIWERKSTATT_FIRM_TICK", "30")))
    except ValueError:
        return 30.0


class Job:
    def __init__(self, name, title, purpose, every_s, switch, fn):
        self.name, self.title, self.purpose = register.check_name(name), title, purpose
        self.every_s, self.switch, self.fn = every_s, switch, fn
        self.next_at = 0.0


def _retention():
    n = events.prune()
    if switches.enabled("notify"):
        n += notify.prune()
    return "removed %d old events and messages" % n if n else "nothing to remove"


_watch = None


def _update_watch():
    """One round of the update watch (docs/update-watch.md). Docker is reached only through the socket proxy and
    only from here; the connection is opened on the first round with the area switched on."""
    global _watch
    if _watch is None:
        from . import docker_source, update_watch
        src = docker_source.DockerSource()
        _watch = update_watch.UpdateWatch(src, docker_source.UpdaterExecutor(src))
    return _watch.run_once()


_issues = None


def _issue_watch():
    """One round of the issue watch (docs/issue-watch.md): poll due repos (ETag), reconcile daily, deadlines,
    close finished tasks; then the flow of entry I2: start analyses the setting allows, fold finished ones in, look
    for the proof in new releases, draft the final reply and the close. Like the Chief, the worker files the analysis
    run and an automatic task through the engine; nothing reaches the forge without a click unless the reporter may
    run alone."""
    global _issues
    if _issues is None:
        from . import issue_flow, issue_watch
        create, note = issue_watch.engine_task_creator()
        watch = issue_watch.IssueWatch(issue_watch.http_forge_for, create_task=create, add_note=note,
                                       thread_status=issue_watch.thread_status)
        _issues = (watch, issue_flow.IssueFlow(watch))
    watch, flow = _issues
    return "%s; %s" % (watch.run_once(), flow.run_once())


def _deadlines():
    return book.check_deadlines()


def _plans():
    from . import plans      # lazy: loads the plan engine only while the plans area is on
    return plans.job()


def _knowledge():
    from . import knowledge   # lazy: the store is loaded only while the knowledge area is on
    return knowledge.job()


def _chief():
    from . import chief       # lazy: loads the Chief runtime only while its area is on
    return chief.job()


def default_jobs():
    return [
        Job(NAME, "Company worker", "Runs the company schedulers and reports its heartbeat here",
            None, "register", lambda: "alive"),
        Job("firm-events-retention", "Event retention",
            "Deletes internal events older than %d days" % events.RETENTION_DAYS, 3600, "events", _retention),
        Job("update-watch", "Update watch",
            "Checks opted-in containers for new images; observe by default, apply with before/after check and "
            "rollback", 60, "update_watch", lambda: _update_watch()),
        Job("firm-book-deadlines", "Deadline watch",
            "Bundles overdue requests into one event per round, never one message per request", 900, "book",
            _deadlines),
        Job("issue-watch", "Issue watch",
            "Reads issues and comments of watched repos (ETag, rate limit), keeps the reporter ledger, watches answer "
            "deadlines, sandboxed analyses and the proof in new releases; posts nothing without a click unless the "
            "reporter may run alone", 60, "issues", lambda: _issue_watch()),
        Job("firm-plans", "Project plans",
            "Reads finished plan entries and files every ready entry of an approved plan as a task", 60, "plans", _plans),
        Job("firm-notify", "Notifier",
            "Turns events into messages by level (A now, B bundled, C report only, D counted) and delivers them "
            "outside quiet hours", 30, "notify", notify.run),
        Job("firm-knowledge", "Knowledge index",
            "Watches the knowledge folder: re-indexes changed files, keeps their revisions and INDEX.md; adopts the old "
            "knowledge folders once", None, "knowledge", _knowledge),
        Job("firm-night-report", "Night report",
            "Builds the report from every registered section at the set time and announces it", 60, "reports",
            night_report.run_due),
        Job("chief", "Chief agent",
            "Collects events, wakes the Chief once per batch (debounced, at once for a person), resumes its session "
            "and compacts it nightly", None, "chief", _chief),
    ]


def heartbeat_path():
    return os.path.join(store.data_dir(), "worker.alive")


def write_heartbeat(now=None):
    store.ensure_data_dir()
    path = heartbeat_path()
    tmp = "%s.%d.tmp" % (path, os.getpid())
    with open(tmp, "w", encoding="utf-8") as f:
        f.write("%d\n" % int(time.time() if now is None else now))
    os.replace(tmp, path)


def healthy(now=None):
    """True when the heartbeat file is younger than three ticks (at least 90 s)."""
    try:
        age = (time.time() if now is None else now) - os.path.getmtime(heartbeat_path())
    except OSError:
        return False
    return age < max(90.0, 3 * tick_s())


class Worker:
    def __init__(self, jobs=None):
        self.jobs = default_jobs() if jobs is None else jobs
        self.stop = threading.Event()
        self._started = False
        self._last_state = {}

    def _log(self, name, state, detail):
        if self._last_state.get(name) != (state, detail if state == "error" else ""):
            self._last_state[name] = (state, detail if state == "error" else "")
            print("[firm] %s %s %s" % (name, state, detail), flush=True)

    def _start(self):
        """First tick with the master switch on: announce the jobs, record the start."""
        if register.enabled():
            for j in self.jobs:
                register.announce(j.name, j.title, j.purpose, switch=j.switch, every_s=j.every_s)
        audit.append(NAME, "worker.start", "", {"jobs": [j.name for j in self.jobs]})
        events.emit("firm.worker.started", {"jobs": [j.name for j in self.jobs]})
        self._started = True

    def tick(self, now=None):
        """One round: heartbeat file, then every due job. Returns {job name: state}."""
        t = time.time() if now is None else now
        write_heartbeat(t)
        if not switches.master_on():
            return {}
        if not self._started:
            self._start()
        result = {}
        for j in self.jobs:
            if t < j.next_at:
                continue
            period = j.every_s or tick_s()
            j.next_at = t + period
            if not switches.enabled(j.switch):
                state, detail, ran = "off", "area switch %s is off" % switches.area_env(j.switch), False
            elif register.is_off(j.name):
                state, detail, ran = "off", "kill switch file OFF-%s exists" % j.name, False
            else:
                try:
                    state, detail, ran = "ok", str(j.fn() or ""), True
                except Exception as e:   # one broken job must never stop the worker
                    state, detail, ran = "error", "%s: %s" % (type(e).__name__, e), True
            result[j.name] = state
            self._log(j.name, state, detail)
            if register.enabled():
                try:
                    register.beat(j.name, state, detail, ran=ran, next_run=j.next_at, now=t)
                except Exception as e:
                    self._log(j.name, "error", "register: %s" % e)
        return result

    def run(self):
        self._install_signals()
        print("[firm] worker started (master switch %s, tick %ss)"
              % ("on" if switches.master_on() else "off", tick_s()), flush=True)
        while not self.stop.is_set():
            try:
                self.tick()
            except Exception as e:   # e.g. database locked for longer than the busy timeout
                print("[firm] tick failed: %s: %s" % (type(e).__name__, e), file=sys.stderr, flush=True)
            self.stop.wait(tick_s())
        if self._started:
            try:
                audit.append(NAME, "worker.stop", "")
            except Exception:
                pass
        store.close()
        print("[firm] worker stopped", flush=True)

    def _install_signals(self):
        if threading.current_thread() is not threading.main_thread():
            return
        for sig in (signal.SIGTERM, signal.SIGINT):
            signal.signal(sig, lambda *_: self.stop.set())


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if "--health" in argv:
        return 0 if healthy() else 1
    w = Worker()
    if "--once" in argv:
        print(w.tick())
        return 0
    w.run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
