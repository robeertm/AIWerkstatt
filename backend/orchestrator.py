"""Orchestrator — launches one ephemeral agent-runner container per task.

Each agent run gets its own container instead of relying on host-level user
isolation. The orchestrator runs INSIDE the web container and talks to the Docker
daemon ONLY through the hardened socket proxy (`DOCKER_HOST=tcp://dockerproxy:2375`).
It never touches the raw socket, and the containers it starts are unprivileged
(cap-drop ALL, no-new-privileges, no docker access).

Decoupling is by files, exactly like the proven design:
  * the engine drops a descriptor in ``/data/task-queue/<id>.json``,
  * the orchestrator starts an agent-runner (or feeds a live one via the inbox),
  * the agent-runner streams typed events into the shared ``events`` volume,
  * the engine ingests those events into SQLite.

Descriptor shape (written by the engine):
  {id, slug, thread_id, repo, kind: new|followup|compact|stop,
   text, provider, model, effort, session_id?, allowed_tools?}

Volumes (all owned by uid 10001, shared with the runner):
  workspaces → /workspaces/<slug>   events → /events   inbox → /inbox/<thread>
"""
from __future__ import annotations

import calendar
import json
import os
import shutil
import tempfile
import threading
import time

import config
import eta
import pool_slots
import providers
import queue_priority
import review_flow
import review_jobs
import context_pack
import runner_network
import store
from firm import chief as chief_runtime
from firm import issue_flow
import db
import engine
import machines
import update_guard
from scrub.scan import scan_tree

try:
    import docker  # docker-py
except Exception:  # pragma: no cover - import guard for tooling
    docker = None

APP_UID = os.environ.get("AIWERKSTATT_APP_UID", "10001")
TASK_QUEUE = os.path.join(config.DATA, "task-queue")
PRIORITY_FILE = os.path.join(config.DATA, queue_priority.FILE_NAME)


def _round60(x):
    return None if x is None else int(60 * round(float(x) / 60))


def _utc_epoch(iso):
    """Task timestamps are UTC ("2026-11-12T10:00:00Z"); None when missing or unreadable."""
    try:
        return calendar.timegm(time.strptime(str(iso)[:19], "%Y-%m-%dT%H:%M:%S")) if iso else None
    except ValueError:
        return None


def _run_brief(e):
    return {"run": e.get("run"), "title": e.get("title"), "profile": e.get("profile"), "kind": e.get("kind"),
            "state": e.get("state"), "phase": e.get("phase"), "phase_name": e.get("phase_name"),
            "phase_index": e.get("phase_index"), "phase_count": e.get("phase_count"), "progress": e.get("progress"),
            "after": e.get("after") or [], "eta_s": _round60(e.get("eta_s")), "lo_s": _round60(e.get("lo_s")),
            "hi_s": _round60(e.get("hi_s")), "eta_text": e.get("text"), "reliability": e.get("reliability"),
            "start": e.get("start"), "line": eta.line(e, with_title=True)}
FIRST_DIR = "/inbox"          # per-thread subdir created here
EVENTS_BIND = "/events"
# Same variable the web side already reads (app.py, publish.py); only tests change it.
WORKSPACES_BIND = os.environ.get("AIWERKSTATT_WORKSPACES", "/workspaces")
INBOX_BIND = "/inbox"
# Claude's session store (~/.claude) otherwise lives INSIDE the ephemeral runner and is lost
# when the container exits — so `--resume <sid>` in the next follow-up's fresh container always
# fails instantly (empty result → the run is marked "did not finish cleanly"). Persist it per
# thread on the internal, never-published events volume so a follow-up can resume with full
# context. Shared by web (which creates/inspects it) and every runner (which reads/writes it).
AGENTHOME_BIND = "/events/agenthome"

# Actual Docker volume names (compose gives them explicit names). The runner and
# the web container must reference the SAME names on the daemon.
VOL_WORKSPACES = os.environ.get("AIWERKSTATT_VOL_WORKSPACES", "aiwerkstatt-workspaces")
VOL_EVENTS = os.environ.get("AIWERKSTATT_VOL_EVENTS", "aiwerkstatt-events")
VOL_INBOX = os.environ.get("AIWERKSTATT_VOL_INBOX", "aiwerkstatt-inbox")
# 📚 Shared project vault: a persistent per-project knowledge base the agent reads at the
# start of every run and appends learnings to, so knowledge survives across runs. Mounted
# read/write into every agent-runner (and into web, which seeds + serves it for the UI).
VOL_VAULT = os.environ.get("AIWERKSTATT_VOL_VAULT", "aiwerkstatt-vault")
VAULT_BIND = "/vault"
# Optional knowledge sources for the context pack (new runs). Both are folders as seen by THIS process;
# nothing is inserted when they are unset or empty. MEMORY.md is never inserted, only an index_*.md excerpt.
KNOWLEDGE_DIR = os.environ.get("AIWERKSTATT_KNOWLEDGE_DIR", "")
MEMORY_DIR = os.environ.get("AIWERKSTATT_MEMORY_DIR", "")


def store_dir() -> str:
    """The company knowledge store folder while the knowledge area is on, else '' (nothing changes)."""
    try:
        from firm import knowledge
        if knowledge.enabled():
            r = knowledge.root()
            return r if os.path.isdir(r) else ""
    except Exception:    # noqa - the company part must never block a run
        pass
    return ""


def reading_setting(slug: str) -> str:
    """Project setting for the reading proof: 'on', 'off' or '' (= follow AIW_READING_PROOF). Ignored while the
    knowledge area is off, so a switched-off installation behaves as before."""
    try:
        from firm import knowledge
        if not knowledge.enabled():
            return ""
        row = db.query_one("SELECT reading_proof FROM projects WHERE id = ?", (slug,))
        v = ((row["reading_proof"] if row else "") or "").strip().lower()
        return v if v in ("on", "off") else ""
    except Exception:    # noqa
        return ""

MEM_LIMIT = os.environ.get("AIWERKSTATT_RUN_MEM", "2g")
# Fixed worker pool (0.15.0): at most this many agent runs at the same time across ALL projects.
# Further orders wait in the task queue and start strictly in order (lowest task id first) as soon as
# a slot is free. 0 = unlimited (old behaviour).
MAX_PARALLEL_RUNS = int(os.environ.get("AIWERKSTATT_MAX_PARALLEL_RUNS", "5") or 0)
PIDS_LIMIT = int(os.environ.get("AIWERKSTATT_RUN_PIDS", "512"))


def run_nano_cpus(raw=None):
    """CPU cap per agent container (0.40.0): ``AIWERKSTATT_RUN_CPUS`` = number of cores (e.g. ``1.5``).
    Empty, 0, negative or unreadable = no cap (the old behaviour). Returns Docker ``nano_cpus`` or None."""
    raw = os.environ.get("AIWERKSTATT_RUN_CPUS", "") if raw is None else raw
    try:
        cores = float(str(raw).strip() or 0)
    except ValueError:
        return None
    return int(cores * 1e9) if cores > 0 else None

# Scan the app the agent built for hard-coded secrets BEFORE it goes live — the same
# deterministic gate that guards publishing. On by default; set to "0" to opt out.
DEPLOY_SECRET_SCAN = os.environ.get("AIWERKSTATT_DEPLOY_SECRET_SCAN", "1") != "0"

# Used when a project workspace has no Dockerfile of its own: serve it statically.
DEFAULT_DOCKERFILE = (
    "FROM python:3.12-alpine\n"
    "WORKDIR /site\n"
    "COPY . /site\n"
    "EXPOSE 8080\n"
    'CMD ["python", "-m", "http.server", "8080"]\n'
)


def _log(msg):
    print("[orchestrator] %s" % msg, flush=True)


CHIEF_HOME = "/home/runner"                 # exists in the runner image (useradd -m)
CHIEF_TOKEN_FILE = CHIEF_HOME + "/.aiw/token"
MACHINE_TOKEN_FILE = CHIEF_HOME + "/.aiw/machine-token"   # run token of a task with a target machine (remote-machines.md)
# Claude Code tool list of a Chief run: the aiw command and reading, nothing that edits files (docs/chief-runtime.md)
CHIEF_TOOLS = "Bash(aiw:*),Bash(aiw *),Read,Grep,Glob,TodoWrite,TaskCreate,TaskUpdate"


CHIEF_ROLE = "chief"   # the Chief's run: its own seat outside the build/review pool (docs/chief-runtime.md "Own seat")


