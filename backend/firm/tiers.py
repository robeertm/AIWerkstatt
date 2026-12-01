"""Tier policy of the company core (docs/quota-accounts.md, blueprint 4.2, plan entry Q2).

A task falls into one of five classes - trivial, light, standard, hard, critical - and the policy says which
model and effort each class gets, per provider. The defaults come from auto mode's ladder (``automode.
default_policy``: strongest to weakest model of the provider's list); the table ``tier_policy`` only stores what an
admin changed. A class without a row therefore follows the provider's list when it changes, and removing a row
returns that class to the default.

Auto mode reads the policy for every task (``automode.policy_fn``); the Chief (plan entry C1) will use ``pick``.
A per-task choice of model and effort by the requester always wins over the policy.

Standard library only. Validation of model ids and efforts is done against the lists the caller passes (the
provider registry lives in the web app), so this module never imports a provider. Behind ``AIWERKSTATT_FIRM`` and
the area ``tiers``.
"""
import re

from . import store, switches

CLASSES = ("trivial", "light", "standard", "hard", "critical")
_PROVIDER = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
MODEL_MAX = 80


class TierError(ValueError):
    """A request the user can fix; the message is safe to show."""


def enabled():
    return switches.enabled("tiers")


def overrides(provider=None):
    """``{provider: {class: {"model", "effort", "updated", "by"}}}`` (one provider when given)."""
    if provider is None:
        rows = store.query_all("SELECT * FROM tier_policy ORDER BY provider, class")
    else:
        rows = store.query_all("SELECT * FROM tier_policy WHERE provider=? ORDER BY class", (provider,))
    out = {}
    for r in rows:
        out.setdefault(r["provider"], {})[r["class"]] = {"model": r["model"], "effort": r["effort"],
                                                        "updated": r["updated"], "by": r["updated_by"]}
    return out


def effective(defaults, rows, models=None, efforts=None):
    """Pure: the policy one provider runs on. ``defaults`` = ``{class: (model, effort)}`` from auto mode, ``rows`` =
    the stored overrides of that provider. A stored row whose model or effort is no longer offered by the provider
    (``models``/``efforts`` given) falls back to the default instead of starting a run with a model that is gone.
    -> ``[{"class", "model", "effort", "source": default|policy, "default_model", "default_effort"}]`` in class order."""
    out = []
    for c in CLASSES:
        dm, de = (defaults or {}).get(c) or ("", "")
        row = (rows or {}).get(c)
        usable = bool(row) and (models is None or row["model"] in models) and \
            (not efforts or row["effort"] in efforts)
        if usable:
            out.append({"class": c, "model": row["model"], "effort": row["effort"], "source": "policy",
                        "default_model": dm, "default_effort": de})
        else:
            out.append({"class": c, "model": dm, "effort": de, "source": "default", "default_model": dm,
                        "default_effort": de})
    return out


def pick(provider, cls, defaults, models=None, efforts=None):
    """(model, effort, source) for one class of one provider. Unknown class -> ``standard``."""
    cls = cls if cls in CLASSES else "standard"
    rows = overrides(provider).get(provider, {}) if enabled() else {}
    for r in effective(defaults, rows, models, efforts):
        if r["class"] == cls:
            return r["model"], r["effort"], r["source"]
    return "", "", "default"


def set_rule(provider, cls, model, effort, models, efforts, actor="system"):
    """Store one rule. ``models``/``efforts`` = what the provider offers (the caller's registry)."""
    if not isinstance(provider, str) or not _PROVIDER.match(provider):
        raise TierError("unknown provider")
    if cls not in CLASSES:
        raise TierError("class must be one of: %s" % ", ".join(CLASSES))
    if not isinstance(model, str) or not model or len(model) > MODEL_MAX or model not in (models or ()):
        raise TierError("this provider does not offer that model")
    effort = effort if isinstance(effort, str) else ""
    if efforts and effort not in efforts:
        raise TierError("effort must be one of: %s" % ", ".join(efforts))
    if not efforts:
        effort = ""        # a provider without effort steps takes none
    with store.tx() as c:
        c.execute("INSERT OR REPLACE INTO tier_policy(provider,class,model,effort,updated,updated_by) VALUES(?,?,?,?,?,?)",
                  (provider, cls, model, effort, store.iso(), _who(actor)))
    _audit(actor, "tier.set", "%s/%s" % (provider, cls), "%s %s" % (model, effort or "-"))


def reset_rule(provider, cls, actor="system"):
    """Remove one rule: the class follows the default again. Removing a missing rule changes nothing."""
    if not isinstance(provider, str) or not _PROVIDER.match(provider) or cls not in CLASSES:
        raise TierError("unknown provider or class")
    with store.tx() as c:
        n = c.execute("DELETE FROM tier_policy WHERE provider=? AND class=?", (provider, cls)).rowcount
    if n:
        _audit(actor, "tier.reset", "%s/%s" % (provider, cls))
    return bool(n)


def _who(actor):
    return re.sub(r"[^A-Za-z0-9_.:@/-]", "_", str(actor or ""))[:64].lstrip("_.:@/-") or "user"


def _audit(actor, action, target, detail=""):
    try:
        from . import audit
        audit.append(_who(actor), action, target, detail)
    except Exception:
        pass   # the audit area may be switched off; a policy change never fails because of that
