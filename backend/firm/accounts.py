"""Provider accounts and token metering of the company core (docs/provider-accounts.md).

Every credential source becomes one **account** (table ``provider_accounts``):

  subscription  a plan with a usage source that reports percent + reset (``quota_source``: planlimit, file)
  api_key       a key billed per token: consumption is counted here from the runners' usage events,
                against an optional token budget per day, week or month
  local         a model on the operator's own machine: no budget, only concurrency

Metering. A runner drops one usage file per finished run (provider, model, input and output tokens,
account). ``ingest_usage`` folds each file exactly once into ``usage_ledger`` (``run_key`` is the file
name, unique), so reading twice never counts twice and the history outlives the files. A window is a
calendar window in UTC (day, ISO week starting Monday, month); a new window starts counting from zero by
itself, nothing is deleted or reset. Currency appears only when the operator filled the optional price
table (``price_table``); there are NO built-in prices and the cost figure a provider CLI reports is
never used.

Projects choose their account (``project_account``). A project without a choice uses the account of its
provider that the migration created, which carries the legacy credentials, so behaviour is unchanged.

No secret is stored or returned here: an account only knows WHERE its credential sits (``secret_ref``:
``legacy`` = the provider-wide key/token of the sign-in page, ``own`` = a secret kept for this account by
the web app). Standard library only; everything sits behind ``AIWERKSTATT_FIRM`` and the area ``accounts``.
"""
import json
import os
import re
import time
from datetime import datetime, timedelta, timezone

from . import store, switches

KINDS = ("subscription", "api_key", "local")
WINDOWS = ("day", "week", "month")
SOURCES = ("auto", "file", "planlimit", "none")
SECRET_REFS = ("legacy", "own")
# How a Chief run on this account works (plan entry C2, docs/chief-runtime.md "Without an agent CLI"): the provider's
# agent CLI (default) or the native tool loop over the provider's HTTP API. Builders always use the agent CLI.
RUNTIMES = ("cli", "api")
API_FORMS = ("auto", "messages", "chat", "responses", "gemini")
API_FORM_OF_PROVIDER = {"claude": "messages", "codex": "chat", "gemini": "gemini"}
ENDPOINT_MAX = 300
# Plans that reset monthly instead of weekly (docs/providers-copilot.md): GitHub Copilot counts AI credits (or premium
# requests on the legacy billing) per calendar month and resets on the 1st, 00:00 UTC.
PLAN_WINDOW_OF_PROVIDER = {"copilot": "month"}
_ENDPOINT = re.compile(r"^https?://[A-Za-z0-9.\-\[\]:]+(/[A-Za-z0-9._~%!$&'()*+,;=:@/\-]*)?$")

_ID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,47}$")
_PROVIDER = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
NAME_MAX = 60
BUDGET_MAX = 10 ** 15
CURRENCY = re.compile(r"^[A-Za-z]{3}$|^[^\x00-\x1f]{1,4}$")


def enabled():
    return switches.enabled("accounts")


class AccountError(ValueError):
    """A request the user can fix (bad id, unknown kind, ...). The message is safe to show."""


# ---------- windows ----------

def _utc(ts):
    return datetime.fromtimestamp(ts, tz=timezone.utc)


def window_bounds(window, now=None):
    """(start, end) unix seconds of the calendar window (UTC) that contains ``now``."""
    if window not in WINDOWS:
        raise AccountError("window must be one of: %s" % ", ".join(WINDOWS))
    d = _utc(time.time() if now is None else now)
    day0 = d.replace(hour=0, minute=0, second=0, microsecond=0)
    if window == "day":
        start, end = day0, day0 + timedelta(days=1)
    elif window == "week":
        start = day0 - timedelta(days=day0.weekday())
        end = start + timedelta(days=7)
    else:
        start = day0.replace(day=1)
        end = (start.replace(year=start.year + 1, month=1) if start.month == 12
               else start.replace(month=start.month + 1))
    return start.timestamp(), end.timestamp()


# ---------- accounts ----------