def chief_network():
    return os.environ.get("AIWERKSTATT_CHIEF_NETWORK", "aiwerkstatt-chief").strip() or "aiwerkstatt-chief"


def chief_env():
    return {"AIW_CHIEF": "1", "AIW_API": os.environ.get("AIWERKSTATT_CHIEF_API", "http://web:8095").strip(),
            "AIW_TOKEN_FILE": CHIEF_TOKEN_FILE, "WK_ALLOWED": CHIEF_TOOLS}


def api_runtime_env(rt):
    """Runner environment of a Chief run on the native tool loop (plan entry C2, docs/chief-runtime.md "Without an agent
    CLI"): which API form, which endpoint, and whether the key is sent (never to a local account's endpoint). The key
    itself stays where it is (the account's credential environment); nothing here is a secret."""
    env = {"WK_RUNTIME": "api_tools", "AIW_API_FORM": str(rt.get("api_form") or "auto")}
    if rt.get("endpoint"):
        env["AIW_API_BASE"] = str(rt["endpoint"])
    if not rt.get("send_key", True):
        env["AIW_API_SEND_KEY"] = "0"
    # optional knobs of the operator (a small local model has a small context window)
    for src, dst in (("AIWERKSTATT_CHIEF_API_CONTEXT", "AIW_API_CONTEXT_WINDOW"),
                     ("AIWERKSTATT_CHIEF_API_MAX_STEPS", "AIW_API_TOOLS_MAX_STEPS")):
        v = os.environ.get(src, "").strip()
        if v.isdigit():
            env[dst] = v
    return env


def chief_stopped():
    try:
        return chief_runtime.killed()
    except Exception:   # noqa: BLE001
        return False


def chief_token_archive(token, name="token"):
    """A tar with ``.aiw/`` (0700) and ``.aiw/<name>`` (0600), both owned by the runner user."""
    import io
    import tarfile
    buf = io.BytesIO()
    uid = int(APP_UID)
    with tarfile.open(fileobj=buf, mode="w") as tar:
        d = tarfile.TarInfo(".aiw")
        d.type, d.mode, d.uid, d.gid, d.mtime = tarfile.DIRTYPE, 0o700, uid, uid, int(time.time())
        tar.addfile(d)
        data = (token + "\n").encode("ascii")
        f = tarfile.TarInfo(".aiw/" + name)
        f.size, f.mode, f.uid, f.gid, f.mtime = len(data), 0o600, uid, uid, int(time.time())
        tar.addfile(f, io.BytesIO(data))
    return buf.getvalue()


def stall_guard_env(environ=None):
    """Stall guard settings for a run (docs/stall-guard.md): on by default, ``WK_STALL_GUARD=0`` turns it off; the stages are
    passed on only when configured (the runner has its own defaults)."""
    environ = os.environ if environ is None else environ
    out = {"WK_STALL_GUARD": "0" if str(environ.get("WK_STALL_GUARD", "1")).strip().lower() in ("0", "off", "false", "no")
           else "1"}
    if environ.get("WK_STALL_GUARD_STAGES"):
        out["WK_STALL_GUARD_STAGES"] = environ["WK_STALL_GUARD_STAGES"]
    return out


