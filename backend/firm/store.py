"""Database access of the company core.

The company tables live in the same SQLite file as the rest of the app (``<data>/engine.db``), but
two processes write it now: the ``web`` container and the ``firm`` worker. Therefore:

* WAL journal and a generous busy timeout, so a reader never blocks a writer and a short write
  lock of the other process is waited for instead of failing;
* every write that must be atomic across processes runs in ``tx()`` = ``BEGIN IMMEDIATE`` (takes
  the write lock up front, so two readers can never claim the same event);
* the connection runs in autocommit mode (``isolation_level=None``); transactions are explicit.

The schema is created lazily on first use and migrated idempotently: a table, index or trigger is
created only when missing, a column added after the first release only when absent. Running the
migration twice, or in two processes at once, changes nothing further. Nothing here runs while
the master switch is off, because no caller opens the connection then.
"""
import contextlib
import os
import sqlite3
import threading
import time

import config
import secret_box

BUSY_TIMEOUT_MS = 15000

_lock = threading.RLock()
_conn = None
_path = None

SCHEMA = (
    """CREATE TABLE IF NOT EXISTS firm_events (
         id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, payload TEXT NOT NULL DEFAULT '{}',
         created TEXT NOT NULL, created_ts REAL NOT NULL, delivered_at TEXT, claimed_by TEXT,
         lease_until REAL, deliveries INTEGER NOT NULL DEFAULT 0, acked_at TEXT)""",
    "CREATE INDEX IF NOT EXISTS firm_events_open ON firm_events(acked_at, id)",
    "CREATE INDEX IF NOT EXISTS firm_events_created ON firm_events(created_ts)",
    """CREATE TABLE IF NOT EXISTS service_register (
         name TEXT PRIMARY KEY, title TEXT NOT NULL DEFAULT '', purpose TEXT NOT NULL DEFAULT '',
         state TEXT NOT NULL DEFAULT 'idle', last_run TEXT, next_run TEXT, switch TEXT,
         detail TEXT NOT NULL DEFAULT '', every_s INTEGER, updated_at TEXT)""",
    """CREATE TABLE IF NOT EXISTS audit_log (
         id INTEGER PRIMARY KEY, ts TEXT NOT NULL, actor TEXT NOT NULL, action TEXT NOT NULL,
         target TEXT NOT NULL DEFAULT '', detail TEXT NOT NULL DEFAULT '', hash TEXT NOT NULL,
         prev_hash TEXT NOT NULL)""",
    # append-only: the database itself refuses to change or delete an audit line
    """CREATE TRIGGER IF NOT EXISTS audit_log_no_update BEFORE UPDATE ON audit_log
         BEGIN SELECT RAISE(ABORT, 'audit_log is append-only'); END""",
    """CREATE TRIGGER IF NOT EXISTS audit_log_no_delete BEFORE DELETE ON audit_log
         BEGIN SELECT RAISE(ABORT, 'audit_log is append-only'); END""",
    # provider accounts (accounts.py): where a credential sits and how much it may use; never the secret itself
    """CREATE TABLE IF NOT EXISTS provider_accounts (
         id TEXT PRIMARY KEY, provider TEXT NOT NULL, name TEXT NOT NULL,
         kind TEXT NOT NULL CHECK (kind IN ('subscription','api_key','local')),
         budget_tokens INTEGER, window TEXT NOT NULL DEFAULT 'month' CHECK (window IN ('day','week','month')),
         source TEXT NOT NULL DEFAULT 'auto', max_concurrent INTEGER,
         secret_ref TEXT NOT NULL DEFAULT 'own', enabled INTEGER NOT NULL DEFAULT 1,
         created TEXT NOT NULL, updated TEXT NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS provider_accounts_provider ON provider_accounts(provider)",
    # one row per finished run; run_key = the usage file name, so a file is counted exactly once
    """CREATE TABLE IF NOT EXISTS usage_ledger (
         id INTEGER PRIMARY KEY AUTOINCREMENT, run_key TEXT NOT NULL UNIQUE, account_id TEXT,
         project_id TEXT NOT NULL DEFAULT '', thread_id INTEGER, provider TEXT NOT NULL DEFAULT '',
         model TEXT NOT NULL DEFAULT '', tokens_in INTEGER NOT NULL DEFAULT 0,
         tokens_out INTEGER NOT NULL DEFAULT 0, at REAL NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS usage_ledger_account ON usage_ledger(account_id, at)",
    "CREATE TABLE IF NOT EXISTS project_account (project_id TEXT PRIMARY KEY, account_id TEXT NOT NULL)",
    # optional, filled by the operator only; nothing is built in
    """CREATE TABLE IF NOT EXISTS price_table (
         model TEXT PRIMARY KEY, in_per_m REAL NOT NULL, out_per_m REAL NOT NULL, currency TEXT NOT NULL)""",
    # update watch (update_watch.py): one row per watched container (key = compose project/service or container name)
    """CREATE TABLE IF NOT EXISTS watch_items (
         id TEXT PRIMARY KEY, key TEXT NOT NULL UNIQUE, kind TEXT NOT NULL DEFAULT 'label',
         name TEXT NOT NULL DEFAULT '', project TEXT, service TEXT, container_id TEXT, replicas INTEGER,
         image_ref TEXT, image_id TEXT, local_digests TEXT, working_dir TEXT, config_files TEXT,
         status TEXT, health TEXT, restarts INTEGER, restarts_base INTEGER, restarts_base_at REAL,
         label_probe TEXT, label_window TEXT,
         mode TEXT NOT NULL DEFAULT 'observe' CHECK (mode IN ('observe','apply')),
         probe TEXT, window TEXT, maturity_days REAL,
         check_state TEXT NOT NULL DEFAULT 'pending', check_error TEXT, last_check REAL,
         force_check INTEGER NOT NULL DEFAULT 0,
         remote_digest TEXT, candidate_digest TEXT, candidate_seen REAL, newer_tag TEXT, newer_tag_seen REAL,
         blocked_digest TEXT, retry_after REAL, active_run TEXT, detail TEXT NOT NULL DEFAULT '',
         present INTEGER NOT NULL DEFAULT 1, last_seen REAL, created REAL NOT NULL, updated REAL NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS watch_runs (
         id TEXT PRIMARY KEY, item_id TEXT NOT NULL, key TEXT NOT NULL, phase TEXT NOT NULL, exec_id TEXT,
         started REAL NOT NULL, phase_at REAL NOT NULL, finished REAL, image_ref TEXT, from_digest TEXT,
         to_digest TEXT, old_image_id TEXT, before TEXT, after TEXT, reasons TEXT, detail TEXT NOT NULL DEFAULT '')""",
    "CREATE INDEX IF NOT EXISTS watch_runs_item ON watch_runs(item_id, started)",
    "CREATE TABLE IF NOT EXISTS watch_projects (project TEXT PRIMARY KEY, added_by TEXT NOT NULL, added REAL NOT NULL)",
    # decision register and request book (docs/firm-book.md)
    """CREATE TABLE IF NOT EXISTS decisions (
         id INTEGER PRIMARY KEY AUTOINCREMENT, topic TEXT NOT NULL, key TEXT NOT NULL UNIQUE,
         state TEXT NOT NULL, text TEXT NOT NULL, source TEXT NOT NULL DEFAULT '', author TEXT NOT NULL DEFAULT '',
         revision INTEGER NOT NULL DEFAULT 1, created TEXT NOT NULL, updated TEXT NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS decisions_state ON decisions(state, updated)",
    """CREATE TABLE IF NOT EXISTS requests (
         id INTEGER PRIMARY KEY AUTOINCREMENT, quote TEXT NOT NULL, project TEXT NOT NULL DEFAULT '',
         state TEXT NOT NULL DEFAULT 'open', refs TEXT NOT NULL DEFAULT '{}', waiting_for TEXT NOT NULL DEFAULT '',
         acceptance_proof TEXT NOT NULL DEFAULT '', release TEXT NOT NULL DEFAULT '', note TEXT NOT NULL DEFAULT '',
         source TEXT NOT NULL DEFAULT '', author TEXT NOT NULL DEFAULT '', created TEXT NOT NULL, updated TEXT NOT NULL,
         state_since TEXT NOT NULL, published_at TEXT, accepted_at TEXT, accepted_by TEXT, last_reminded TEXT)""",
    "CREATE INDEX IF NOT EXISTS requests_state ON requests(state, updated)",
    """CREATE TABLE IF NOT EXISTS book_proposals (
         id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, payload TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'pending',
         proposed_by TEXT NOT NULL, created TEXT NOT NULL, decided_by TEXT, decided_at TEXT, result TEXT NOT NULL DEFAULT '')""",
    # tier policy (tiers.py): overrides only; a class without a row uses the auto-mode default of the provider
    """CREATE TABLE IF NOT EXISTS tier_policy (
         provider TEXT NOT NULL, class TEXT NOT NULL, model TEXT NOT NULL, effort TEXT NOT NULL DEFAULT '',
         updated TEXT NOT NULL, updated_by TEXT NOT NULL DEFAULT '', PRIMARY KEY (provider, class))""",
    # plans (docs/firm-plans.md): the plan text, its state and the frozen hash; ``ps`` is the engine's per-plan state
    """CREATE TABLE IF NOT EXISTS plans (
         name TEXT PRIMARY KEY, title TEXT NOT NULL DEFAULT '', json TEXT NOT NULL,
         state TEXT NOT NULL DEFAULT 'draft', sha TEXT NOT NULL DEFAULT '', sha256 TEXT NOT NULL DEFAULT '',
         drafted_by TEXT NOT NULL DEFAULT '', drafted_at TEXT, approved_by TEXT, approved_at TEXT,
         ps TEXT NOT NULL DEFAULT '{}', updated_at TEXT)""",
    """CREATE TABLE IF NOT EXISTS plan_entry_state (
         plan TEXT NOT NULL, entry_key TEXT NOT NULL, state TEXT NOT NULL DEFAULT '', data TEXT NOT NULL DEFAULT '{}',
         updated_at TEXT, PRIMARY KEY (plan, entry_key))""",
    # the text of a plan at its approval (docs/firm-plans.md): the base of the draft <-> approved comparison
    """CREATE TABLE IF NOT EXISTS plan_approved (
         name TEXT PRIMARY KEY, json TEXT NOT NULL, sha256 TEXT NOT NULL DEFAULT '', approved_by TEXT, approved_at TEXT)""",
    # plan engine state that belongs to no single plan: filing log, pace measurements, runway warning, idle minutes, settings
    "CREATE TABLE IF NOT EXISTS plan_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL DEFAULT '{}')",
    # issue watch (issue_watch.py, docs/issue-watch.md): watched repos with poll cursors (ETag per listing),
    # one case per repo#number, reporters by numeric forge id, a ledger row per contribution (unique source key),
    # at most ONE open task per repo#number (partial unique index), drafts waiting for a click, approval level per stage
    """CREATE TABLE IF NOT EXISTS issue_repos (
         id TEXT PRIMARY KEY, remote TEXT NOT NULL UNIQUE, forge_url TEXT NOT NULL, forge TEXT NOT NULL,
         project TEXT NOT NULL DEFAULT '', poll_s INTEGER, enabled INTEGER NOT NULL DEFAULT 1,
         added_by TEXT NOT NULL DEFAULT '', created REAL NOT NULL, updated REAL NOT NULL,
         issues_since TEXT, issues_etag TEXT, comments_since TEXT, comments_etag TEXT,
         last_poll REAL, last_ok REAL, last_change REAL, last_status TEXT, last_error TEXT, token_warning TEXT,
         paused_until REAL, force_poll INTEGER NOT NULL DEFAULT 0, polls INTEGER NOT NULL DEFAULT 0,
         not_modified INTEGER NOT NULL DEFAULT 0, last_reconcile REAL)""",
    """CREATE TABLE IF NOT EXISTS issue_cases (
         id INTEGER PRIMARY KEY AUTOINCREMENT, repo_id TEXT NOT NULL, remote TEXT NOT NULL, number INTEGER NOT NULL,
         kind TEXT NOT NULL CHECK (kind IN ('issue','pr')), forge_id INTEGER, title TEXT NOT NULL DEFAULT '',
         url TEXT NOT NULL DEFAULT '', forge_state TEXT NOT NULL DEFAULT 'open', reporter_forge TEXT, reporter_id INTEGER,
         reporter_login TEXT NOT NULL DEFAULT '', author_association TEXT NOT NULL DEFAULT '',
         own_issue INTEGER NOT NULL DEFAULT 0, stage TEXT NOT NULL DEFAULT 'analysis', odd TEXT NOT NULL DEFAULT '[]',
         human_required INTEGER NOT NULL DEFAULT 0, body_sha TEXT, comments INTEGER NOT NULL DEFAULT 0,
         opened_at TEXT, opened_ts REAL, forge_updated_at TEXT, closed_at TEXT, answer_due REAL, answer_window_h REAL,
         answered_at REAL, escalated_at REAL, overdue_at REAL, created REAL NOT NULL, updated REAL NOT NULL,
         UNIQUE (repo_id, number))""",
    "CREATE INDEX IF NOT EXISTS issue_cases_due ON issue_cases(forge_state, answered_at, answer_due)",
    """CREATE TABLE IF NOT EXISTS reporters (
         forge TEXT NOT NULL, user_id INTEGER NOT NULL, login TEXT NOT NULL DEFAULT '',
         trusted INTEGER NOT NULL DEFAULT 0, alone INTEGER NOT NULL DEFAULT 0, note TEXT NOT NULL DEFAULT '',
         first_seen REAL, last_seen REAL, updated_by TEXT, updated REAL, PRIMARY KEY (forge, user_id))""",
    """CREATE TABLE IF NOT EXISTS reporter_ledger (
         id INTEGER PRIMARY KEY AUTOINCREMENT, forge TEXT NOT NULL, user_id INTEGER NOT NULL, repo_id TEXT NOT NULL,
         number INTEGER NOT NULL, kind TEXT NOT NULL, source_key TEXT NOT NULL UNIQUE, at TEXT NOT NULL DEFAULT '',
         recorded REAL NOT NULL, via TEXT NOT NULL DEFAULT 'poll')""",
    "CREATE INDEX IF NOT EXISTS reporter_ledger_user ON reporter_ledger(forge, user_id, at)",
    "CREATE INDEX IF NOT EXISTS reporter_ledger_case ON reporter_ledger(repo_id, number)",
    """CREATE TABLE IF NOT EXISTS issue_tasks (
         id INTEGER PRIMARY KEY AUTOINCREMENT, case_id INTEGER NOT NULL, repo_id TEXT NOT NULL, number INTEGER NOT NULL,
         thread_id INTEGER, state TEXT NOT NULL DEFAULT 'open' CHECK (state IN ('open','closed')),
         created REAL NOT NULL, created_by TEXT NOT NULL DEFAULT '', closed REAL, notes INTEGER NOT NULL DEFAULT 0)""",
    "CREATE UNIQUE INDEX IF NOT EXISTS issue_tasks_one_open ON issue_tasks(repo_id, number) WHERE state='open'",
    """CREATE TABLE IF NOT EXISTS issue_task_notes (
         id INTEGER PRIMARY KEY AUTOINCREMENT, task_id INTEGER NOT NULL, text TEXT NOT NULL, by TEXT NOT NULL DEFAULT '',
         created REAL NOT NULL, delivered REAL)""",
    """CREATE TABLE IF NOT EXISTS issue_drafts (
         id INTEGER PRIMARY KEY AUTOINCREMENT, case_id INTEGER NOT NULL, stage TEXT NOT NULL,
         action TEXT NOT NULL DEFAULT 'comment', body TEXT NOT NULL DEFAULT '', state TEXT NOT NULL DEFAULT 'pending',
         created_by TEXT NOT NULL DEFAULT '', created REAL NOT NULL, decided_by TEXT, decided REAL, posted REAL,
         forge_comment_id INTEGER, error TEXT)""",
    "CREATE INDEX IF NOT EXISTS issue_drafts_case ON issue_drafts(case_id, state)",
    """CREATE TABLE IF NOT EXISTS issue_policy (
         stage TEXT PRIMARY KEY, level TEXT NOT NULL CHECK (level IN ('draft','trusted_alone')),
         updated_by TEXT NOT NULL DEFAULT '', updated REAL NOT NULL)""",
    # issue watch flow (issue_flow.py, docs/issue-watch.md, entry I2): one sandboxed analysis run per request (at most one
    # queued or running per case), and the proof that a published release contains the fix (or a person's "no fix needed")
    """CREATE TABLE IF NOT EXISTS issue_analyses (
         id INTEGER PRIMARY KEY AUTOINCREMENT, case_id INTEGER NOT NULL, thread_id INTEGER,
         state TEXT NOT NULL DEFAULT 'preparing' CHECK (state IN ('preparing','queued','done','failed')),
         ready INTEGER NOT NULL DEFAULT 0, commit_sha TEXT, snapshot INTEGER NOT NULL DEFAULT 0, auto INTEGER NOT NULL DEFAULT 0,
         created_by TEXT NOT NULL DEFAULT '', created REAL NOT NULL, finished REAL,
         classification TEXT NOT NULL DEFAULT '', summary TEXT NOT NULL DEFAULT '', task_title TEXT NOT NULL DEFAULT '',
         task_text TEXT NOT NULL DEFAULT '', reply TEXT NOT NULL DEFAULT '', question TEXT NOT NULL DEFAULT '',
         fix_path TEXT NOT NULL DEFAULT '', fix_pattern TEXT NOT NULL DEFAULT '', error TEXT)""",
    "CREATE UNIQUE INDEX IF NOT EXISTS issue_analyses_one_open ON issue_analyses(case_id) "
    "WHERE state IN ('preparing','queued')",
    "CREATE INDEX IF NOT EXISTS issue_analyses_thread ON issue_analyses(thread_id)",
    """CREATE TABLE IF NOT EXISTS issue_proofs (
         id INTEGER PRIMARY KEY AUTOINCREMENT, case_id INTEGER NOT NULL,
         kind TEXT NOT NULL CHECK (kind IN ('release','no_fix')), version TEXT NOT NULL DEFAULT '',
         tag TEXT NOT NULL DEFAULT '', commit_sha TEXT NOT NULL DEFAULT '', release_url TEXT NOT NULL DEFAULT '',
         path TEXT NOT NULL DEFAULT '', pattern TEXT NOT NULL DEFAULT '', ok INTEGER NOT NULL DEFAULT 0,
         checks TEXT NOT NULL DEFAULT '[]', reason TEXT NOT NULL DEFAULT '', created_by TEXT NOT NULL DEFAULT '',
         created REAL NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS issue_proofs_case ON issue_proofs(case_id, id)",
    # small key/value store of the company core (notifier settings, cursors)
    "CREATE TABLE IF NOT EXISTS firm_kv (k TEXT PRIMARY KEY, v TEXT NOT NULL)",
    # notifier (notify.py): one row per message; state pending (waits for delivery), sent, failed, report (never delivered:
    # level C, or no channel configured). Level D is only counted (notify_counts).
    """CREATE TABLE IF NOT EXISTS notify_queue (
         id INTEGER PRIMARY KEY AUTOINCREMENT, level TEXT NOT NULL, title TEXT NOT NULL, text TEXT NOT NULL DEFAULT '',
         source TEXT NOT NULL DEFAULT '', created_ts REAL NOT NULL, state TEXT NOT NULL DEFAULT 'pending',
         attempts INTEGER NOT NULL DEFAULT 0, next_try REAL NOT NULL DEFAULT 0, sent_ts REAL, error TEXT NOT NULL DEFAULT '')""",
    "CREATE INDEX IF NOT EXISTS notify_queue_state ON notify_queue(state, level, id)",
    """CREATE TABLE IF NOT EXISTS notify_counts (
         day TEXT NOT NULL, source TEXT NOT NULL, n INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (day, source))""",
    # night report (night_report.py): one row per local day; body = sections as JSON; checks = ticked items
    """CREATE TABLE IF NOT EXISTS night_reports (
         day TEXT PRIMARY KEY, created_ts REAL NOT NULL, window_from REAL NOT NULL, window_to REAL NOT NULL,
         body TEXT NOT NULL, path TEXT NOT NULL DEFAULT '', delivered INTEGER NOT NULL DEFAULT 0)""",
    """CREATE TABLE IF NOT EXISTS report_checks (
         day TEXT NOT NULL, item_id TEXT NOT NULL, checked_by TEXT NOT NULL, checked_at TEXT NOT NULL,
         PRIMARY KEY (day, item_id))""",
    # sign-in security (entry S1, docs/sign-in-security.md); ``name`` is the lower-case user name
    """CREATE TABLE IF NOT EXISTS user_auth (
         name TEXT PRIMARY KEY, password_hash TEXT, totp_secret TEXT, totp_created TEXT,
         totp_last_step INTEGER NOT NULL DEFAULT 0, recovery TEXT NOT NULL DEFAULT '[]', updated TEXT)""",
    """CREATE TABLE IF NOT EXISTS user_passkeys (
         id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, credential_id TEXT NOT NULL UNIQUE,
         public_key TEXT NOT NULL, sign_count INTEGER NOT NULL DEFAULT 0, rp_id TEXT NOT NULL,
         label TEXT NOT NULL DEFAULT '', created TEXT NOT NULL, last_used TEXT)""",
    "CREATE INDEX IF NOT EXISTS user_passkeys_name ON user_passkeys(name)",
    """CREATE TABLE IF NOT EXISTS auth_challenges (
         challenge TEXT PRIMARY KEY, name TEXT NOT NULL, kind TEXT NOT NULL, created_ts REAL NOT NULL,
         extra TEXT NOT NULL DEFAULT '{}')""",
    """CREATE TABLE IF NOT EXISTS auth_confirm (
         id TEXT PRIMARY KEY, name TEXT NOT NULL, purpose TEXT NOT NULL, method TEXT NOT NULL,
         path TEXT NOT NULL, body_sha TEXT NOT NULL, created_ts REAL NOT NULL, challenge TEXT,
         token_sha TEXT UNIQUE, verified_ts REAL, used_ts REAL, attempts INTEGER NOT NULL DEFAULT 0)""",
    """CREATE TABLE IF NOT EXISTS firm_settings (
         key TEXT PRIMARY KEY, value TEXT NOT NULL, updated TEXT, updated_by TEXT)""",
    # Chief runtime (entry C1, docs/chief-runtime.md): events waiting for the next wake (event_id is the key, so an
    # event reaches the Chief once), the wakes with their events, proposals, questions and the daily action count
    """CREATE TABLE IF NOT EXISTS chief_pending (
         event_id INTEGER PRIMARY KEY, kind TEXT NOT NULL, payload TEXT NOT NULL DEFAULT '{}',
         created_ts REAL NOT NULL, added_ts REAL NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS chief_wakes (
         id INTEGER PRIMARY KEY AUTOINCREMENT, created REAL NOT NULL, reason TEXT NOT NULL, events INTEGER NOT NULL,
         human INTEGER NOT NULL DEFAULT 0, mode TEXT NOT NULL DEFAULT '', state TEXT NOT NULL DEFAULT 'pending'
         CHECK (state IN ('pending','filed')), thread_id INTEGER, task_id INTEGER, filed REAL)""",
    """CREATE TABLE IF NOT EXISTS chief_wake_events (
         event_id INTEGER PRIMARY KEY, wake_id INTEGER NOT NULL, kind TEXT NOT NULL, payload TEXT NOT NULL DEFAULT '{}',
         created_ts REAL NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS chief_wake_events_wake ON chief_wake_events(wake_id)",
    """CREATE TABLE IF NOT EXISTS chief_proposals (
         id INTEGER PRIMARY KEY AUTOINCREMENT, action TEXT NOT NULL, payload TEXT NOT NULL DEFAULT '{}',
         reason TEXT NOT NULL DEFAULT '', state TEXT NOT NULL DEFAULT 'pending'
         CHECK (state IN ('pending','done','failed','rejected')), created REAL NOT NULL,
         created_by TEXT NOT NULL DEFAULT '', decided_by TEXT, decided REAL, result TEXT)""",
    "CREATE INDEX IF NOT EXISTS chief_proposals_state ON chief_proposals(state, id)",
    """CREATE TABLE IF NOT EXISTS chief_questions (
         id INTEGER PRIMARY KEY AUTOINCREMENT, text TEXT NOT NULL, options TEXT NOT NULL DEFAULT '[]',
         state TEXT NOT NULL DEFAULT 'open' CHECK (state IN ('open','answered')), created REAL NOT NULL,
         created_by TEXT NOT NULL DEFAULT '', answer TEXT, answered_by TEXT, answered REAL)""",
    """CREATE TABLE IF NOT EXISTS chief_actions (
         id INTEGER PRIMARY KEY AUTOINCREMENT, at REAL NOT NULL, day TEXT NOT NULL, action TEXT NOT NULL,
         target TEXT NOT NULL DEFAULT '', mode TEXT NOT NULL DEFAULT '', outcome TEXT NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS chief_actions_day ON chief_actions(day, outcome)",
    # entry C4 (docs/chief-events.md): the dedup window of the event reporter, one row per key
    """CREATE TABLE IF NOT EXISTS chief_event_seen (
         key TEXT PRIMARY KEY, kind TEXT NOT NULL, first_ts REAL NOT NULL, last_ts REAL NOT NULL,
         count INTEGER NOT NULL DEFAULT 1, day TEXT NOT NULL DEFAULT '', day_count INTEGER NOT NULL DEFAULT 1,
         suppressed INTEGER NOT NULL DEFAULT 0, hint_day TEXT NOT NULL DEFAULT '')""",
    # Chat with the Chief (entry C3, docs/chief-chat.md): one table for text, question cards and proposal cards (a card
    # points at its chief_questions / chief_proposals row by ref), the state of every person's message (sent, seen,
    # answered) and the small attachments (washed text or a checked image, at most 2 MB each)
    """CREATE TABLE IF NOT EXISTS chat_messages (
         id INTEGER PRIMARY KEY AUTOINCREMENT, author TEXT NOT NULL CHECK (author IN ('human','chief','system')),
         by TEXT NOT NULL DEFAULT '', kind TEXT NOT NULL DEFAULT 'text' CHECK (kind IN ('text','question','proposal')),
         body TEXT NOT NULL DEFAULT '', reply_to INTEGER, state TEXT NOT NULL DEFAULT '', ref INTEGER,
         created REAL NOT NULL, seen REAL, answered REAL)""",
    "CREATE INDEX IF NOT EXISTS chat_messages_reply ON chat_messages(reply_to)",
    """CREATE TABLE IF NOT EXISTS chat_attachments (
         id INTEGER PRIMARY KEY AUTOINCREMENT, message_id INTEGER NOT NULL, name TEXT NOT NULL, mime TEXT NOT NULL,
         size INTEGER NOT NULL, data BLOB NOT NULL, created REAL NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS chat_attachments_msg ON chat_attachments(message_id)",
    # The Chief as the one entry point (docs/chief-central.md): which tasks the Chief made of which chat message (with
    # the tier it chose and why), and its acceptance of a finished task
    """CREATE TABLE IF NOT EXISTS chief_links (
         id INTEGER PRIMARY KEY AUTOINCREMENT, message_id INTEGER NOT NULL, thread_id INTEGER NOT NULL,
         project_id TEXT NOT NULL DEFAULT '', action TEXT NOT NULL, tier TEXT NOT NULL DEFAULT '',
         model TEXT NOT NULL DEFAULT '', effort TEXT NOT NULL DEFAULT '', reason TEXT NOT NULL DEFAULT '',
         proposal_id INTEGER, created REAL NOT NULL, UNIQUE (message_id, thread_id, action))""",
    "CREATE INDEX IF NOT EXISTS chief_links_msg ON chief_links(message_id)",
    """CREATE TABLE IF NOT EXISTS chief_accepts (
         thread_id INTEGER PRIMARY KEY, note TEXT NOT NULL DEFAULT '', by TEXT NOT NULL DEFAULT '', at REAL NOT NULL)""",
)

# Columns added after the first release of a company table: (table, column, SQL type and default).
ADDED_COLUMNS = (
    # Chief without an agent CLI (accounts.py, docs/chief-runtime.md): how a Chief run on this account works
    ("provider_accounts", "runtime", "TEXT NOT NULL DEFAULT 'cli'"),
    ("provider_accounts", "api_form", "TEXT NOT NULL DEFAULT 'auto'"),
    ("provider_accounts", "endpoint", "TEXT NOT NULL DEFAULT ''"),
    # GitHub Copilot (docs/providers-copilot.md): an optional monthly budget of the plan's unit (AI credits) per account
    ("provider_accounts", "budget_credits", "INTEGER"),
    # issue watch flow (entry I2): the fix file and text the proof looks for, the accepted proof, when the final reply
    # was posted, and the last release tag the automatic proof check looked at
    ("issue_cases", "fix_path", "TEXT NOT NULL DEFAULT ''"),
    ("issue_cases", "fix_pattern", "TEXT NOT NULL DEFAULT ''"),
    ("issue_cases", "proof_id", "INTEGER"),
    ("issue_cases", "final_at", "REAL"),
    ("issue_cases", "proof_seen_tag", "TEXT NOT NULL DEFAULT ''"),
    ("issue_cases", "proof_checked_at", "REAL"),
    # kind interim | final | close (derived when the draft is made), the way it reached the forge (human | alone)
    ("issue_drafts", "kind", "TEXT NOT NULL DEFAULT ''"),
    ("issue_drafts", "way", "TEXT NOT NULL DEFAULT ''"),
    ("issue_drafts", "proof_id", "INTEGER"),
    # update watch, entry U3: operator decisions on one item (hold, skipped version, "apply now" request)
    ("watch_items", "held", "INTEGER NOT NULL DEFAULT 0"),
    ("watch_items", "held_until", "REAL"),
    ("watch_items", "held_by", "TEXT"),
    ("watch_items", "skipped_digest", "TEXT"),
    ("watch_items", "skipped_tag", "TEXT"),
    ("watch_items", "apply_now_digest", "TEXT"),
    ("watch_items", "apply_now_by", "TEXT"),
    ("watch_items", "apply_now_at", "REAL"),
)


def db_path():
    return _path or os.path.join(config.DATA, "engine.db")


def data_dir():
    """``<data>/firm``: kill switch files, the audit head anchor, the worker heartbeat."""
    return os.path.join(os.path.dirname(os.path.abspath(db_path())), "firm")


def ensure_data_dir():
    d = data_dir()
    os.makedirs(d, exist_ok=True)
    return d


def set_path(path):
    """Point the company core at another database file (tests, tools). Closes the open connection."""
    global _path
    close()
    _path = path


def close():
    global _conn
    with _lock:
        if _conn is not None:
            try:
                _conn.close()
            finally:
                _conn = None


def _columns(c, table):
    return {r[1] for r in c.execute("PRAGMA table_info(%s)" % table).fetchall()}


def migrate(c):
    """Create what is missing and add columns that are absent. Idempotent and safe in two processes
    at once (one write lock for the whole migration). Returns the list of added columns."""
    added = []
    c.execute("BEGIN IMMEDIATE")
    try:
        for stmt in SCHEMA:
            c.execute(stmt)
        for table, col, decl in ADDED_COLUMNS:
            if col not in _columns(c, table):
                c.execute("ALTER TABLE %s ADD COLUMN %s %s" % (table, col, decl))
                added.append("%s.%s" % (table, col))
        c.execute("COMMIT")
    except BaseException:
        c.execute("ROLLBACK")
        raise
    return added


def _enable_wal(c):
    """Switch the file to WAL (persistent, so only the first process has to). Changing the journal mode
    needs an exclusive lock, and SQLite answers "database is locked" at once for that statement in some
    races (another process just opened or is migrating) without calling the busy handler. So: look first
    (a read), and retry the switch until the busy timeout is used up."""
    deadline = time.monotonic() + BUSY_TIMEOUT_MS / 1000.0
    while True:
        try:
            if str(c.execute("PRAGMA journal_mode").fetchone()[0]).lower() == "wal":
                return
            c.execute("PRAGMA journal_mode=WAL")
            return
        except sqlite3.OperationalError as e:
            if "locked" not in str(e).lower() and "busy" not in str(e).lower():
                raise
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.05)


def conn():
    global _conn
    with _lock:
        if _conn is None:
            os.makedirs(os.path.dirname(os.path.abspath(db_path())), exist_ok=True)
            c = sqlite3.connect(db_path(), timeout=BUSY_TIMEOUT_MS / 1000.0, isolation_level=None,
                                check_same_thread=False)
            c.row_factory = sqlite3.Row
            c.execute("PRAGMA busy_timeout=%d" % BUSY_TIMEOUT_MS)
            _enable_wal(c)
            migrate(c)
            _conn = c
        return _conn


@contextlib.contextmanager
def tx():
    """One atomic write across processes: BEGIN IMMEDIATE ... COMMIT (ROLLBACK on any error)."""
    with _lock:
        c = conn()
        c.execute("BEGIN IMMEDIATE")
        try:
            yield c
        except BaseException:
            c.execute("ROLLBACK")
            raise
        c.execute("COMMIT")


def query_all(sql, args=()):
    with _lock:
        return conn().execute(sql, args).fetchall()


def query_one(sql, args=()):
    with _lock:
        return conn().execute(sql, args).fetchone()


def iso(ts=None):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() if ts is None else ts))


# ---------------------------------------------------------------- the app's secrets table (read only, decrypted)
# The web app writes the table (store.set_secret, encrypted with secret_box); the worker only reads it. A row that
# cannot be decrypted (missing or different key file) counts as absent, exactly like a secret that was never set.

def secret(key):
    """The plain value of one row of the app's ``secrets`` table, or None."""
    try:
        r = query_one("SELECT value FROM secrets WHERE key=?", (key,))
    except Exception:
        return None
    if not r:
        return None
    return secret_box.reveal(os.path.dirname(os.path.abspath(db_path())), key, r["value"], None)


def secret_rows(prefix):
    """[(key, plain value)] of the rows whose key starts with ``prefix``; undecryptable rows are left out."""
    try:
        rows = query_all("SELECT key, value FROM secrets WHERE substr(key, 1, ?)=? ORDER BY key", (len(prefix), prefix))
    except Exception:
        return []
    d = os.path.dirname(os.path.abspath(db_path()))
    out = []
    for r in rows:
        v = secret_box.reveal(d, r["key"], r["value"], None)
        if v is not None:
            out.append((r["key"], v))
    return out