def _row(r):
    return {"id": r["id"], "provider": r["provider"], "name": r["name"], "kind": r["kind"],
            "budget_tokens": r["budget_tokens"], "window": r["window"], "source": r["source"],
            "max_concurrent": r["max_concurrent"], "secret_ref": r["secret_ref"],
            "enabled": bool(r["enabled"]), "created": r["created"], "updated": r["updated"],
            "runtime": _col(r, "runtime", "cli"), "api_form": _col(r, "api_form", "auto"),
            "endpoint": _col(r, "endpoint", ""), "budget_credits": _col(r, "budget_credits", None),
            "plan_window": plan_window({"kind": r["kind"], "provider": r["provider"]})}


def plan_window(account):
    """The window a subscription account's plan counts in: ``month`` for GitHub Copilot, ``week`` for the others.
    None for API keys (their window is the budget window) and local accounts."""
    if (account or {}).get("kind") != "subscription":
        return None
    return PLAN_WINDOW_OF_PROVIDER.get((account or {}).get("provider"), "week")


def _col(r, name, default):
    try:
        v = r[name]
    except (IndexError, KeyError):
        return default
    return default if v is None else v


def endpoint_ok(url):
    """An API endpoint an admin may set: http(s), no user name or password, no query or fragment, short."""
    if not isinstance(url, str) or len(url) > ENDPOINT_MAX:
        return False
    if not url:
        return True
    head = url.split("://", 1)[-1].split("/", 1)[0]
    return bool(_ENDPOINT.match(url)) and "@" not in head and "?" not in url and "#" not in url


def get(account_id):
    r = store.query_one("SELECT * FROM provider_accounts WHERE id=?", (account_id,))
    return _row(r) if r else None


def list_accounts():
    return [_row(r) for r in store.query_all("SELECT * FROM provider_accounts ORDER BY provider, id")]


def _whole(v, name, lo=1, hi=BUDGET_MAX):
    if v is None or v == "":
        return None
    if isinstance(v, bool) or not isinstance(v, (int, float)) or int(v) != v or not lo <= int(v) <= hi:
        raise AccountError("%s must be a whole number from %d to %d, or empty" % (name, lo, hi))
    return int(v)


def _clean(d, base):
    """Validate the editable fields of ``d`` on top of ``base``; returns the merged, checked dict."""
    out = dict(base)
    if "name" in d:
        n = d["name"]
        if not isinstance(n, str) or not n.strip() or len(n.strip()) > NAME_MAX:
            raise AccountError("name must be 1-%d characters" % NAME_MAX)
        out["name"] = n.strip()
    if "kind" in d:
        if d["kind"] not in KINDS:
            raise AccountError("kind must be one of: %s" % ", ".join(KINDS))
        out["kind"] = d["kind"]
    if "window" in d:
        if d["window"] not in WINDOWS:
            raise AccountError("window must be one of: %s" % ", ".join(WINDOWS))
        out["window"] = d["window"]
    if "source" in d:
        if d["source"] not in SOURCES:
            raise AccountError("source must be one of: %s" % ", ".join(SOURCES))
        out["source"] = d["source"]
    if "budget_tokens" in d:
        out["budget_tokens"] = _whole(d["budget_tokens"], "budget_tokens")
    if "max_concurrent" in d:
        out["max_concurrent"] = _whole(d["max_concurrent"], "max_concurrent", 1, 1000)
    if "budget_credits" in d:
        out["budget_credits"] = _whole(d["budget_credits"], "budget_credits", 1, 10 ** 9)
    if "enabled" in d:
        out["enabled"] = 1 if d["enabled"] else 0
    if "secret_ref" in d:
        if d["secret_ref"] not in SECRET_REFS:
            raise AccountError("secret_ref must be one of: %s" % ", ".join(SECRET_REFS))
        out["secret_ref"] = d["secret_ref"]
    if "runtime" in d:
        if d["runtime"] not in RUNTIMES:
            raise AccountError("runtime must be one of: %s" % ", ".join(RUNTIMES))
        out["runtime"] = d["runtime"]
    if "api_form" in d:
        if d["api_form"] not in API_FORMS:
            raise AccountError("api_form must be one of: %s" % ", ".join(API_FORMS))
        out["api_form"] = d["api_form"]
    if "endpoint" in d:
        ep = d["endpoint"].strip().rstrip("/") if isinstance(d["endpoint"], str) else d["endpoint"]
        if not endpoint_ok(ep):
            raise AccountError("endpoint must be an http(s) address without user name, password, query or fragment "
                               "(at most %d characters), or empty" % ENDPOINT_MAX)
        out["endpoint"] = ep
    out.setdefault("runtime", "cli")
    out.setdefault("api_form", "auto")
    out.setdefault("endpoint", "")
    if out["runtime"] == "api":
        if out["kind"] == "subscription":
            raise AccountError("the API tool loop needs an API key or a local endpoint; a plan sign-in works only "
                               "with the agent CLI (runtime cli)")
        if out["api_form"] == "auto" and out.get("provider") not in API_FORM_OF_PROVIDER:
            raise AccountError("choose an api_form (messages, chat, responses or gemini) for this provider")
    # a budget only makes sense for a key billed per token; a plan reports its own percent, a local model has none
    if out["kind"] != "api_key":
        out["budget_tokens"] = None
    if out["kind"] != "subscription":
        out["source"] = "none"
    if out["kind"] != "local":
        out["max_concurrent"] = None
    # a monthly budget of the plan's own unit only for plans that count per month (Copilot), never for API keys
    if plan_window({"kind": out["kind"], "provider": out.get("provider")}) != "month":
        out["budget_credits"] = None
    out.setdefault("budget_credits", None)
    return out


