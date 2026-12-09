"""Build/review split, part 2: reviewer slots, the reviewer agent, rework back to the same builder session, escalation
and the flow view for dashboards. See docs/review-runner.md ("Part 2").

The flow around one task (thread):

    plan (waiting) -> build (builder run) -> hand-off file -> review job (AI-free runner, part 1)
        -> reviewer agent (own slot class) -> finding green  -> release (optional deploy) -> live
                                          -> finding rework -> follow-up in the SAME builder thread (resumes its parked
                                             session, urgent in the queue) -> new hand-off = next round
        -> round limit reached with rework -> escalated (a human decides; event + optional notify command)

Agents never talk to the API. They exchange two small files in the project workspace (``.aiwerkstatt/`` in the
workspace root, read by the web app with no symlink following and a size cap, then removed):

  ``handoff.json``         written by the builder: {commit, branch?, checks, hint?, release?}
  ``review-finding.json``  written by the reviewer: the finding (``review-finding/1``, see review_jobs.check_finding)

This module holds the rules; the web app injects the side effects (create a task, add an event, deploy), so the tests
run without Flask, a database or Docker.
"""
from __future__ import annotations

import errno
import json
import os
import stat
import subprocess
import time

import review_jobs as rj


def _tell_chief(fn, project, *args, **kw):
    """Tell the Chief (company entry C4, docs/chief-events.md); soft: nothing while the area is off, never an error."""
    try:
        if str(project or "").startswith("_"):
            return
        from firm import chief_events as _ce
        getattr(_ce, fn)(project, *args, **kw)
    except Exception:   # noqa: BLE001 - a report must never stop the review flow
        pass

HANDOFF_FILE = "handoff.json"
FINDING_FILE = "review-finding.json"
EXCHANGE_DIR = ".aiwerkstatt"
MAX_FILE = 64 * 1024
NUDGES_MAX = 1                    # reminders for a reviewer that finished without a valid finding
RECENT_S = 24 * 3600              # green / escalated items stay in the flow view this long
TASK_TEXT_MAX = 4000
STAGES = ("plan", "build", "review", "rework", "release", "live")
FORMAT_FLOW = "review-flow/1"


# ---------------------------------------------------------------- reviewer index (thread -> job)

def index_file(data=None):
    return os.path.join(rj.base_dir(data), "reviewers.json")


def reviewer_index(data=None):
    """{reviewer thread id (int): job id}. Read by the orchestrator on every poll (role of an order)."""
    d = rj.read_json(index_file(data), {}) or {}
    out = {}
    for k, v in (d.items() if isinstance(d, dict) else []):
        if str(k).isdigit() and isinstance(v, str):
            out[int(k)] = v
    return out


def _index_add(thread_id, jid, data=None):
    d = {str(k): v for k, v in reviewer_index(data).items()}
    d[str(int(thread_id))] = jid
    rj.write_json(index_file(data), d)


def role_of(thread_id, index):
    return "review" if int(thread_id or 0) in index else "build"


# ---------------------------------------------------------------- slot classes

def review_slot_count(settings, cap):
    """Slots reserved for reviewers: none with an unlimited pool, with the switch off, or with a single slot; the
    builders always keep at least one slot."""
    if cap is None or cap < 2 or (settings or {}).get("mode", "off") == "off":
        return 0
    return max(0, min(int((settings or {}).get("review_slots") or 0), cap - 1))


def pool_full(role, live_build, live_review, cap, review_slots):
    """One rule for "may an order of this role start now?". Reviewer slots take reviewer orders only; builders never
    use them. Without reviewer slots both share the pool as before."""
    if cap is None:
        return False
    if role == "review" and review_slots > 0:
        return live_review >= review_slots
    if review_slots > 0:
        return live_build >= cap - review_slots
    return live_build + live_review >= cap


# ---------------------------------------------------------------- exchange files in the workspace