class Orchestrator:
    def __init__(self, provider_creds_fn):
        """provider_creds_fn(provider) -> dict of env vars (the API key / token),
        looked up from the private secret store at launch time (never persisted here)."""
        self._creds_fn = provider_creds_fn
        # Optional (company core, docs/provider-accounts.md): account_fn(slug, provider) -> None or
        # {"id": account id, "env": full credential env of that account, or None = keep the provider-wide one}.
        self.account_fn = None
        # Optional (company core, docs/quota-accounts.md): account_gate(slug, provider) -> None or (account id, limit or
        # None). A build order whose account already runs ``limit`` build runs waits; orders of other accounts go on.
        self.account_gate = None
        # Optional: provider_env_fn(provider, account or None) -> extra non-secret environment for a run (GitHub Copilot:
        # company host, AI credit cap per run; docs/providers-copilot.md).
        self.provider_env_fn = None
        # Lazy: the Docker socket is only touched on first use. Without it the app still starts and the Docker
        # features stay off (see docker_status); a later retry picks the socket up once it appears.
        self._docker_client = None
        self._docker_error = None
        self._docker_tried = 0.0
        self._running: dict[str, dict] = {}   # slug -> {container, thread_id}
        self._lock = threading.Lock()
        os.makedirs(TASK_QUEUE, exist_ok=True)

    DOCKER_RETRY_SECONDS = 30
    # class defaults: subclasses that skip __init__ (tests, fakes) still have a working ``_client`` property
    _docker_client = None
    _docker_error = None
    _docker_tried = 0.0

    @property
    def _client(self):
        """The docker client, created on first use; None while Docker is unavailable (retried every 30 s)."""
        if self._docker_client is not None:
            return self._docker_client
        if time.time() - self._docker_tried < self.DOCKER_RETRY_SECONDS and self._docker_tried:
            return None
        self._docker_tried = time.time()
        if docker is None:
            self._docker_error = "Docker SDK not installed"
            return None
        try:
            self._docker_client = docker.from_env()
            self._docker_error = None
        except Exception as e:  # noqa: BLE001 - no socket / bad DOCKER_HOST: run without Docker
            self._docker_error = "Docker not available (%s)" % type(e).__name__
        return self._docker_client

    @_client.setter
    def _client(self, value):
        self._docker_client = value
        self._docker_error = None if value is not None else self._docker_error

    @_client.deleter
    def _client(self):
        """Back to the lazy state (what ``mock.patch.object`` does when it ends); the next use connects again."""
        self._docker_client = None
        self._docker_error = None
        self._docker_tried = 0.0

    def docker_status(self) -> dict:
        """{"available": bool, "reason": str|None} for the UI / health; never raises."""
        ok = self._client is not None
        return {"available": ok, "reason": None if ok else (self._docker_error or "Docker not available")}

    def running_slugs(self) -> list:
        """Slugs of the projects that have a run right now."""
        with self._lock:
            return list(self._running)

    # ---- helpers ----------------------------------------------------------
    def _thread_inbox(self, thread_id) -> str:
        p = os.path.join(INBOX_BIND, str(thread_id))
        os.makedirs(p, exist_ok=True)
        return p

    def _write_first(self, thread_id, text) -> str:
        p = os.path.join(self._thread_inbox(thread_id), "first.txt")
        with open(p, "w", encoding="utf-8") as f:
            f.write(text or "")
        return p

    def _ensure_vault(self, slug) -> str:
        """Create the project's vault dir on the shared volume and seed a knowledge file.
        Returns the container-side path (or '' if the vault volume isn't available)."""
        try:
            d = os.path.join(VAULT_BIND, slug)
            os.makedirs(d, exist_ok=True)
            kf = os.path.join(d, "knowledge.md")
            if not os.path.exists(kf):
                with open(kf, "w", encoding="utf-8") as f:
                    f.write("# Project knowledge — %s\n\n"
                            "> Shared, persistent notes for this project. The AI reads this at the\n"
                            "> start of every run and appends what it learns, so knowledge survives\n"
                            "> across runs. Keep it concise: architecture, decisions, gotchas.\n" % slug)
            return "%s/%s" % (VAULT_BIND, slug)
        except OSError:
            return ""

    @staticmethod
    def _vault_preamble(vault_path) -> str:
        return ("📚 This project has a PERSISTENT knowledge base at %s/knowledge.md that "
                "survives across runs.\n"
                "- FIRST, read %s/knowledge.md for context from earlier runs (architecture, "
                "decisions, gotchas).\n"
                "- WHEN DONE, append any important new facts, decisions or gotchas to it so future "
                "runs remember them. Keep it concise. You may add other .md files under %s/ too.\n\n"
                % (vault_path, vault_path, vault_path))

    def _context_pack(self, slug, title, vault_path, thread_id) -> str:
        """Build the context pack for a NEW run; log + store its metadata. Never raises."""
        try:
            text, meta = context_pack.build(slug, title, vault_dir=vault_path, knowledge_dir=KNOWLEDGE_DIR,
                                            memory_dir=MEMORY_DIR, store_dir=store_dir())
        except Exception as e:   # a broken knowledge folder must never block a run
            _log("context pack failed for %s/%s: %r" % (slug, thread_id, e))
            return ""
        _log("context pack %s/%s: docs=%d index=%s bytes=%d no_match=%s omitted=%d"
             % (slug, thread_id, len(meta["docs"]), meta["index"] or "-", meta["bytes"],
                meta["no_match"], meta["omitted"]))
        try:
            p = os.path.join(EVENTS_BIND, "context-pack-%s.json" % thread_id)
            with open(p + ".tmp", "w", encoding="utf-8") as f:
                json.dump(meta, f, ensure_ascii=False)
            os.replace(p + ".tmp", p)
        except OSError:
            pass
        return text + "\n\n" if text else ""

    @staticmethod
    def _reading_proof(slug, title, thread_id) -> tuple[str, dict]:
        """Opt-in reading proof for a NEW run (``AIW_READING_PROOF=1``, default off) -> (text for the first message,
        runner environment). Off or on any error: ("", {}) - nothing changes for existing installations."""
        setting = reading_setting(slug)       # project setting wins over the environment (company mode)
        if setting == "off" or (setting != "on" and os.environ.get("AIW_READING_PROOF") != "1"):
            return "", {}
        try:
            text, meta = context_pack.reading_list(slug, title, knowledge_dir=KNOWLEDGE_DIR, memory_dir=MEMORY_DIR,
                                                   store_dir=store_dir())
        except Exception as e:   # a broken knowledge folder must never block a run
            _log("reading list failed for %s/%s: %r" % (slug, thread_id, e))
            return "", {}
        _log("reading list %s/%s: places=%d light=%s" % (slug, thread_id, len(meta["paths"]), meta["light"]))
        try:
            p = os.path.join(EVENTS_BIND, "reading-list-%s.json" % thread_id)
            with open(p + ".tmp", "w", encoding="utf-8") as f:
                json.dump(meta, f, ensure_ascii=False)
            os.replace(p + ".tmp", p)
        except OSError:
            pass
        env = {"AIW_READING_PROOF": "1",
               "AIW_READING_STEMS": json.dumps(meta["stems"]),
               "AIW_READING_PATHS": json.dumps(meta["paths"]),
               "AIW_READING_MAX_NUDGES": os.environ.get("AIW_READING_MAX_NUDGES", "1") or "1"}
        return text + "\n\n", env

    def _drop_inbox(self, thread_id, payload):
        d = self._thread_inbox(thread_id)
        name = "%d.json" % time.time_ns()
        tmp = os.path.join(d, "." + name)
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False)
        os.replace(tmp, os.path.join(d, name))

    def _note_live(self, thread_id, text, act="say"):
        """Append one line to the thread's live-activity feed the web UI tails, so a
        deploy decision (e.g. a blocked secret) shows up where the user is already
        watching the agent work. Best-effort; never raises into the caller."""
        if not thread_id:
            return
        try:
            path = os.path.join(EVENTS_BIND, "live-%d.jsonl" % int(thread_id))
            with open(path, "a", encoding="utf-8") as f:
                f.write(json.dumps({"kind": "activity", "act": act, "text": text},
                                   ensure_ascii=False) + "\n")
        except Exception:
            pass

    def _alive(self, slug) -> dict | None:
        info = self._running.get(slug)
        if not info:
            return None
        try:
            info["container"].reload()
            if info["container"].status in ("created", "running"):
                return info
        except Exception:
            pass
        self._running.pop(slug, None)
        return None

    def _resume_ok(self, cfg_dir, sid) -> bool:
        """True only if Claude's stored transcript for this session id is actually on the
        persistent store. Otherwise `--resume` would fail in the fresh runner and the
        follow-up would dead-end, so the caller launches a fresh session instead (the
        workspace files carry the state). Covers threads created before this persistence
        existed and any lost/rotated store."""
        try:
            for _root, dirs, files in os.walk(cfg_dir):
                # Claude keeps <sid>.jsonl files; the Copilot CLI keeps a folder per session under COPILOT_HOME
                if any(sid in f for f in files) or any(sid in d for d in dirs):
                    return True
        except OSError:
            pass
        return False

    # ---- launch -----------------------------------------------------------
    def _start_model(self, d, resume):
        """Fixes the model of a run and stores it at the task (tasks.run_model). Every start passes through here: new and
        resumed sessions, re-queues after a hung run, retries, follow-ups (rule: providers.start_model)."""
        old = d.get("model", "")
        ran = {r["run_model"] for r in db.query_all("SELECT DISTINCT run_model FROM tasks WHERE thread_id=?",
                                                    (int(d.get("thread_id") or 0),))}
        new = providers.start_model(providers.get_spec(d.get("provider") or "claude"), old, d.get("catalog", ""), resume,
                                    ran=ran, asked=bool(d.get("asked")))
        if new != old:
            _log("queued %s/%s: model %s replaced by %s" % (d.get("slug"), d.get("thread_id"), old, new))
            d["model"] = new
        db.execute("UPDATE tasks SET run_model=? WHERE id=?", (new, int(d.get("id") or 0)))

    def _launch(self, d):
        slug = d["slug"]
        if slug == issue_flow.PROJECT:
            return self._launch_analysis(d)    # its own sandbox: none of the shared folders below
        thread_id = int(d["thread_id"])
        provider = d.get("provider") or "claude"
        # Ensure the project's workspace dir exists (shared volume, uid 10001) — the
        # runner uses it as cwd, which would fail if it were missing.
        os.makedirs("%s/%s" % (WORKSPACES_BIND, slug), exist_ok=True)
        # Persistent Claude config/session dir for THIS thread (survives the ephemeral runner)
        # so a follow-up can `--resume` with full context. If the stored transcript for the
        # requested session id isn't actually here — a thread created before this persistence
        # existed, or a lost store — don't resume into a fresh container (that dead-ends);
        # start a fresh session on the existing workspace instead.
        cfg_dir = "%s/%s/%d" % (AGENTHOME_BIND, slug, thread_id)
        os.makedirs(cfg_dir, exist_ok=True)
        resume_sid = d.get("session_id", "") or ""
        if resume_sid and not self._resume_ok(cfg_dir, resume_sid):
            _log("resume store missing for %s/%s (sid=%s) — starting a fresh session on the "
                 "existing workspace" % (slug, thread_id, resume_sid))
            resume_sid = ""
        self._start_model(d, bool(resume_sid))
        # 📚 Prepare the shared project vault and tell the agent about it. Only prepend the
        # instruction on a NEW thread (a follow-up runs in the same live session that already
        # heard it); the vault path is still exported for every run.
        vault_path = self._ensure_vault(slug)
        first_text = d.get("text", "")
        role = CHIEF_ROLE if slug == chief_runtime.PROJECT else (d.get("role") or "build")
        # system projects (the Chief, the issue analysis) bring a complete first message: no build block, vault or pack
        system = slug.startswith("_")
        if d.get("kind") == "new" and role == "build" and not system:
            # build/review split on (probe or on): a new builder task learns how to hand over (docs/review-runner.md)
            try:
                first_text = review_flow.build_block(review_jobs.load_mode()) + first_text
            except Exception as e:   # a broken settings file must never block a run
                _log("build block skipped for %s/%s: %r" % (slug, thread_id, e))
        reading_env: dict = {}
        if vault_path and d.get("kind") == "new" and not system:
            title = d.get("title") or ""
            if not title:
                try:
                    row = db.query_one("SELECT title FROM threads WHERE id = ?", (thread_id,))
                    title = (row["title"] if row else "") or ""
                except Exception:
                    title = ""
            title = title or (first_text.strip().split("\n")[0] if first_text.strip() else "")
            reading_text, reading_env = self._reading_proof(slug, title, thread_id)
            first_text = (self._vault_preamble(vault_path) + reading_text
                          + self._context_pack(slug, title, vault_path, thread_id) + first_text)
        machine = self._machine_of(slug, thread_id) if not system else None
        if machine and d.get("kind") == "new":
            first_text = machine["text"] + first_text
        first = self._write_first(thread_id, first_text)
        env = {
            "WK_SLUG": slug,
            "WK_VAULT": vault_path,
            # Read by the subagent rules block and the per-run evidence line (agent-runner).
            "AIW_KNOWLEDGE_DIR": vault_path,
            # AIWERKSTATT_MEMORY_DIR is mounted into the web container only; the runner gets its excerpt through
            # the context pack. Passing that path on would point subagents at a folder they cannot see.
            # Pauses before each retry after an API error (runner default 120,300,900; empty = off).
            "AIW_API_RETRY_DELAYS": os.environ.get("AIW_API_RETRY_DELAYS", "120,300,900"),
            "WK_THREAD_ID": str(thread_id),
            # Stall guard (docs/stall-guard.md): on by default, WK_STALL_GUARD=0 turns it off; stages only when configured.
            **stall_guard_env(),
            "WK_REPO": d.get("repo", ""),
            "WK_PROVIDER": provider,
            "WK_MODEL": d.get("model", ""),
            "WK_EFFORT": d.get("effort", ""),
            "WK_ALLOWED": d.get("allowed_tools", ""),
            # How long the parent run waits for parallel subagents before finishing (Claude Code
            # default 10 min). Raised to 30 min for larger fan-outs; genuine hangs are caught by the
            # stall watchdog. Harmless for non-Claude providers.
            "CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS": os.environ.get("WK_BG_WAIT_CEILING_MS", "1800000"),
            # Subagents without an explicit model run on the cheapest one; the todo tools
            # (TaskCreate/TaskUpdate) are off in headless runs unless enabled → no visible progress.
            "CLAUDE_CODE_SUBAGENT_MODEL": os.environ.get("AIWERKSTATT_SUBAGENT_MODEL", "haiku"),
            "CLAUDE_CODE_ENABLE_TODO_TOOLS": "1",
            "WK_WT": "%s/%s" % (WORKSPACES_BIND, slug),
            "WK_FIRST_MSG_FILE": first,
            "WK_FIRST_TASK": str(int(d["id"])),
            "WK_EVENTS": EVENTS_BIND,
            "WK_INBOX": "%s/%s" % (INBOX_BIND, thread_id),
            "WK_USAGE_DIR": "%s/usage" % EVENTS_BIND,
            # Relocate Claude's ~/.claude onto the persistent per-thread dir above so the
            # session transcript survives this container and `--resume` works next time.
            "CLAUDE_CONFIG_DIR": cfg_dir,
            "WK_RESUME_SID": resume_sid,
        }
        env.update(reading_env)                      # opt-in reading proof (new runs only)
        if slug == chief_runtime.PROJECT:
            env.update(chief_env())                  # API address, token file path, the narrow tool list
        creds = self._creds_fn(provider) or {}       # e.g. {"ANTHROPIC_API_KEY": "..."}
        acct = None
        if self.account_fn:
            try:
                acct = self.account_fn(slug, provider)
            except Exception as e:                   # an account lookup must never stop a run
                _log("account lookup skipped for %s/%s: %r" % (slug, thread_id, e))
        if acct:
            env["WK_ACCOUNT"] = str(acct["id"])      # the runner writes it into its usage file
            if acct.get("env") is not None:
                creds = acct["env"]
        env.update(creds)
        # company proxy + root certificate for the provider CLI (docs/providers-copilot.md, "Behind a company proxy")
        env.update(runner_network.env())
        if provider == "copilot":
            # The Copilot CLI keeps its sessions in COPILOT_HOME: the thread's persistent agent home, like Claude's store.
            env["COPILOT_HOME"] = cfg_dir
        penv = getattr(self, "provider_env_fn", None)   # test subclasses skip __init__
        if penv:
            try:
                env.update(penv(provider, acct) or {})   # e.g. company host, AI credit cap per run
            except Exception as e:                   # never stops a run
                _log("provider env skipped for %s/%s: %r" % (slug, thread_id, e))
        api_loop = slug == chief_runtime.PROJECT and bool(acct) and isinstance(acct.get("runtime"), dict)
        if api_loop:
            env.update(api_runtime_env(acct["runtime"]))   # Chief without an agent CLI: the native tool loop
        volumes = {
            VOL_WORKSPACES: {"bind": WORKSPACES_BIND, "mode": "rw"},
            VOL_EVENTS: {"bind": EVENTS_BIND, "mode": "rw"},
            VOL_INBOX: {"bind": INBOX_BIND, "mode": "rw"},
            VOL_VAULT: {"bind": VAULT_BIND, "mode": "rw"},   # 📚 persistent project knowledge
        }
        name = "aiwerkstatt-run-%s-%d-%d" % (slug, thread_id, int(time.time()))
        _log("launch %s (provider=%s model=%s)" % (name, provider, d.get("model")))
        extra = {}
        if run_nano_cpus():
            extra["nano_cpus"] = run_nano_cpus()
        if api_loop:
            # a model server on the operator's own machine is reachable as host.docker.internal (also on Linux)
            extra["extra_hosts"] = {"host.docker.internal": "host-gateway"}
        common = dict(environment=env, volumes=volumes, **extra,
                      user="%s:%s" % (APP_UID, APP_UID),
                      cap_drop=["ALL"], security_opt=["no-new-privileges"],
                      pids_limit=PIDS_LIMIT, mem_limit=MEM_LIMIT)
        if slug == chief_runtime.PROJECT:
            container = self._launch_chief(name, env, common)
        elif machine and machine.get("grant"):
            container = self._launch_with_machine(name, env, common, slug, thread_id, machine)
        else:
            container = self._client.containers.run(
                config.AGENT_RUNNER_IMAGE, detach=True, name=name,
                network_mode="bridge",   # needs internet for the provider API + git/npm
                **common)
        with self._lock:
            self._running[slug] = {"container": container, "thread_id": thread_id,
                                   "task_id": d.get("id"), "model": d.get("model") or "", "role": role,
                                   "account": str(acct["id"]) if acct else None}
        threading.Thread(target=self._monitor, args=(slug, container, thread_id),
                         daemon=True, name="run-%s" % slug).start()

    def _launch_chief(self, name, env, common):
        """A Chief wake (docs/chief-runtime.md): a fresh ``chief`` token on every run, written as a 0600 file into the
        container before it starts (Docker archive upload: never in argv, never in the environment, never on a shared
        volume); the run joins the Chief network, which reaches the web app but not the Docker proxy."""
        token = store.api_token_create(chief_runtime.TOKEN_NAME, "chief")
        net = chief_network()
        try:
            self._client.networks.get(net)
        except Exception:   # noqa: BLE001 - no Chief network (source checkout): the run cannot reach the API
            _log("chief network %s not found - the Chief run uses the default bridge and cannot call the API" % net)
            net = "bridge"
        container = self._client.containers.create(config.AGENT_RUNNER_IMAGE, detach=True, name=name,
                                                   network=net, **common)
        try:
            container.put_archive(CHIEF_HOME, chief_token_archive(token))
            container.start()
        except Exception:
            try:
                container.remove(force=True)
            except Exception:   # noqa: BLE001
                pass
            raise
        return container

    @staticmethod
    def _machine_of(slug, thread_id):
        """The target machine of a task (docs/remote-machines.md): {"grant", "text"} or None. A machine whose grant is gone
        (access removed or changed) is named in the text so the agent says so instead of searching for it."""
        try:
            tm = machines.thread_machine(thread_id)
        except Exception as e:   # noqa: BLE001 - never stops a run
            _log("machine lookup skipped for %s/%s: %r" % (slug, thread_id, e))
            return None
        if not tm:
            return None
        grant = machines.grant_for(tm["machine_id"], slug)
        if not grant:
            return {"grant": None, "text": "## Target machine\n\nThis task named a machine that this project may no longer "
                                           "use (access was removed or changed). Do not look for another way to reach "
                                           "it; say so in your answer.\n\n"}
        from machines import gateway
        return {"grant": grant, "folder": tm.get("folder") or "",
                "text": gateway.describe(grant, tm.get("folder") or "")}

    def _launch_with_machine(self, name, env, common, slug, thread_id, machine):
        """A task with a target machine: a fresh run token (0600 file put into the container before it starts, never in
        argv, the environment or a shared volume) and the network that reaches the web app (never the Docker proxy)."""
        token = machines.run_token_create(thread_id, machine["grant"]["machine"]["id"], slug)
        env.update({"AIW_MACHINE_API": os.environ.get("AIWERKSTATT_CHIEF_API", "http://web:8095").strip(),
                    "AIW_MACHINE_TOKEN_FILE": MACHINE_TOKEN_FILE,
                    "AIW_MACHINE_NAME": machine["grant"]["machine"]["name"]})
        net = chief_network()
        try:
            self._client.networks.get(net)
        except Exception:   # noqa: BLE001 - source checkout without the network: aiw-machine reports it cannot connect
            _log("network %s not found - the run cannot reach the machine gateway" % net)
            net = "bridge"
        container = self._client.containers.create(config.AGENT_RUNNER_IMAGE, detach=True, name=name,
                                                   network=net, **common)
        try:
            container.put_archive(CHIEF_HOME, chief_token_archive(token, "machine-token"))
            container.start()
        except Exception:
            machines.run_tokens_drop(thread_id)
            try:
                container.remove(force=True)
            except Exception:   # noqa: BLE001
                pass
            raise
        return container

    def _launch_analysis(self, d):
        """An issue analysis (docs/issue-watch.md, entry I2) in its own sandbox: NO shared volume, the repo snapshot
        unpacked root-owned and read-only under /analysis/repo, the first message as a read-only file, the runner's
        own folders container-local, only Read/Grep/Glob as tools, no forge token and none of the app's other settings
        in the environment (only the provider credentials). The run's output is copied out when it ended
        (``_import_analysis``)."""
        slug, thread_id = d["slug"], int(d["thread_id"])
        provider = d.get("provider") or "claude"
        self._start_model(d, bool(d.get("session_id")))
        creds = self._creds_fn(provider) or {}
        acct = None
        if self.account_fn:
            try:
                acct = self.account_fn(slug, provider)
            except Exception as e:                   # an account lookup must never stop a run
                _log("account lookup skipped for %s/%s: %r" % (slug, thread_id, e))
        if acct and acct.get("env") is not None:
            creds = acct["env"]
        env = {"WK_SLUG": slug, "WK_THREAD_ID": str(thread_id), "WK_PROVIDER": provider,
               "WK_MODEL": d.get("model", ""), "WK_EFFORT": d.get("effort", ""), "WK_FIRST_TASK": str(int(d["id"])),
               "AIW_API_RETRY_DELAYS": os.environ.get("AIW_API_RETRY_DELAYS", "120,300,900"),
               "CLAUDE_CODE_SUBAGENT_MODEL": os.environ.get("AIWERKSTATT_SUBAGENT_MODEL", "haiku"),
               **stall_guard_env()}
        if acct:
            env["WK_ACCOUNT"] = str(acct["id"])
        extra = {}
        if run_nano_cpus():
            extra["nano_cpus"] = run_nano_cpus()
        name = "aiwerkstatt-run-%s-%d-%d" % (slug.strip("_"), thread_id, int(time.time()))
        _log("launch %s (issue analysis, provider=%s model=%s)" % (name, provider, d.get("model")))
        path = issue_flow.snapshot_path(thread_id)
        run_env = issue_flow.sandbox_env(env, creds)
        container = self._client.containers.create(
            config.AGENT_RUNNER_IMAGE, detach=True, name=name, environment=run_env, network=issue_flow.network(),
            user="%s:%s" % (APP_UID, APP_UID), cap_drop=["ALL"], security_opt=["no-new-privileges"],
            pids_limit=PIDS_LIMIT, mem_limit=MEM_LIMIT, labels={"aiwerkstatt.role": "issue-analysis"}, **extra)
        try:
            with open(path, "rb") as f:
                container.put_archive("/", f)
            container.put_archive("/", issue_flow.launch_archive(d.get("text", ""), APP_UID))
            container.start()
        except Exception:
            try:
                container.remove(force=True)
            except Exception:   # noqa: BLE001
                pass
            raise
        with self._lock:
            self._running[slug] = {"container": container, "thread_id": thread_id, "task_id": d.get("id"),
                                   "model": d.get("model") or "", "role": d.get("role") or "build",
                                   "account": str(acct["id"]) if acct else None}
        threading.Thread(target=self._monitor, args=(slug, container), daemon=True, name="run-%s" % slug).start()
        return container

    def _import_analysis(self, container, thread_id):
        """Copy the finished analysis run's output into the shared events folder (only what belongs to its thread)."""
        try:
            stream, _stat = container.get_archive(issue_flow.OUT_DIR)
            raw = b""
            for chunk in stream:
                raw += chunk
                if len(raw) > issue_flow.OUTPUT_MAX + (1 << 20):
                    raise ValueError("output larger than allowed")
            res = issue_flow.import_output(raw, thread_id, EVENTS_BIND)
            _log("analysis %s: %d events, %d files taken, %d dropped" % (thread_id, res["events"], res["files"],
                                                                         res["dropped"]))
        except Exception as e:   # noqa: BLE001 - the flow marks the analysis failed when no result arrives
            _log("analysis output of %s not taken: %r" % (thread_id, e))
            try:
                issue_flow.sandbox_failed(thread_id, "the output of the run could not be taken: %s" % e)
            except Exception:   # noqa: BLE001
                pass

    def _drop_run_tokens(self, slug, thread_id, started_by=None):
        """Make the tokens of a finished run invalid on the server: the machine run token of its task, and the token a
        Chief run was given (a copy taken during the run answers 401 afterwards)."""
        if thread_id is not None:
            try:
                machines.run_tokens_drop(thread_id, started_by)
            except Exception:   # noqa: BLE001
                pass
        if slug == chief_runtime.PROJECT:
            try:
                store.api_token_delete(chief_runtime.TOKEN_NAME)
            except Exception:   # noqa: BLE001
                pass

    def _monitor(self, slug, container, thread_id=None):
        """Wait for the run to finish, then clean up. The engine ingests the
        agent's events from the shared volume (retry/limit handled there)."""
        started = time.time()   # the run's own tokens were made before this: a newer run's token is never ours
        try:
            container.wait()
        except Exception as e:
            _log("wait(%s) error: %s" % (slug, e))
        if slug == issue_flow.PROJECT:
            with self._lock:
                info = self._running.get(slug)
            if info and info["container"].id == container.id:
                self._import_analysis(container, info["thread_id"])
        try:
            container.remove(force=True)
        except Exception:
            pass
        with self._lock:
            info = self._running.get(slug)
            mine = bool(info and info["container"].id == container.id)
            if mine:
                self._running.pop(slug, None)
            # another run took the slug over while this one closed: its tokens are not ours to drop
            newer = bool(info) and not mine
        # A run token never outlives its run (docs/remote-machines.md): also when `_alive` already forgot the run
        # (the container had exited before the monitor woke up), so the thread id comes from the launch.
        tid = thread_id if thread_id is not None else (info["thread_id"] if info else None)
        if not newer:
            self._drop_run_tokens(slug, tid, started)
        if mine and info:
            self._requeue_unread_followups(info["thread_id"])
        _log("run for %s finished" % slug)

    def _requeue_unread_followups(self, thread_id):
        """A follow-up that reached the inbox of a run which was already closing is never read. When the run is gone,
        put every such follow-up back into the task queue (it starts a resumed run) instead of leaving it unread."""
        try:
            d = self._thread_inbox(thread_id)
            names = sorted((n for n in os.listdir(d) if n.endswith(".json") and not n.startswith(".")),
                           key=lambda n: (len(n), n))
        except OSError:
            return
        for n in names:
            p = os.path.join(d, n)
            try:
                with open(p, "r", encoding="utf-8") as f:
                    payload = json.load(f)
                os.remove(p)
            except (OSError, ValueError):
                continue
            order = payload.get("order") if isinstance(payload, dict) else None
            if isinstance(order, dict) and payload.get("kind") == "followup" and order.get("id") is not None:
                _log("follow-up %s reached a closing run of thread %s — queued again" % (order.get("id"), thread_id))
                self._requeue(order)

    # ---- queue poll -------------------------------------------------------
    @staticmethod
    def _review_settings():
        try:
            return review_jobs.load_mode()
        except Exception:   # never a reason for a stuck pool
            return {"mode": "off"}

    def review_slots(self, settings=None) -> int:
        """Slots reserved for reviewers right now (0 = shared pool, see review_flow.review_slot_count)."""
        return review_flow.review_slot_count(settings or self._review_settings(), pool_slots.limit(MAX_PARALLEL_RUNS))

    def _live_by_role(self):
        build = review = 0
        for slug in list(self._running):
            info = self._alive(slug)
            if info:
                if info.get("role") == CHIEF_ROLE:
                    continue          # the Chief's seat is outside the pool (docs/chief-runtime.md "Own seat")
                if info.get("role") == "review":
                    review += 1
                else:
                    build += 1
        return build, review

    def _pool_full(self, role="build", settings=None) -> bool:
        cap = pool_slots.limit(MAX_PARALLEL_RUNS)   # None = unlimited, else the active slots (0 = nothing starts)
        if cap is None:
            return False
        build, review = self._live_by_role()
        return review_flow.pool_full(role, build, review, cap, self.review_slots(settings))

    def _live_build_by_account(self) -> dict:
        """Live build runs per account id (runs without an account are not counted)."""
        out: dict = {}
        for slug in list(self._running):
            info = self._alive(slug)
            if info and info.get("role") not in ("review", CHIEF_ROLE) and info.get("account"):
                out[info["account"]] = out.get(info["account"], 0) + 1
        return out

    def _account_full(self, d) -> bool:
        """True when ``d`` is a build order whose account is at its limit (quota controller per account or a local
        account's max_concurrent). Reviewer orders never wait on an account. Never raises: a failing lookup lets the
        order through, exactly as without the company core."""
        gate = getattr(self, "account_gate", None)      # subclasses in tests may skip __init__
        if (d.get("role") or "build") != "build" or not gate:
            return False
        try:
            g = gate(d["slug"], d.get("provider") or "claude")
        except Exception as e:
            _log("account gate skipped for %s: %r" % (d.get("slug"), e))
            return False
        if not g or g[1] is None:
            return False
        return self._live_build_by_account().get(g[0], 0) >= int(g[1])

    def _queued_build_orders(self, live_threads):
        """(descriptor, age in s) of every waiting build order (new or follow-up) in the task queue; follow-ups that a live
        run picks up straight away and reviewer orders are left out."""
        index = review_flow.reviewer_index()
        now = time.time()
        try:
            names = os.listdir(TASK_QUEUE)
        except OSError:
            names = []
        for n in names:
            if not n.endswith(".json"):
                continue
            path = os.path.join(TASK_QUEUE, n)
            try:
                with open(path, "r", encoding="utf-8") as f:
                    d = json.load(f)
                age = now - os.path.getmtime(path)
            except (OSError, ValueError):
                continue
            if not isinstance(d, dict) or d.get("kind", "new") not in ("new", "followup"):
                continue
            if d.get("kind") == "followup" and live_threads.get(d.get("slug")) == int(d.get("thread_id") or 0):
                continue
            if review_flow.role_of(d.get("thread_id"), index) == "review" or d.get("slug") == chief_runtime.PROJECT:
                continue
            yield d, age

    def _live_threads(self) -> dict:
        out = {}
        for slug in list(self._running):
            info = self._alive(slug)
            if info:
                out[slug] = int(info["thread_id"])
        return out

    def account_plant(self, account_of, urgent_wait_s=90.0) -> dict:
        """Per account for the quota controllers (docs/quota-accounts.md): ``busy`` live build runs, ``waiting`` build orders
        in the queue and ``urgent_waiting`` = reserve work (urgent orders and issue work) that waited at least
        ``urgent_wait_s`` seconds. ``account_of(slug, provider)`` -> account id or None."""
        out: dict = {}
        for aid, n in self._live_build_by_account().items():
            out.setdefault(aid, {"busy": 0, "waiting": 0, "urgent_waiting": 0})["busy"] = n
        prio = queue_priority.load(PRIORITY_FILE)
        for d, age in self._queued_build_orders(self._live_threads()):
            try:
                aid = account_of(d.get("slug"), d.get("provider") or "claude")
            except Exception:
                aid = None
            if not aid:
                continue
            row = out.setdefault(aid, {"busy": 0, "waiting": 0, "urgent_waiting": 0})
            row["waiting"] += 1
            if (queue_priority.is_urgent(d, prio) or d.get("issue")) and age >= urgent_wait_s:
                row["urgent_waiting"] += 1
        return out

    @staticmethod
    def _with_role(d, index):
        """Reviewer tasks run in the reviewer slot class; the role comes from the reviewer index, so a retried or
        re-queued reviewer order keeps it."""
        d = dict(d)
        d["role"] = CHIEF_ROLE if d.get("slug") == chief_runtime.PROJECT else review_flow.role_of(d.get("thread_id"), index)
        return d

    def quota_plant(self, urgent_wait_s=90.0) -> dict:
        """What the quota controller needs to know about the pool, in one cheap call: ``max`` slots, ``review`` slots reserved at
        full size, ``active_total`` (None = unlimited), ``busy_build`` live build runs and ``urgent_waiting`` = urgent build orders
        that have waited at least ``urgent_wait_s`` seconds in the queue."""
        cap = pool_slots.limit(MAX_PARALLEL_RUNS)
        review = review_flow.review_slot_count(self._review_settings(), MAX_PARALLEL_RUNS if MAX_PARALLEL_RUNS > 0 else None)
        busy_build = self._live_by_role()[0]
        prio = queue_priority.load(PRIORITY_FILE)
        urgent = sum(1 for d, age in self._queued_build_orders(self._live_threads())
                     if queue_priority.is_urgent(d, prio) and age >= urgent_wait_s)
        return {"max": max(MAX_PARALLEL_RUNS, 0), "review": review, "active_total": cap, "busy_build": busy_build,
                "urgent_waiting": urgent}

    def pool_snapshot(self) -> dict:
        """Live view of the worker pool for the admin overview. Counts exactly like the pool
        itself: a run is busy while its container is alive; an order is waiting while its
        descriptor sits in the task queue (follow-ups for a live run are fed straight into it
        and never wait). ``max`` 0 = unlimited."""
        runs = []
        live_threads = {}
        chief_seat = {"busy": False, "thread_id": None}
        for slug in list(self._running):
            info = self._alive(slug)
            if not info:
                continue
            tid = int(info["thread_id"])
            live_threads[slug] = tid
            if info.get("role") == CHIEF_ROLE:
                chief_seat = {"busy": True, "thread_id": tid}
                continue                      # the Chief's own seat is not a slot of the pool
            row = None
            try:
                if info.get("task_id"):
                    row = db.query_one("SELECT started_at, first_started_at FROM tasks WHERE id = ?",
                                       (info["task_id"],))
                if row is None:
                    row = db.query_one("SELECT started_at, first_started_at FROM tasks WHERE thread_id = ? "
                                       "ORDER BY id DESC LIMIT 1", (tid,))
                th = db.query_one("SELECT title FROM threads WHERE id = ?", (tid,))
            except Exception:   # a DB hiccup must not hide the pool
                row, th = None, None
            title = ((th["title"] if th else "") or "").strip()
            if len(title) > 80:
                title = title[:79].rstrip() + "…"
            # "started_at" = when the TASK began (first attempt; a retry does not move it)
            started = ((row["first_started_at"] or row["started_at"]) if row else None) or None
            run = {"project": slug, "title": title, "started_at": started, "model": info.get("model") or "",
                   "role": info.get("role") or "build", "thread_id": tid}
            ae = engine.api_error_state(engine._status_file(tid))
            if ae:
                run["api_error"] = ae
            bw = engine.background_wait_state(engine._status_file(tid))
            if bw:
                run["background_wait"] = bw
            sgv = engine.stall_guard_state(engine._status_file(tid))
            if sgv:
                run["stall_guard"] = sgv
            runs.append(run)
        runs.sort(key=lambda r: (r["started_at"] or "", r["project"]))
        waiting = 0
        waiting_orders = []
        try:
            names = os.listdir(TASK_QUEUE)
        except OSError:
            names = []
        for n in names:
            if not n.endswith(".json"):
                continue
            try:
                with open(os.path.join(TASK_QUEUE, n), "r", encoding="utf-8") as f:
                    d = json.load(f)
            except (OSError, ValueError):
                continue
            kind = d.get("kind", "new")
            if kind not in ("new", "followup"):
                continue   # compact / stop are control messages, not work
            if kind == "followup" and live_threads.get(d.get("slug")) == int(d.get("thread_id") or 0):
                continue
            if d.get("slug") == chief_runtime.PROJECT:
                continue                      # a Chief wake starts on its own seat, it never waits for a slot
            waiting += 1
            waiting_orders.append(d)
        prio = queue_priority.load(PRIORITY_FILE)
        waiting_orders = queue_priority.order(waiting_orders, prio)    # start order (priority, else FIFO)
        snap = {"max": max(MAX_PARALLEL_RUNS, 0), "busy": len(runs), "waiting": waiting, "runs": runs,
                "chief": chief_seat}
        snap.update(pool_slots.view(MAX_PARALLEL_RUNS))
        # build/review split, part 2 (additive): reviewer slot class
        snap["review_slots"] = self.review_slots()
        snap["busy_review"] = sum(1 for r in runs if r.get("role") == "review")
        snap["waiting_reason"] = pool_slots.waiting_reason(MAX_PARALLEL_RUNS, waiting)
        snap["queue"] = self._queue_view(waiting_orders, prio)
        index = review_flow.reviewer_index()
        for r in snap["queue"]:
            r["role"] = review_flow.role_of(r.get("thread_id"), index)
        try:
            self._add_eta(snap, live_threads, waiting_orders)
        except Exception:   # the remaining-time display is an extra, never a reason for a broken overview
            pass
        return snap

    @staticmethod
    def _queue_view(waiting_orders, prio):
        """One row per waiting ORDER in start order (additive ``queue`` field): what the overview needs to draw the
        priority controls. Title from the thread, never raw text of the order."""
        rows = queue_priority.orders_view(waiting_orders, prio)
        for r in rows:
            try:
                th = db.query_one("SELECT title FROM threads WHERE id = ?", (int(r["thread_id"]),))
            except Exception:
                th = None
            title = ((th["title"] if th else "") or "").strip()
            r["title"] = title[:79].rstrip() + "…" if len(title) > 80 else title
        return rows

    def _add_eta(self, snap, live_threads, waiting_orders):
        """Additive remaining-time fields (0.25.0): per busy slot ``eta_s``, ``eta_text``, ``eta_spanne``, ``phase``,
        ``run`` {...}, ``eta_line``; per waiting order (``waiting_list``) ``start_in_s``, ``start_text``; at the top
        ``eta_runs`` (all active progress runs, also those without a slot). Existing fields stay unchanged."""
        now = time.time()
        folder = eta.progress_dir()
        hist = eta.load_history(folder)
        ests = [eta.estimate(r, hist, load=eta.load_sample(), now=now) for r in eta.load_runs(folder, now=now)]
        experience = self._experience_s()
        free_in = []
        for r in snap["runs"]:
            tid = live_threads.get(r["project"])
            mine = [e for e in ests if tid and e.get("thread") == tid and e.get("state") != "done"]
            est = mine[-1] if mine else None
            started = _utc_epoch(r.get("started_at"))
            runtime = max(0.0, now - started) if started else 0
            tid_i = int(tid) if tid else 0
            todo = engine._status_file(tid_i).get("todo") if tid_i else None
            todo = todo if isinstance(todo, dict) else {}
            t = eta.task_eta(runtime, todo.get("done"), todo.get("total"), run_est=est, experience_s=experience)
            text = eta.eta_text(t["eta_s"], t["lo_s"], t["hi_s"], unknown="unknown (first task of this kind)")
            # 0.44.0: far over the estimate -> "overdue since ..." instead of an estimate that stays at "~3 min" for hours
            step_since = (now - int(todo["stand_since"])) if str(todo.get("stand_since") or "").isdigit() else None
            over = eta.overdue_s(runtime, t, step_since_s=step_since, experience_s=experience,
                                 done=todo.get("done"), total=todo.get("total"))
            r["eta_overdue_since"] = int(now - over) if over is not None else None
            if over is not None:
                text = eta.overdue_text(now - over, now)
            r["eta_s"] = _round60(t["eta_s"])
            r["eta_text"] = text
            r["eta_spanne"] = [_round60(t["lo_s"]), _round60(t["hi_s"])] if t["eta_s"] is not None else None
            r["phase"] = (est or {}).get("phase")
            r["run"] = _run_brief(est) if est else None
            r["eta_line"] = eta.line(dict(est, text=text)) if est else text
            if over is not None:
                free_in.append(600)           # overdue: free in 10 min at the earliest (unknown, but not "soon")
            else:
                free_in.append(t["eta_s"] if t["eta_s"] is not None else max(600, (experience or 45 * 60) - runtime))
        active = snap.get("active")
        if active is None:
            free_in += [0] * max(0, len(waiting_orders))
        elif active > 0:
            # Runs above the active count only close the gap, they do not reopen a slot: the first
            # (live - active) finishers are dropped, then free slots are padded up to the active count.
            free_in = sorted(free_in)[max(0, len(free_in) - active):]
            free_in += [0] * max(0, active - len(free_in))
        durations = [experience] * len(waiting_orders)
        if active == 0:
            starts = [None] * len(waiting_orders)
        else:
            starts = eta.start_times(free_in, durations, fallback_s=45 * 60)
        waiting_list = []
        for d, t in zip(waiting_orders, starts):
            text = ("starts once a slot is switched on" if active == 0 else
                    "starts shortly" if t is not None and t < 60 else
                    eta.eta_text(t, prefix="starts in", unknown="start unknown"))
            waiting_list.append({"project": d.get("slug"), "thread_id": d.get("thread_id"), "start_in_s": _round60(t), "start_text": text})
        snap["waiting_list"] = waiting_list
        snap["eta_runs"] = [dict(_run_brief(e), thread=e.get("thread")) for e in ests]

    def _experience_s(self):
        """Median duration of the latest finished tasks (None without enough data)."""
        try:
            rows = db.query_all("SELECT started_at, finished_at FROM tasks WHERE status = 'done' AND finished_at IS NOT NULL "
                                "AND started_at IS NOT NULL ORDER BY id DESC LIMIT 200")
        except Exception:
            return None
        vals = []
        for r in rows:
            a, b = _utc_epoch(r["started_at"]), _utc_epoch(r["finished_at"])
            if a and b and b > a:
                vals.append(b - a)
        if len(vals) < 3:
            return None
        vals.sort()
        return vals[len(vals) // 2]

    def _handle(self, d, pool_full=False, settings=None):
        """Route one descriptor. Returns "requeued_pool" when it had to wait for a free slot of its role
        (``d["role"]``: build or review; ``pool_full`` = an earlier order of the same role already waits)."""
        role = d.get("role") or "build"
        slug = d["slug"]
        kind = d.get("kind", "new")
        thread_id = int(d["thread_id"])
        alive = self._alive(slug)
        if slug == issue_flow.PROJECT:
            return self._handle_analysis(d, alive, kind, thread_id, role, pool_full, settings)
        if slug == chief_runtime.PROJECT and not alive and kind in ("new", "followup") and chief_stopped():
            self._requeue(d)                  # kill switch OFF-chief: no Chief run starts; the order waits, never lost
            return "requeued_pool"
        seat = slug == chief_runtime.PROJECT  # the coordinator's own seat: never waits for a build slot or an account
        if kind in ("followup", "compact", "stop"):
            if alive and alive["thread_id"] == thread_id:
                # the whole order rides along: a run that is just closing never reads it, then _monitor re-queues it
                self._drop_inbox(thread_id, {"kind": kind, "id": d.get("id"),
                                             "text": d.get("text", ""), "order": d})
                return None
            if kind == "followup" and alive:
                # One working tree per project: the project is busy with ANOTHER thread. Never start a second run
                # in the same workspace, and never drop the follow-up — it waits until the project is free.
                self._requeue(d)
                return None
            if kind == "followup" and not alive:
                if update_guard.hold_new_runs():
                    # An update waits for the running tasks (or is being installed): no new run starts meanwhile.
                    self._requeue(d)
                    return "requeued_pool"
                if not seat and (pool_full or self._pool_full(role, settings)):
                    self._requeue(d)
                    return "requeued_pool"
                if not seat and self._account_full(d):
                    self._requeue(d)          # only this account is at its limit: later orders of other accounts go on
                    return "requeued_account"
                self._launch(d)   # resume via session_id if present
            # compact/stop with no live session → nothing to do
            return None
        # kind == new
        if alive:
            # project busy with another thread → requeue this descriptor for later
            self._requeue(d)
            return None
        if update_guard.hold_new_runs():
            self._requeue(d)
            return "requeued_pool"
        if not seat and (pool_full or self._pool_full(role, settings)):
            self._requeue(d)
            return "requeued_pool"
        if not seat and self._account_full(d):
            self._requeue(d)
            return "requeued_account"
        self._launch(d)
        return None

    def _handle_analysis(self, d, alive, kind, thread_id, role, pool_full, settings):
        """An analysis is one run without follow-ups (its sandbox has no inbox from outside). A stop ends the
        container; a new order waits until its snapshot is ready and the system project is free."""
        if kind != "new":
            if kind == "stop" and alive and alive["thread_id"] == thread_id:
                try:
                    alive["container"].kill()
                except Exception as e:   # noqa: BLE001
                    _log("stop of analysis %s: %s" % (thread_id, e))
            return None
        state = issue_flow.sandbox_state(thread_id)
        if state == "gone":
            _log("analysis order %s dropped: no analysis belongs to this thread" % thread_id)
            return None
        if state == "wait" or alive:
            self._requeue(d)
            return None
        if update_guard.hold_new_runs() or pool_full or self._pool_full(role, settings):
            self._requeue(d)
            return "requeued_pool"
        if self._account_full(d):
            self._requeue(d)
            return "requeued_account"
        try:
            self._launch(d)
        except Exception as e:
            issue_flow.sandbox_failed(thread_id, "the sandbox could not start: %s" % e)
            raise
        return None

    def _requeue(self, d):
        try:
            p = os.path.join(TASK_QUEUE, "%s.json" % d["id"])
            tmp = p + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(d, f, ensure_ascii=False)
            os.replace(tmp, p)
        except OSError as e:
            _log("requeue failed: %s" % e)

    @staticmethod
    def _queue_order(name):
        """Control descriptors (non-numeric names) first, then strictly by task id (9 before 10). Only the fallback
        for the order: ``poll_once`` sorts with ``queue_priority.sort_key`` (the same FIFO unless a priority is set)."""
        stem = name[:-5] if name.endswith(".json") else name
        return (1, int(stem), "") if stem.isdigit() else (0, 0, stem)

    def poll_once(self):
        try:
            names = sorted(os.listdir(TASK_QUEUE), key=self._queue_order)
        except OSError:
            return
        prio = queue_priority.load(PRIORITY_FILE)
        items = []
        for n in names:
            if not n.endswith(".json") or n.endswith(".tmp"):
                continue
            p = os.path.join(TASK_QUEUE, n)
            try:
                with open(p, "r", encoding="utf-8") as f:
                    d = json.load(f)
                if not isinstance(d, dict):
                    raise ValueError("descriptor is not an object")
            except (OSError, ValueError):
                try: os.remove(p)
                except OSError: pass
                continue
            items.append((n, p, d))
        # Priority (0.48.0): urgent before normal, a manual rank inside the class; without any priority this is the
        # old strict FIFO by task id. sorted() is stable, so equal keys keep the order of the listing above.
        # The Chief's wake goes first: it is the coordinator, a short run on its own seat (docs/chief-runtime.md).
        items.sort(key=lambda it: (it[2].get("slug") != chief_runtime.PROJECT,) + tuple(queue_priority.sort_key(it[2], prio)))
        index = review_flow.reviewer_index()
        settings = self._review_settings()
        full = set()              # roles whose slots are full in this pass
        for n, p, d in items:
            try:
                os.remove(p)
            except OSError:
                continue          # claimed or removed (stop) meanwhile
            try:
                d = self._with_role(d, index)
                # Once the slots of a role are full, every later order of that role waits too (no overtaking inside
                # the class); reviewer orders never wait behind builders and the other way round.
                if self._handle(d, pool_full=d["role"] in full, settings=settings) == "requeued_pool" \
                        and d["role"] != CHIEF_ROLE:
                    full.add(d["role"])
            except Exception as e:
                _log("handle error for %s: %s" % (n, e))

    # ---- deploy the app the agent built --------------------------------
    def _secret_gate(self, project_id, src, thread_id) -> bool:
        """True if the built code is clear of hard-coded secrets. On a blocking
        finding: log it, tell the user in the live feed, and return False so the
        deploy is skipped and the project stays not-live."""
        try:
            scan = scan_tree(src)
        except Exception as e:   # a scanner bug must not wedge every deploy
            _log("secret scan error for %s: %s — deploying anyway" % (project_id, e))
            return True
        if not scan.get("blocking"):
            return True
        files = sorted({f["file"] for f in scan["findings"] if f["severity"] == "block"})
        preview = ", ".join(files[:5]) + (" …" if len(files) > 5 else "")
        _log("DEPLOY BLOCKED for %s: %d secret finding(s) in %s"
             % (project_id, scan["blocking"], preview))
        self._note_live(thread_id,
            "🚫 Live deploy blocked — the leak scanner found %d hard-coded secret(s) "
            "in the built code (%s). Remove them (read the value from an environment "
            "variable or operator-supplied config instead) and it will deploy."
            % (scan["blocking"], preview))
        return False

    def deploy(self, project_id, port, thread_id=None):
        """Build an image from the project workspace and run it as a sibling
        container on the given host port. If the workspace has no Dockerfile,
        a default static server is used so simple (index.html) apps just work.

        Before building, the workspace is scanned for hard-coded secrets (the same
        gate as publish): a real provider key / token / private-key block baked
        into the code is refused HERE, so it never lands inside a live image."""
        src = "%s/%s" % (WORKSPACES_BIND, project_id)
        if not os.path.isdir(src) or not os.listdir(src):
            return False
        if DEPLOY_SECRET_SCAN and not self._secret_gate(project_id, src, thread_id):
            return False
        ctx = tempfile.mkdtemp(prefix="aiw-build-")
        try:
            for entry in os.listdir(src):
                if entry in (".git", "node_modules", ".venv"):
                    continue
                s, d = os.path.join(src, entry), os.path.join(ctx, entry)
                if os.path.isdir(s):
                    shutil.copytree(s, d, ignore=shutil.ignore_patterns(".git", "node_modules", ".venv"))
                else:
                    shutil.copy2(s, d)
            if not os.path.exists(os.path.join(ctx, "Dockerfile")):
                with open(os.path.join(ctx, "Dockerfile"), "w", encoding="utf-8") as f:
                    f.write(DEFAULT_DOCKERFILE)
            tag = "aiwerkstatt-app-%s:latest" % project_id
            self._client.images.build(path=ctx, tag=tag, rm=True, forcerm=True)
        except Exception as e:
            _log("build failed for %s: %s" % (project_id, e))
            shutil.rmtree(ctx, ignore_errors=True)
            return False
        shutil.rmtree(ctx, ignore_errors=True)
        name = "aiwerkstatt-app-%s" % project_id
        try:
            self._client.containers.get(name).remove(force=True)
        except Exception:
            pass
        try:
            self._client.containers.run(
                tag, detach=True, name=name,
                ports={"8080/tcp": int(port)},
                restart_policy={"Name": "unless-stopped"},
                # Same lockdown as the agent-runner. The deployed app is the most
                # exposed container (it serves on a host port), so it gets no Linux
                # capabilities and cannot gain new privileges; it joins only the
                # default bridge, never the internal network, so it cannot reach the
                # control plane or the socket proxy.
                cap_drop=["ALL"], security_opt=["no-new-privileges"],
                mem_limit="1g", pids_limit=256)
            _log("deployed %s on host port %s" % (project_id, port))
            return True
        except Exception as e:
            _log("run failed for %s: %s" % (project_id, e))
            return False

    def purge_project(self, slug, thread_ids):
        """Remove everything a deleted project leaves behind so nothing survives on disk or in
        Docker: the deployed app container and its built image, the workspace tree, the
        persisted Claude session store, and every per-thread runtime file (inbox,
        live/sess/status/usage). Best-effort — a delete must fully clean up."""
        for op in (
            lambda: self._client.containers.get("aiwerkstatt-app-%s" % slug).remove(force=True),
            lambda: self._client.images.remove("aiwerkstatt-app-%s:latest" % slug, force=True),
        ):
            try:
                op()
            except Exception:
                pass
        for tree in ("%s/%s" % (WORKSPACES_BIND, slug), "%s/%s" % (AGENTHOME_BIND, slug)):
            shutil.rmtree(tree, ignore_errors=True)
        for tid in thread_ids or []:
            shutil.rmtree("%s/%s" % (INBOX_BIND, tid), ignore_errors=True)
            for p in ("%s/live-%s.jsonl" % (EVENTS_BIND, tid),
                      "%s/sess-%s.txt" % (EVENTS_BIND, tid),
                      "%s/status-%s.json" % (EVENTS_BIND, tid)):
                try:
                    os.remove(p)
                except OSError:
                    pass
        try:
            udir = os.path.join(EVENTS_BIND, "usage")
            for f in os.listdir(udir):
                if f.startswith("%s-" % slug) and f.endswith(".json"):
                    try:
                        os.remove(os.path.join(udir, f))
                    except OSError:
                        pass
        except OSError:
            pass

    def run_loop(self, interval=1.0):
        while self._client is None:
            _log("%s — orchestrator idle, retrying" % ((self._docker_error or "Docker not available")))
            time.sleep(max(interval, self.DOCKER_RETRY_SECONDS))
        _log("started (image=%s, docker=%s)" % (config.AGENT_RUNNER_IMAGE, config.DOCKER_HOST))
        while True:
            try:
                self.poll_once()
            except Exception as e:
                _log("poll error: %s" % e)
            time.sleep(interval)