def create(provider, name, kind, actor="system", account_id=None, **fields):
    if not isinstance(provider, str) or not _PROVIDER.match(provider):
        raise AccountError("provider must be 1-32 characters: lower-case letters, digits, - _")
    if account_id is None:
        base = re.sub(r"[^a-z0-9]+", "-", ("%s-%s" % (provider, name)).lower()).strip("-")[:40] or provider
        account_id, n = base, 2
        while get(account_id):
            account_id, n = "%s-%d" % (base, n), n + 1
    elif not isinstance(account_id, str) or not _ID.match(account_id):
        raise AccountError("id must be 1-48 characters: lower-case letters, digits, - _")
    elif get(account_id):
        raise AccountError("an account with this id exists already")
    base = {"name": "", "kind": "api_key", "window": "month", "source": "auto", "budget_tokens": None,
            "max_concurrent": None, "secret_ref": "own", "enabled": 1, "provider": provider,
            "runtime": "cli", "api_form": "auto", "endpoint": "", "budget_credits": None}
    v = _clean(dict(fields, name=name, kind=kind), base)
    now = store.iso()
    with store.tx() as c:
        c.execute("INSERT INTO provider_accounts(id,provider,name,kind,budget_tokens,window,source,max_concurrent,"
                  "secret_ref,enabled,created,updated,runtime,api_form,endpoint,budget_credits) "
                  "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                  (account_id, provider, v["name"], v["kind"], v["budget_tokens"], v["window"], v["source"],
                   v["max_concurrent"], v["secret_ref"], v["enabled"], now, now, v["runtime"], v["api_form"],
                   v["endpoint"], v["budget_credits"]))
    _audit(actor, "account.create", account_id, "%s %s" % (provider, v["kind"]))
    return get(account_id)