def read_exchange(ws_root, slug, name, remove=True):
    """Read ``<ws_root>/<slug>/.aiwerkstatt/<name>`` written by an agent. -> (object, error); (None, None) = no file.

    The workspace belongs to the agent, so nothing here follows a symlink (directory or file), only a regular file of at
    most 64 KB is read, and the file is removed after reading (one hand-off = one file)."""
    flags_dir = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
    fds = []
    try:
        try:
            root = os.open(ws_root, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
            fds.append(root)
            sfd = os.open(slug, flags_dir, dir_fd=root)
            fds.append(sfd)
            dfd = os.open(EXCHANGE_DIR, flags_dir, dir_fd=sfd)
            fds.append(dfd)
            ffd = os.open(name, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0), dir_fd=dfd)
            fds.append(ffd)
        except FileNotFoundError:
            return None, None
        except OSError as e:
            if e.errno in (errno.ELOOP, errno.ENOTDIR):
                return None, "%s/%s is not a regular file (symlinks are not followed)" % (EXCHANGE_DIR, name)
            return None, "%s/%s could not be read" % (EXCHANGE_DIR, name)
        st = os.fstat(ffd)
        if not stat.S_ISREG(st.st_mode):
            return None, "%s/%s is not a regular file" % (EXCHANGE_DIR, name)
        if remove:
            try:
                os.unlink(name, dir_fd=dfd)
            except OSError:
                pass
        if st.st_size > MAX_FILE:
            return None, "%s/%s is larger than %d KB" % (EXCHANGE_DIR, name, MAX_FILE // 1024)
        raw = os.read(ffd, MAX_FILE + 1)
        try:
            obj = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            return None, "%s/%s is not valid JSON" % (EXCHANGE_DIR, name)
        if not isinstance(obj, dict):
            return None, "%s/%s must hold a JSON object" % (EXCHANGE_DIR, name)
        return obj, None
    finally:
        for fd in reversed(fds):
            try:
                os.close(fd)
            except OSError:
                pass


# ---------------------------------------------------------------- texts for the agents

BUILD_BLOCK = (
    "🔀 Build/review split is on in this installation: you BUILD, an independent review checks your work.\n"
    "When the change is done:\n"
    "1. Commit your work in this workspace (run `git init` first if it is not a git repository yet; add `.aiwerkstatt/` "
    "to .gitignore; never commit secrets).\n"
    "2. Write the hand-off file `.aiwerkstatt/handoff.json` in the workspace root (do not commit it):\n"
    "   {\"commit\": \"<output of git rev-parse HEAD>\", \"branch\": \"<git branch --show-current>\",\n"
    "    \"checks\": [\"<command that proves the change, e.g. the unit tests>\", "
    "{\"cmd\": \"<a check that needs the network>\", \"target\": \"online\"}],\n"
    "    \"hint\": \"<what changed, what to look at>\", \"release\": \"deploy\" or \"none\"}\n"
    "   The checks run later in a sandbox on exactly that commit (no credentials, no network unless the target is "
    "\"online\"). Do not wait for long test suites yourself; a quick smoke check is enough.\n"
    "3. End your turn with a short summary. You are free at once. If the review finds problems, the rework arrives in "
    "this same conversation with priority: fix it, commit and write a new hand-off file.\n"
    "Without a hand-off file your reply is delivered the usual way (short way, e.g. a one-line fix).\n\n")


def build_block(settings):
    """Text prepended to the first message of a NEW builder task while the switch is probe or on."""
    return BUILD_BLOCK if (settings or {}).get("mode", "off") != "off" else ""


def _step_lines(job):
    out = []
    for s in ((job.get("run") or {}).get("steps") or []):
        head = "%d. [%s] `%s` (target %s, exit %s, %ss%s)" % (
            s.get("nr") or 0, s.get("status") or "?", s.get("cmd") or "", s.get("target") or "local",
            s.get("rc"), s.get("duration_s") if s.get("duration_s") is not None else "?",
            ", from the green cache" if s.get("from_cache") else "")
        if s.get("reason"):
            head += " - " + str(s["reason"])
        out.append(head)
        tail = (s.get("tail") or "").strip()
        if tail and s.get("status") != "green":
            out.append("   last lines:\n" + "\n".join("   | " + ln for ln in tail.splitlines()[-15:]))
    src = (job.get("run") or {}).get("source_error")
    if src:
        out.append("source error: " + str(src)[:400])
    return out or ["(no steps ran)"]


def workspace_has_remote(ws_root, slug):
    """Does the project's workspace git have a network remote at all? -> True / False / None (cannot tell).
    A local-only repository has none: its main branch IS the delivered state, there is nothing to push to."""
    path = os.path.join(ws_root, slug)
    if not os.path.isdir(os.path.join(path, ".git")):
        return None
    try:
        r = subprocess.run(["git", "-C", path, "remote"], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    if r.returncode != 0:
        return None
    return bool(r.stdout.strip())


def merge_text(commit, branch, has_remote=None):
    """The merge instruction of the reviewer brief. Same fast-forward rule with or without a remote; the delivery
    step differs: with a remote the project's own push rule applies, without one the local main branch is the
    result and the proof is a local ancestor check (a missing remote is never a failure)."""
    if not branch or branch in ("main", "master"):
        merge = "the commit is already on %s, nothing to merge." % (branch or "the checked-out branch")
    else:
        merge = ("bring exactly this commit onto the main branch (main or master, whichever exists) with a fast-forward: "
                 "`git fetch . %s:<main branch>` updates it without a checkout; if the main branch is checked out, use "
                 "`git merge --ff-only %s`. Never force. If it is not a fast-forward, decide rework with a finding "
                 "instead." % (commit, commit))
    if has_remote is False:
        merge += (" This repository has no network remote: do not push and do not treat that as a problem; the local "
                  "main branch is the delivered state. Prove it with `git merge-base --is-ancestor %s <main branch>` "
                  "(exit 0) and name that line in your summary." % commit)
    elif has_remote:
        merge += " The repository has a remote: after the fast-forward push the main branch (never force)."
    return merge


def reviewer_brief(job, settings, builder_title, task_text, has_remote=None):
    jid, rnd = job.get("id"), int(job.get("round") or 1)
    commit = job.get("commit") or ""
    branch = job.get("branch") or ""
    release = job.get("release") or "none"
    merge = merge_text(commit, branch, has_remote)
    lines = [
        "🔍 You are the REVIEWER of review job %s (round %d of at most %d) for the task \"%s\" (task #%s)."
        % (jid, rnd, int(settings.get("rounds_max") or rj.ROUNDS_MAX_DEFAULT), builder_title, job.get("thread_id")),
        "You decide green or rework; you do not build the feature yourself.",
        "",
        "Commit under review: %s%s" % (commit, (" (branch %s)" % branch) if branch else ""),
        "Builder's note: %s" % (job.get("hint") or "-"),
        "Release after green: %s" % release,
        "",
        "The AI-free review runner already ran the checks on exactly this commit (all steps, also after a red one):",
    ] + _step_lines(job) + [
        "",
        "What to do:",
        "- Read the change: `git show --stat %s` and `git diff %s~1 %s` (or against the branch base). The workspace is "
        "shared with the builder: change, commit or check out nothing, except the merge on green below."
        % (commit, commit, commit),
        "- Judge it against the task (below), the check results and, for anything visible, the layout duty "
        "(scripts/layout_check.py if the project has it: phone 390 and wide 1512, light and dark).",
        "- Write your decision to `.aiwerkstatt/review-finding.json` in the workspace root:",
        "  {\"job\": \"%s\", \"decision\": \"green\" or \"rework\", \"summary\": \"...\", "
        "\"layout\": \"<the LAYOUT line, if anything visible changed>\"," % jid,
        "   \"override_reason\": \"<only for green although a check is red: why, at least 15 characters>\",",
        "   \"findings\": [{\"file\": \"...\", \"line\": 12, \"expected\": \"...\", \"measured\": \"...\", "
        "\"severity\": \"critical|high|medium|low\", \"photo\": \"\"}]}",
        "  Rework needs at least one finding with a concrete expectation; the builder receives exactly these findings.",
        "- On green: " + merge,
        "- End your turn with one line: REVIEW: green %s or REVIEW: rework %s." % (jid, jid),
        "",
        "The builder's task:",
        "---",
        (task_text or "(no task text)")[:TASK_TEXT_MAX],
    ]
    return "\n".join(lines)


def rework_message(job, finding, rounds_max):
    rnd = int(job.get("round") or 1)
    last = rnd + 1 >= int(rounds_max)
    return ("🔁 Rework from the review (round %d of %d), job %s, commit %s.\n\n%s\n\n"
            "Fix every finding, commit, and write a new hand-off file `.aiwerkstatt/handoff.json` (new commit): "
            "{\"commit\": \"<git rev-parse HEAD>\", \"branch\": \"%s\", \"checks\": %s, \"hint\": \"<what you fixed>\", "
            "\"release\": \"%s\"}.%s" % (
                rnd, int(rounds_max), job.get("id"), (job.get("commit") or "")[:12], rj.rework_text(job, finding),
                job.get("branch") or "<branch>",
                json.dumps([c["cmd"] if c.get("target") == "local" else {"cmd": c["cmd"], "target": c["target"]}
                            for c in (job.get("checks") or [])], ensure_ascii=False),
                job.get("release") or "none",
                " This is the last round: if the next review still finds problems, a human decides." if last else ""))


def escalation_text(job, finding, rounds_max):
    return ("🛑 Review escalated: round %d of %d still needs rework, so a human decides now (job %s, task #%s, "
            "commit %s).\n\n%s" % (int(job.get("round") or 1), int(rounds_max), job.get("id"), job.get("thread_id"),
                                    (job.get("commit") or "")[:12], rj.rework_text(job, finding)))


def notify(text, raw=None):
    """Optional operator channel. With the company notifier on and a channel set, the text goes through it (level A,
    washed, retried); otherwise the old hook: ``AIWERKSTATT_REVIEW_NOTIFY`` = JSON list (a command), the text goes
    through stdin, never through the command line. Not set -> True (the event in the task and the flow view remain)."""
    from firm import notify as firm_notify
    return firm_notify.deliver(text, "AIWERKSTATT_REVIEW_NOTIFY", source="review", raw=raw)


# ---------------------------------------------------------------- the flow (side effects injected)

class Flow:
    """Drives part 2. ``hooks`` (all callables, injected by the web app):

      get_project(pid) -> project dict or None
      thread_title(tid) -> str
      task_text(tid) -> the first user text of the thread (the task)
      thread_open(tid) -> True while the thread has work that could still run
      create_thread(project, title, body, model, effort) -> new thread id          (reviewer task)
      create_comment(project, tid, text, urgent) -> task id                          (rework / reminder)
      add_event(tid, text)                                                           (a "review" line in the task)
      deploy(pid, tid) -> bool                                                       (release "deploy" after green)
      notify(text) -> bool
      log(msg)
    """

    def __init__(self, hooks, ws_root, data=None, clock=time.time):
        self.h = hooks
        self.ws_root = ws_root
        self.data = data
        self.clock = clock

    def _log(self, msg):
        try:
            self.h["log"](msg)
        except Exception:  # noqa: BLE001
            pass

    def _event(self, tid, text):
        try:
            self.h["add_event"](int(tid), text)
        except Exception as e:  # noqa: BLE001 — an event is information, never a reason to stop the flow
            self._log("event for task %s failed: %r" % (tid, e))

    def settings(self):
        return rj.load_mode(self.data)

    # ---- a task replied ------------------------------------------------
    def on_reply(self, project_id, thread_id):
        """Called for every agent reply. -> "review" (a reviewer replied), "handed_over" (a builder handed over), or
        None (nothing to do: the reply is delivered the usual way, including the deploy)."""
        thread_id = int(thread_id)
        idx = reviewer_index(self.data)
        if thread_id in idx:
            self._reviewer_replied(project_id, thread_id, idx[thread_id])
            return "review"
        req, err = read_exchange(self.ws_root, project_id, HANDOFF_FILE)
        if err:
            self._event(thread_id, "⚠️ Hand-off not accepted: %s. The reply is delivered the usual way." % err)
            return None
        if req is None:
            return None
        project = self.h["get_project"](project_id)
        req = dict(req, thread_id=thread_id)
        job, created, err = rj.hand_over(req, project, "builder", data=self.data, now=self.clock())
        if err:
            self._event(thread_id, "⚠️ Hand-off not accepted: %s. The reply is delivered the usual way." % err)
            return None
        self._event(thread_id, "🔍 Handed over for review: job %s, commit %s, %d check(s)%s. The builder is free; the "
                               "review runs the checks, then a reviewer decides." % (
                                   job["id"], (job.get("commit") or "")[:12], len(job.get("checks") or []),
                                   "" if created else " (this commit was already handed over)"))
        self._log("task %s handed over %s (%s)" % (thread_id, job["id"], "new" if created else "existing"))
        return "handed_over"

    def _reviewer_replied(self, project_id, thread_id, jid):
        job = rj.read_job(jid, self.data)
        if not job or job["phase"] not in ("waiting_review", "in_review"):
            read_exchange(self.ws_root, project_id, FINDING_FILE)        # a late file must not linger
            return
        data, err = read_exchange(self.ws_root, project_id, FINDING_FILE)
        if data is not None and not err:
            named = str(data.get("job") or jid)
            if named != jid:
                err = "the finding names job %s, but this reviewer reviews %s" % (named[:20], jid)
            else:
                _, err = rj.record_finding(jid, data, "reviewer:%d" % thread_id, store_dir=self.data,
                                           now=self.clock())
                if not err:
                    self._log("job %s: reviewer %s decided %s" % (jid, thread_id, data.get("decision")))
                    return
        self._remind(job, thread_id, err or "no finding file was written")

    def _remind(self, job, reviewer_tid, why):
        """A reviewer finished without a valid finding: one reminder in the same session, then a human decides."""
        rev = dict((job.get("run") or {}).get("reviewer") or {})
        n = int(rev.get("nudges") or 0)
        project = self.h["get_project"](job.get("project"))
        if n < NUDGES_MAX and project:
            def upd(run):
                r = dict(run.get("reviewer") or {})
                r["nudges"] = n + 1
                run["reviewer"] = r
            rj.update_run(job["id"], upd, self.data)
            self.h["create_comment"](project, reviewer_tid,
                                     "Your review of job %s is not recorded: %s. Write the decision to "
                                     "`.aiwerkstatt/review-finding.json` (format as in your first message) and end "
                                     "your turn." % (job["id"], why), True)
            self._log("job %s: reminder to reviewer %s (%s)" % (job["id"], reviewer_tid, why))
            return
        first = {}

        def stuck(run):
            r = dict(run.get("reviewer") or {})
            if r.get("stuck"):
                return False
            r["stuck"] = int(self.clock())
            run["reviewer"] = r
            first["ok"] = True
        rj.update_run(job["id"], stuck, self.data)
        if first:
            text = ("⚠️ The reviewer of job %s finished without a valid finding (%s). The job waits for a human "
                    "decision (POST /api/review/jobs/%s/finding)." % (job["id"], why, job["id"]))
            self._event(job["thread_id"], text)
            self.h["notify"](text)

    # ---- the periodic tick -----------------------------------------------
    def tick(self):
        settings = self.settings()
        for j in rj.list_jobs(self.data):
            try:
                if j["phase"] == "waiting_review" and settings["reviewer"] == "agent" and not (j.get("run") or {}).get("reviewer"):
                    self.start_reviewer(j, settings)
                elif j["phase"] == "in_review":
                    self._check_reviewer_alive(j)
                elif j["phase"] in ("green", "rework") and not (j.get("run") or {}).get("after"):
                    self.after_finding(j, settings)
            except Exception as e:  # noqa: BLE001 — one job must never stop the flow
                self._log("job %s: %r" % (j.get("id"), e))

    def start_reviewer(self, job, settings):
        project = self.h["get_project"](job.get("project"))
        if not project:
            return None
        title = self.h["thread_title"](job["thread_id"]) or "task #%s" % job["thread_id"]
        claimed = {}

        def claim(run):
            if run.get("reviewer") or run.get("status") != "ran" or run.get("cancelled"):
                return False
            run["reviewer"] = {"thread_id": None, "since": int(self.clock()), "nudges": 0}
            claimed["ok"] = True
        rj.update_run(job["id"], claim, self.data)
        if not claimed:
            return None
        body = reviewer_brief(job, settings, title, self.h["task_text"](job["thread_id"]),
                              has_remote=workspace_has_remote(self.ws_root, job.get("project") or ""))
        short = title if len(title) <= 60 else title[:59].rstrip() + "…"
        try:
            tid = self.h["create_thread"](project, "🔍 Review · %s · round %s" % (short, job.get("round")), body,
                                          settings.get("reviewer_model") or None, settings.get("reviewer_effort") or None)
        except Exception:
            rj.update_run(job["id"], lambda run: run.pop("reviewer", None), self.data)    # next tick tries again
            raise
        _index_add(tid, job["id"], self.data)

        def mark(run):
            r = dict(run.get("reviewer") or {})
            r["thread_id"] = int(tid)
            run["reviewer"] = r
        rj.update_run(job["id"], mark, self.data)
        self._event(job["thread_id"], "🔍 Review started: job %s, reviewer task #%s (checks %s)." % (
            job["id"], tid, "all green" if (job.get("run") or {}).get("green") else "with red steps"))
        self._log("job %s: reviewer task %s started" % (job["id"], tid))
        return tid

    def _check_reviewer_alive(self, job):
        rev = (job.get("run") or {}).get("reviewer") or {}
        tid = rev.get("thread_id")
        if not tid or rev.get("stuck") or job.get("finding"):
            return
        if self.clock() - int(rev.get("since") or 0) < 120 or self.h["thread_open"](int(tid)):
            return
        # the reviewer's run ended without a reply that carried a finding (failed, stopped, gave up)
        self._remind(job, int(tid), "the review task ended without a finding")

    def after_finding(self, job, settings):
        """Act once on a recorded finding (from the reviewer or from the API): rework goes back to the builder, the
        round limit escalates, green optionally deploys. The marker is written first: at most once, never twice."""
        decision = (job.get("finding") or {}).get("decision")
        rounds_max = int(settings.get("rounds_max") or rj.ROUNDS_MAX_DEFAULT)
        escalate = decision == "rework" and int(job.get("round") or 1) >= rounds_max
        won = {}

        def mark(run):
            if run.get("after"):
                return False
            run["after"] = int(self.clock())
            if escalate:
                run["escalated"] = run["after"]
            won["ok"] = True
        rj.update_run(job["id"], mark, self.data)
        if not won:
            return None
        finding = job.get("finding") or {}
        tid = int(job["thread_id"])
        project = self.h["get_project"](job.get("project"))
        _tell_chief("review_result", job.get("project"), tid, decision, round_=job.get("round"), job=job.get("id"),
                    commit=job.get("commit") or "")
        if decision == "rework" and escalate:
            _tell_chief("task_escalated", job.get("project"), tid, round_=job.get("round"), job=job.get("id"))
            text = escalation_text(job, finding, rounds_max)
            self._event(tid, text)
            ok = self.h["notify"](text)
            self._log("job %s: escalated after %s round(s)%s" % (job["id"], job.get("round"), "" if ok else
                                                                 " (notify command failed)"))
            return "escalated"
        if decision == "rework":
            if not project:
                return None
            _tell_chief("task_rework", job.get("project"), tid, round_=job.get("round"), job=job.get("id"))
            task_id = self.h["create_comment"](project, tid, rework_message(job, finding, rounds_max), True)
            rj.update_run(job["id"], lambda run: run.__setitem__("rework_task", task_id), self.data)
            self._log("job %s: rework sent back to task %s (task id %s)" % (job["id"], tid, task_id))
            return "rework"
        # green
        summary = (finding.get("summary") or "").strip()
        release = (job.get("release") or "").strip().lower()
        self._event(tid, "✅ Review green: job %s, round %s, commit %s.%s" % (
            job["id"], job.get("round"), (job.get("commit") or "")[:12], (" " + summary) if summary else ""))
        if release in ("deploy", "live") and project:
            ok = bool(self.h["deploy"](job["project"], tid))
            rj.update_run(job["id"], lambda run: run.__setitem__("deployed", {"time": int(self.clock()), "ok": ok}),
                          self.data)
            self._event(tid, "🚀 Deployed after the green review." if ok else
                        "⚠️ The deploy after the green review did not go live (see the live feed).")
        return "green"


# ---------------------------------------------------------------- the flow view (dashboards)

def _stage_of(job, queued, live):
    ph = job["phase"] if job else None
    if ph in rj.OPEN:
        return "review"
    if ph == "rework":
        return "rework"                    # also while the rework follow-up waits or runs in the builder session
    if live:
        return "build"
    if queued:
        return "plan"
    if ph == "escalated":
        return "escalated"
    if ph == "green":
        dep = (job.get("run") or {}).get("deployed") or {}
        return "live" if dep.get("ok") else "release"
    return None


def _timeline(jobs, build_start, now):
    steps = []
    prev_end = build_start
    for j in sorted(jobs, key=lambda x: int(x.get("round") or 0)):
        run = j.get("run") or {}
        f = j.get("finding") or {}
        ho = int(j.get("handed_over") or 0) or None
        steps.append({"stage": "build" if int(j.get("round") or 1) == 1 else "rework", "from": prev_end, "to": ho})
        end = int(f.get("time") or 0) or int(run.get("cancelled") or 0) or None
        steps.append({"stage": "review", "from": ho, "to": end, "job": j.get("id"),
                      "result": j["phase"] if j["phase"] not in rj.OPEN else None})
        prev_end = end
        if j["phase"] == "green":
            dep = run.get("deployed") or {}
            steps.append({"stage": "release", "from": end, "to": dep.get("time") if dep.get("ok") else None})
            if dep.get("ok"):
                steps.append({"stage": "live", "from": dep.get("time"), "to": None})
    return steps


def flow_view(jobs, waiting, live, thread_info, settings, slots, index=None, now=None):
    """The ``review-flow/1`` answer.

    jobs: combined jobs (review_jobs.list_jobs); waiting: [{thread_id, slug, since}] orders in the queue;
    live: {thread_id: {slug, started, role}} running agents; thread_info(tid) -> {title, project, started} or None;
    settings: review_jobs.load_mode(); slots: {max, active, review_slots, busy_build, busy_review}.
    Additive only: dashboards read these fields, new ones may appear, none disappears."""
    now = int(now or time.time())
    index = index or {}
    rev_threads = set(index)
    by_thread = {}
    for j in jobs:
        by_thread.setdefault(int(j.get("thread_id") or 0), []).append(j)
    queued = {int(w.get("thread_id") or 0): w for w in waiting}
    tids = set(by_thread) | set(queued) | set(int(t) for t in live)
    items = []
    for tid in sorted(tids):
        if not tid or tid in rev_threads:
            continue
        mine = [j for j in by_thread.get(tid, []) if j["phase"] != "cancelled"]
        job = max(mine, key=lambda j: int(j.get("round") or 0)) if mine else None
        lv = live.get(tid)
        stage = _stage_of(job, tid in queued, lv)
        if stage is None:
            continue
        info = thread_info(tid) or {}
        if job:
            run, f = job.get("run") or {}, job.get("finding") or {}
            last = max(int(f.get("time") or 0), int(((run.get("deployed") or {}).get("time")) or 0),
                       int(job.get("handed_over") or 0))
            if stage in ("live", "release", "escalated") and now - last > RECENT_S and not lv and tid not in queued:
                continue
        build_start = info.get("started") or (lv or {}).get("started")
        steps = _timeline(mine, build_start, now) if mine else []
        if stage in ("plan", "build") and not mine:
            steps = [{"stage": stage, "from": (queued.get(tid) or {}).get("since") if stage == "plan" else build_start,
                      "to": None}]
        since = next((s["from"] for s in reversed(steps) if s.get("to") is None), None) if steps else None
        run = (job or {}).get("run") or {}
        items.append({
            "thread_id": tid, "title": info.get("title") or "", "project": info.get("project") or (lv or {}).get("slug")
            or (queued.get(tid) or {}).get("slug") or (job or {}).get("project"),
            "stage": stage, "since": since,
            "job": (job or {}).get("id"), "round": (job or {}).get("round"),
            "rounds_max": int(settings.get("rounds_max") or rj.ROUNDS_MAX_DEFAULT),
            "job_phase": (job or {}).get("phase"), "commit": ((job or {}).get("commit") or "")[:12] or None,
            "branch": (job or {}).get("branch") or None, "release": (job or {}).get("release") or None,
            "checks_green": run.get("green") if run.get("status") == "ran" else None,
            "findings": len(((job or {}).get("finding") or {}).get("findings") or []),
            "reviewer_thread": (run.get("reviewer") or {}).get("thread_id"),
            "working": bool(lv), "waiting": tid in queued,
            "steps": steps,
        })
    order = {s: i for i, s in enumerate(STAGES + ("escalated",))}
    items.sort(key=lambda it: (order.get(it["stage"], 9), -(it["since"] or 0)))
    counts = {s: 0 for s in STAGES + ("escalated",)}
    for it in items:
        counts[it["stage"]] = counts.get(it["stage"], 0) + 1
    leads = []
    for tid, js in by_thread.items():
        green = [j for j in js if j["phase"] == "green"]
        if not green:
            continue
        first = min(int(j.get("handed_over") or 0) for j in js if j.get("handed_over"))
        t_green = int((green[-1].get("finding") or {}).get("time") or 0)
        if first and t_green >= first and now - t_green <= 7 * 86400:
            leads.append(t_green - first)
    leads.sort()
    return {"format": FORMAT_FLOW, "time": now, "mode": settings.get("mode"),
            "settings": {k: settings.get(k) for k in ("review_slots", "rounds_max", "reviewer", "probe_max")},
            "slots": slots, "stages": list(STAGES), "counts": counts, "items": items,
            "jobs": rj.counts(jobs),
            "review_lead_median_s": leads[len(leads) // 2] if leads else None}