def update(account_id, changes, actor="system"):
    cur = get(account_id)
    if not cur:
        raise AccountError("unknown account")
    allowed = {k: v for k, v in changes.items()
               if k in ("name", "kind", "budget_tokens", "window", "source", "max_concurrent", "enabled", "secret_ref",
                        "runtime", "api_form", "endpoint", "budget_credits")}
    v = _clean(allowed, cur)
    with store.tx() as c:
        c.execute("UPDATE provider_accounts SET name=?,kind=?,budget_tokens=?,window=?,source=?,max_concurrent=?,"
                  "secret_ref=?,enabled=?,runtime=?,api_form=?,endpoint=?,budget_credits=?,updated=? WHERE id=?",
                  (v["name"], v["kind"], v["budget_tokens"], v["window"], v["source"], v["max_concurrent"],
                   v["secret_ref"], 1 if v["enabled"] else 0, v["runtime"], v["api_form"], v["endpoint"],
                   v["budget_credits"], store.iso(), account_id))
    _audit(actor, "account.update", account_id, ",".join(sorted(allowed)))
    return get(account_id)


def delete(account_id, actor="system"):
    """Remove an account. Its ledger rows stay (history); projects that chose it fall back to the default."""
    if not get(account_id):
        raise AccountError("unknown account")
    with store.tx() as c:
        c.execute("DELETE FROM project_account WHERE account_id=?", (account_id,))
        c.execute("DELETE FROM provider_accounts WHERE id=?", (account_id,))
    _audit(actor, "account.delete", account_id)


def _audit(actor, action, target, detail=""):
    """One audit line; a user name with spaces or emoji is reduced to the characters the chain accepts."""
    try:
        from . import audit
        who = re.sub(r"[^A-Za-z0-9_.:@/-]", "_", str(actor or ""))[:64].lstrip("_.:@/-") or "user"
        audit.append(who, action, target, detail)
    except Exception:
        pass   # the audit area may be switched off; an account change never fails because of that


audit_note = _audit


# ---------- migration of the existing credentials ----------

def migrate_legacy(connected, now=None):
    """Turn what exists today into accounts, once per provider, without touching credentials.

    ``connected`` = ``{provider_id: {"label": str, "oauth": bool, "key": bool, "needs_credentials": bool}}``
    as the web app reads it from its secret store and provider registry. A provider with a sign-in token
    becomes a ``subscription`` account, one with only a key an ``api_key`` account (no budget: behaviour
    unchanged), one that needs no credentials a ``local`` account. Providers that already own an account,
    even a differently named one, are skipped, so running this again changes nothing. Returns the new ids.
    """
    made = []
    have = {a["provider"] for a in list_accounts()}
    for pid, info in sorted((connected or {}).items()):
        if pid in have or not _PROVIDER.match(str(pid)):
            continue
        if info.get("oauth"):
            kind = "subscription"
        elif info.get("key"):
            kind = "api_key"
        elif not info.get("needs_credentials", True):
            kind = "local"
        else:
            continue   # not connected: nothing to migrate
        a = create(pid, info.get("label") or pid, kind, actor="migration", account_id=pid,
                   secret_ref="legacy", window="month", source="auto")
        made.append(a["id"])
    return made


# ---------- projects choose their account ----------

def assign_project(project_id, account_id, actor="system"):
    """Pick the account a project runs on; ``None`` returns it to the default."""
    if not isinstance(project_id, str) or not project_id or len(project_id) > 80:
        raise AccountError("unknown project")
    if account_id is None:
        with store.tx() as c:
            c.execute("DELETE FROM project_account WHERE project_id=?", (project_id,))
        _audit(actor, "account.assign", project_id, "default")
        return None
    a = get(account_id)
    if not a:
        raise AccountError("unknown account")
    with store.tx() as c:
        c.execute("INSERT OR REPLACE INTO project_account(project_id, account_id) VALUES(?,?)",
                  (project_id, account_id))
    _audit(actor, "account.assign", project_id, account_id)
    return a


def project_choice(project_id):
    r = store.query_one("SELECT account_id FROM project_account WHERE project_id=?", (project_id,))
    return r["account_id"] if r else None


def account_for(project_id, provider):
    """The account a run of this project uses: the project's choice if it exists, is enabled and belongs to
    the provider; else the first enabled account of the provider (the migrated default); else None (the run
    then uses exactly what it used before)."""
    chosen = project_choice(project_id) if project_id else None
    if chosen:
        a = get(chosen)
        if a and a["enabled"] and a["provider"] == provider:
            return a
    r = store.query_one("SELECT * FROM provider_accounts WHERE provider=? AND enabled=1 ORDER BY id LIMIT 1",
                        (provider,))
    return _row(r) if r else None


# ---------- price table (optional, default empty) ----------

def set_price(model, in_per_million, out_per_million, currency, actor="system"):
    """Operator-supplied price per one million tokens for a model name or name prefix. Nothing is built in."""
    if not isinstance(model, str) or not model.strip() or len(model) > 80:
        raise AccountError("model must be 1-80 characters")
    if not isinstance(currency, str) or not CURRENCY.match(currency):
        raise AccountError("currency must be a short code or symbol")
    vals = []
    for label, v in (("in", in_per_million), ("out", out_per_million)):
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 <= v <= 10 ** 9:
            raise AccountError("price %s must be a number from 0 to 1000000000" % label)
        vals.append(float(v))
    with store.tx() as c:
        c.execute("INSERT OR REPLACE INTO price_table(model,in_per_m,out_per_m,currency) VALUES(?,?,?,?)",
                  (model.strip(), vals[0], vals[1], currency))
    _audit(actor, "price.set", model.strip())


def delete_price(model, actor="system"):
    with store.tx() as c:
        c.execute("DELETE FROM price_table WHERE model=?", (model,))
    _audit(actor, "price.delete", model)


def prices():
    return [{"model": r["model"], "in_per_million": r["in_per_m"], "out_per_million": r["out_per_m"],
             "currency": r["currency"]} for r in store.query_all("SELECT * FROM price_table ORDER BY model")]


def _price_for(model, table):
    """Longest matching entry (exact name or prefix), or None."""
    best = None
    for p in table:
        if model and model.startswith(p["model"]) and (best is None or len(p["model"]) > len(best["model"])):
            best = p
    return best


# ---------- token metering ----------

def _int(v):
    try:
        n = int(v)
    except (TypeError, ValueError):
        return 0
    return n if n > 0 else 0


def ingest_usage(usage_dir):
    """Fold every not yet counted usage file of ``usage_dir`` into the ledger. Exactly once per file; a file
    that cannot be read or has no tokens is skipped. Returns the number of runs added."""
    try:
        names = sorted(n for n in os.listdir(usage_dir) if n.endswith(".json"))
    except OSError:
        return 0
    if not names:
        return 0
    known = {r["run_key"] for r in store.query_all("SELECT run_key FROM usage_ledger")}
    fresh = [n for n in names if n not in known]
    added = 0
    for n in fresh:
        try:
            with open(os.path.join(usage_dir, n), encoding="utf-8") as f:
                d = json.load(f)
        except (OSError, ValueError):
            continue
        if not isinstance(d, dict):
            continue
        t_in, t_out = _int(d.get("input_tokens")), _int(d.get("output_tokens"))
        if not (t_in or t_out):
            continue
        provider = str(d.get("provider") or "")[:32]
        project = str(d.get("slug") or "")[:80]
        acct = d.get("account") if isinstance(d.get("account"), str) and get(d.get("account")) else None
        if acct is None:
            a = account_for(project, provider)
            acct = a["id"] if a else None
        at = _int(d.get("at")) or int(time.time())
        with store.tx() as c:
            cur = c.execute("INSERT OR IGNORE INTO usage_ledger(run_key,account_id,project_id,thread_id,provider,"
                            "model,tokens_in,tokens_out,at) VALUES(?,?,?,?,?,?,?,?,?)",
                            (n, acct, project, _int(d.get("thread_id")) or None, provider,
                             str(d.get("model") or "")[:80], t_in, t_out, at))
            added += cur.rowcount
    return added


def usage(account_id, window, now=None):
    """Tokens and runs the account used in the current window, plus the figures per model."""
    start, end = window_bounds(window, now)
    rows = store.query_all(
        "SELECT model, COUNT(*) runs, SUM(tokens_in) t_in, SUM(tokens_out) t_out FROM usage_ledger "
        "WHERE account_id=? AND at>=? AND at<? GROUP BY model", (account_id, start, end))
    models = [{"model": r["model"], "runs": r["runs"], "tokens_in": r["t_in"] or 0, "tokens_out": r["t_out"] or 0}
              for r in rows]
    return {"window": window, "start": start, "end": end,
            "runs": sum(m["runs"] for m in models),
            "tokens_in": sum(m["tokens_in"] for m in models),
            "tokens_out": sum(m["tokens_out"] for m in models),
            "tokens": sum(m["tokens_in"] + m["tokens_out"] for m in models), "models": models}


def _cost(models, table):
    """(amount, currency) from the operator's price table, or None when no price applies. A model without an
    entry makes the figure partial (``partial`` true) instead of guessing."""
    total, cur, partial = 0.0, None, False
    for m in models:
        p = _price_for(m["model"], table)
        if not p:
            partial = True
            continue
        if cur not in (None, p["currency"]):
            partial = True   # mixed currencies are never added together
            continue
        cur = p["currency"]
        total += m["tokens_in"] / 1e6 * p["in_per_m"] + m["tokens_out"] / 1e6 * p["out_per_m"]
    if cur is None:
        return None
    return {"amount": round(total, 4), "currency": cur, "partial": partial}


def view(account, reading=None, running=None, table=None, now=None):
    """The public picture of one account: no secret, only where it sits and how much is used.

    ``reading`` = the normalised usage-source reading for a subscription (or None), ``running`` = number of runs
    on it right now (for a local account), ``table`` = the price table (default: read it)."""
    table = prices_raw() if table is None else table
    u = usage(account["id"], account["window"], now)
    out = dict(account)
    out["usage"] = u
    out["pct"] = None
    out["state"] = "ok"
    if account["kind"] == "api_key":
        b = account["budget_tokens"]
        if b:
            out["pct"] = round(u["tokens"] / b * 100.0, 2)
            out["state"] = "over" if u["tokens"] >= b else "ok"
        else:
            out["state"] = "no_budget"
    elif account["kind"] == "subscription":
        if reading:
            out["pct"] = reading["weekly"]["pct"]
            out["plan_usage"] = {"source": reading["source"], "plan": reading.get("plan"), "at": reading["at"],
                                 "weekly": reading["weekly"], "session": reading.get("session")}
            if isinstance(reading.get("monthly"), dict):    # Copilot: left this month, in the plan's unit
                out["plan_usage"]["monthly"] = reading["monthly"]
        else:
            out["state"] = "no_source"
    else:
        out["running"] = running or 0
        mc = account["max_concurrent"]
        out["state"] = "full" if mc and (running or 0) >= mc else "ok"
    out["cost"] = _cost(u["models"], table) if table else None
    return out


def prices_raw():
    return [{"model": r["model"], "in_per_m": r["in_per_m"], "out_per_m": r["out_per_m"],
             "currency": r["currency"]} for r in store.query_all("SELECT * FROM price_table")]


def snapshot(usage_dir=None, connected=None, readers=None, running=None, now=None):
    """Everything ``GET /api/firm/accounts`` returns. Order: migrate once, count new runs, then read.

    ``readers`` = ``{kind: fn(account) -> reading | None}`` for usage sources (subscription);
    ``running`` = ``fn(account_id) -> int`` for concurrency. Both are optional and never raise into the caller."""
    migrated = migrate_legacy(connected) if connected is not None else []
    added = ingest_usage(usage_dir) if usage_dir else 0
    table = prices_raw()
    out = []
    for a in list_accounts():
        reading = None
        fn = (readers or {}).get(a["kind"])
        if fn:
            try:
                reading = fn(a)
            except Exception:
                reading = None
        n = 0
        if running:
            try:
                n = int(running(a["id"]))
            except Exception:
                n = 0
        out.append(view(a, reading, n, table, now))
    return {"accounts": out, "prices": prices(), "migrated": migrated, "ingested": added,
            "kinds": list(KINDS), "windows": list(WINDOWS)}
