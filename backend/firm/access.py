"""One table for who may call which route (company entry S1, docs/sign-in-security.md).

``RULES`` maps every Flask endpoint of the web app to one line: the lowest role that may call it, the kind of call and,
for critical writes, the purpose of the fresh confirmation it needs. ``decide()`` is the single function the web app
asks before every request (``app._access_gate``). ``tests/test_access_matrix.py`` walks ``app.url_map`` and fails when
an endpoint has no line, when a line names an endpoint that is gone, or when a role gets further than its line allows.

Roles, lowest first: ``guest`` (read only, no file contents, knowledge or live feed), ``member``, ``admin``.
Kinds: ``public`` (no sign-in), ``self`` (own account and session, every signed-in role), ``read``, ``write``.

Service tokens are not decided here: their profile lists in ``app.API_ENDPOINTS`` already admit exactly their routes,
and a token outside its list is no user at all. The route decorators stay as a second wall.
"""
import collections

from . import switches

RANK = {"guest": 0, "member": 1, "admin": 2}

Rule = collections.namedtuple("Rule", "role kind confirm area")
Rule.__new__.__defaults__ = (None, None)

# purposes of the fresh confirmation
PURPOSES = ("release", "settings", "users", "providers", "secrets", "update", "project.delete", "account",
            "factors", "plan.approve", "chief.mode", "chief.proposal", "issue.post", "machine.add",
            "machine.pair", "knowledge.restore", "data")


def _r(role, kind, confirm=None, area=None):
    if confirm is not None and confirm not in PURPOSES:
        raise ValueError("unknown confirmation purpose %r" % confirm)
    return Rule(role, kind, confirm, area)


PUBLIC = _r(None, "public")
SELF = _r("guest", "self")
GUEST_READ = _r("guest", "read")
MEMBER_READ = _r("member", "read")
MEMBER_WRITE = _r("member", "write")
ADMIN_READ = _r("admin", "read")
ADMIN_WRITE = _r("admin", "write")

RULES = {
    # ---- public: no sign-in
    "health": PUBLIC, "me": PUBLIC, "login": PUBLIC, "logout": PUBLIC, "index": PUBLIC, "static_proxy": PUBLIC,
    "login_second": _r(None, "public", area="security"),

    # ---- own account and session (every signed-in role, guests included)
    "change_pin": _r("guest", "self", "account"),   # A1: a hijacked session must not set a new PIN (first factor)
    "thread_seen": SELF,                       # own read marker
    "me_factors": _r("guest", "self", area="security"),
    "totp_begin": _r("guest", "self", area="security"),
    "totp_finish": _r("guest", "self", area="security"),
    "totp_remove": _r("guest", "self", "factors", "security"),
    "passkey_begin": _r("guest", "self", area="security"),
    "passkey_finish": _r("guest", "self", area="security"),
    "passkey_remove": _r("guest", "self", "factors", "security"),
    "recovery_new": _r("guest", "self", "factors", "security"),
    "password_set": _r("guest", "self", "account", "security"),
    "password_clear": _r("guest", "self", "account", "security"),
    "confirm_begin": _r("guest", "self", area="security"),
    "confirm_finish": _r("guest", "self", area="security"),

    # ---- reading, guests included (no file contents, knowledge or live feed)
    "projects_list": GUEST_READ, "project_detail": GUEST_READ, "thread_get": GUEST_READ,
    "project_activity": GUEST_READ,            # status strip: state + first line of the newest message
    "providers_list": GUEST_READ, "usage": GUEST_READ, "model_usage": GUEST_READ, "limit": GUEST_READ,
    "update_check": GUEST_READ, "github_status": GUEST_READ, "planlimit_status": GUEST_READ,
    "app_wish_list": GUEST_READ, "app_wish_get": GUEST_READ,

    # ---- reading, members and up (content guests never see)
    "project_files": MEMBER_READ, "project_file_raw": MEMBER_READ, "publish_export": MEMBER_READ,
    "project_vault": MEMBER_READ,              # knowledge base
    "thread_live": MEMBER_READ,                # live feed of a run

    # ---- writing, members and up
    "projects_create": MEMBER_WRITE, "project_settings": MEMBER_WRITE,
    # import of existing projects: a repository by URL is a project like a new one; reading the mounted folders and
    # the editor storage, and copying from them, is a host-side act of an admin
    "import_repo": MEMBER_WRITE, "import_sources": MEMBER_READ,
    "import_scan": ADMIN_READ, "import_workspaces": ADMIN_READ, "import_folders": ADMIN_WRITE,
    "project_delete": _r("member", "write", "project.delete"),
    "thread_create": MEMBER_WRITE, "thread_comment": MEMBER_WRITE, "thread_compact": MEMBER_WRITE,
    "thread_stop": MEMBER_WRITE,
    "app_wish_create": MEMBER_WRITE,
    "publish_scan": MEMBER_WRITE,
    "publish_go": _r("member", "write", "release"),
    "release_go": _r("member", "write", "release"),

    # ---- admins
    "users_list": ADMIN_READ,
    "users_add": _r("admin", "write", "users"),
    "users_remove": _r("admin", "write", "users"),
    "user_role_set": _r("admin", "write", "users", "security"),
    "user_factors_reset": _r("admin", "write", "users", "security"),
    "providers_connect": _r("admin", "write", "providers"),
    "providers_replace": _r("admin", "write", "providers"),     # swap a key after a test call with the new one
    "providers_disconnect": _r("admin", "write", "providers"),
    # guided sign-in: the fresh confirmation is asked once when it starts; the flow then belongs to that admin
    "providers_signin_start": _r("admin", "write", "providers"),
    "providers_signin_get": ADMIN_READ,
    "providers_signin_code": ADMIN_WRITE,
    "providers_signin_cancel": ADMIN_WRITE,
    "providers_check": ADMIN_WRITE,            # format check only, stores nothing
    "providers_probe": ADMIN_WRITE,            # one tiny test call with the stored credential
    "copilot_settings_put": _r("admin", "write", "settings"),   # company host + allowed model ids of the Copilot provider
    "github_connect": _r("admin", "write", "secrets"),
    "github_disconnect": _r("admin", "write", "secrets"),
    "app_wish_pending": ADMIN_READ, "app_wish_image": ADMIN_READ,
    "app_wish_release": ADMIN_WRITE, "app_wish_resolve": ADMIN_WRITE,
    "thread_review": ADMIN_WRITE,
    "thread_stop_coordinator": ADMIN_WRITE,    # the coordinator token's stop; signed in only admins
    "thread_peer_note": ADMIN_WRITE,           # peer tokens only; the route refuses every signed-in user
    "pool": ADMIN_READ, "pool_slots_get": ADMIN_READ, "quota_get": ADMIN_READ,
    "queue_priority_set": ADMIN_WRITE,
    "pool_slots_set": _r("admin", "write", "settings"),
    "quota_set": _r("admin", "write", "settings"),
    # export/import of projects, tasks and settings (docs/data-transfer.md): the file holds the whole history
    "data_export": _r("admin", "write", "data"), "data_download": ADMIN_READ,
    "data_upload": ADMIN_WRITE, "data_restore": _r("admin", "write", "data"),
    "update_install": _r("admin", "write", "update"),
    "update_cancel": ADMIN_WRITE, "update_status": ADMIN_READ,
    # one-click container update (night update, hold, way back, set up the updater): going back to a version and
    # adding the sidecar change what runs, like an install; the night/hold switches are plain settings
    "update_settings_get": ADMIN_READ,
    "update_settings_put": _r("admin", "write", "settings"),
    "update_rollback": _r("admin", "write", "update"),
    "update_setup_updater": _r("admin", "write", "update"),
    "review_status": ADMIN_READ, "review_flow_view": ADMIN_READ, "review_jobs_list": ADMIN_READ,
    "review_job_get": ADMIN_READ, "review_step_log": ADMIN_READ,
    "review_mode": _r("admin", "write", "settings"),
    "review_handover": ADMIN_WRITE, "review_finding": ADMIN_WRITE, "review_cancel": ADMIN_WRITE,
    "firm_register_list": _r("admin", "read", area="register"),
    "firm_events_list": _r("admin", "read", area="events"),
    "firm_audit_verify": _r("admin", "read", area="audit"),
    "security_settings_get": _r("admin", "read", area="security"),
    "security_settings_set": _r("admin", "write", "settings", "security"),
    # your own machines (docs/remote-machines.md): not a company area, they work in every installation. Removing access
    # needs no confirmation (it never adds power); adding a machine, a new pairing code and grants do.
    "machines_list": ADMIN_READ, "machine_get": ADMIN_READ, "machine_audit_get": ADMIN_READ,
    "machine_removal": ADMIN_READ,
    "machines_create": _r("admin", "write", "machine.add"),
    "machine_pairing": _r("admin", "write", "machine.pair"),
    "machine_update": _r("admin", "write", "settings"),
    "machine_grants_set": _r("admin", "write", "settings"),
    "machine_revoke": ADMIN_WRITE, "machine_reply": ADMIN_WRITE, "machine_check": ADMIN_WRITE,
    "machines_choices": MEMBER_READ,
    # called without a session (setup file on the machine, agent runs with a run token); signed-in people are refused
    # by the routes, the admin line keeps guests and members out before that
    "machine_setup_file": ADMIN_READ, "machine_pair_report": ADMIN_WRITE, "machine_run": ADMIN_WRITE,
}


def _firm(area, reads=(), writes=(), member_reads=(), confirm=None):
    """Lines for company routes: signed in only admins unless listed as member reads (tokens keep their own lists)."""
    out = {}
    for ep in member_reads:
        out[ep] = _r("guest", "read", area=area)
    for ep in reads:
        out[ep] = _r("admin", "read", area=area)
    for ep in writes:
        out[ep] = _r("admin", "write", (confirm or {}).get(ep), area)
    return out


# Company routes of the later entries (docs/firm-*.md). Routes that bring their own fresh confirmation (kill switch
# and department switch with the own PIN, release train approval with its confirm token) get no second one here.
RULES.update(_firm("*", member_reads=("firm_view_get", "firm_related_get"), writes=("firm_related_put",),
                   confirm={"firm_related_put": "settings"}))
RULES.update(_firm("register", writes=("firm_service_off", "firm_service_on")))
RULES.update(_firm("flow", member_reads=("firm_flow_get", "firm_capacity_get"),
                   writes=("firm_department_off", "firm_department_on")))
RULES.update(_firm("reports", reads=("firm_reports_list", "firm_report_get"),
                   writes=("firm_report_run", "firm_report_item")))
RULES.update(_firm("notify", reads=("firm_notify_get",),
                   writes=("firm_notify_put", "firm_notify_secret_put", "firm_notify_secret_delete", "firm_notify_test"),
                   confirm={"firm_notify_put": "settings", "firm_notify_secret_put": "secrets",
                            "firm_notify_secret_delete": "secrets"}))
RULES.update(_firm("accounts", reads=("firm_accounts_list",),
                   writes=("firm_accounts_create", "firm_accounts_update", "firm_accounts_delete",
                           "firm_accounts_secret_put", "firm_accounts_secret_delete", "firm_project_account",
                           "firm_prices_put", "firm_prices_delete"),
                   confirm={"firm_accounts_create": "providers", "firm_accounts_update": "providers",
                            "firm_accounts_delete": "providers", "firm_accounts_secret_put": "secrets",
                            "firm_accounts_secret_delete": "secrets", "firm_project_account": "settings",
                            "firm_prices_put": "settings", "firm_prices_delete": "settings"}))
RULES.update(_firm("plans", reads=("firm_plans_list", "firm_plan_get", "firm_plan_schedule", "firm_plan_diff", "firm_plans_settings_get"),
                   writes=("firm_plans_validate", "firm_plan_draft", "firm_plan_delete", "firm_plan_approve",
                           "firm_plan_withdraw", "firm_plan_pause", "firm_plan_resume", "firm_plan_priority",
                           "firm_plan_entry", "firm_plans_settings_set"),
                   confirm={"firm_plan_approve": "plan.approve", "firm_plans_settings_set": "settings"}))
RULES.update(_firm("update_watch", reads=("firm_update_watch_get", "firm_update_watch_run"),
                   writes=("firm_update_watch_item", "firm_update_watch_check", "firm_update_watch_project_add",
                           "firm_update_watch_project_remove", "firm_update_watch_registry_put",
                           "firm_update_watch_registry_delete", "firm_update_watch_apply_now",
                           "firm_update_watch_hold", "firm_update_watch_skip"),
                   confirm={"firm_update_watch_item": "settings", "firm_update_watch_project_add": "settings",
                            "firm_update_watch_apply_now": "update", "firm_update_watch_hold": "settings",
                            "firm_update_watch_skip": "settings",
                            "firm_update_watch_project_remove": "settings",
                            "firm_update_watch_registry_put": "secrets",
                            "firm_update_watch_registry_delete": "secrets"}))
RULES.update(_firm("book", reads=("firm_decisions_list", "firm_decision_get", "firm_requests_list", "firm_request_get",
                                  "firm_proposals_list"),
                   writes=("firm_decision_set", "firm_request_create", "firm_request_status", "firm_proposal_decide",
                           "firm_proposal_create")))   # proposal_create: coordinator token only, the route refuses people
RULES.update(_firm("quota", reads=("firm_quota_list",), writes=("firm_quota_set",),
                   confirm={"firm_quota_set": "settings"}))
RULES.update(_firm("tiers", reads=("firm_tiers_list",), writes=("firm_tiers_set", "firm_tiers_reset"),
                   confirm={"firm_tiers_set": "settings", "firm_tiers_reset": "settings"}))
RULES.update(_firm("trains", reads=("firm_repos_list", "firm_trains_list", "firm_train_get", "firm_train_log",
                                     "firm_releases_get"),
                   writes=("firm_repo_save", "firm_repo_delete", "firm_train_start", "firm_train_cancel",
                           "firm_train_confirm", "firm_train_approve", "firm_repo_refresh"),
                   confirm={"firm_repo_save": "settings", "firm_repo_delete": "settings",
                            "firm_train_start": "release",
                            # A1: approving a waiting train tags a release, so the approval itself needs a factor too
                            "firm_train_confirm": "release"}))
RULES.update(_firm("issues", reads=("firm_issues_get", "firm_issue_case_get", "firm_issue_reporters_list",
                                    "firm_issue_ledger_list"),
                   writes=("firm_issue_repo_save", "firm_issue_repo_delete", "firm_issue_token_put",
                           "firm_issue_token_delete", "firm_issue_reporter_set", "firm_issue_policy_set",
                           "firm_issue_case_stage", "firm_issue_case_task", "firm_issue_draft_create",
                           "firm_issue_draft_decide", "firm_issue_repo_poll", "firm_issue_case_analyse",
                           "firm_issue_case_fix", "firm_issue_case_proof"),
                   confirm={"firm_issue_token_put": "secrets", "firm_issue_token_delete": "secrets",
                            "firm_issue_reporter_set": "settings", "firm_issue_policy_set": "settings",
                            "firm_issue_repo_save": "settings", "firm_issue_repo_delete": "settings",
                            "firm_issue_draft_decide": "issue.post"}))
# knowledge store (docs/knowledge-store.md): members read, admins write, guests have no access to knowledge at all
RULES.update({ep: _r("member", "read", area="knowledge")
              for ep in ("firm_knowledge_list", "firm_knowledge_search", "firm_knowledge_get",
                         "firm_knowledge_revisions", "firm_knowledge_export", "firm_knowledge_index")})
RULES.update(_firm("knowledge", writes=("firm_knowledge_save", "firm_knowledge_delete", "firm_knowledge_restore",
                                        "firm_knowledge_import", "firm_knowledge_adopt", "firm_knowledge_rebuild"),
                                confirm={"firm_knowledge_restore": "knowledge.restore"}))

# Chief runtime (docs/chief-runtime.md): admins read and decide, the mode switch needs a fresh confirmation. The token
# routes (status, act, propose, ask, book, knowledge) belong to the chief token; the routes refuse signed-in people.
RULES.update(_firm("chief", reads=("chief_get", "chief_status", "chief_knowledge_search", "chief_knowledge_show",
                                   "chief_tiers"),
                   writes=("chief_mode_set", "chief_proposal_decide", "chief_question_answer", "chief_message",
                           "chief_act", "chief_propose", "chief_ask", "chief_book_propose", "chief_handover",
                           "chief_issue_draft", "chief_accept"),
                   confirm={"chief_mode_set": "chief.mode"}))

# Chat with the Chief (docs/chief-chat.md): members and admins read; admins write; members write while the setting
# chat_member_write is on (the route checks it); guests have no chat. The Chief token's reply and say belong to the token.
RULES.update({ep: _r("member", "read", area="chief") for ep in ("chat_get", "chat_attachment", "chat_work")})
RULES["chat_read"] = _r("member", "self", area="chief")
RULES.update({ep: _r("member", "write", area="chief") for ep in ("chat_post", "chat_question_answer")})
RULES.update(_firm("chief", writes=("chat_proposal_approve", "chat_settings_set", "chat_model_set", "chief_reply",
                                    "chief_say"),
                   confirm={"chat_proposal_approve": "chief.proposal", "chat_settings_set": "settings",
                            "chat_model_set": "settings"}))

# Setup wizard, switch page, demo company (docs/firm-setup.md): admins only and, unlike the /api/firm routes, reachable
# while the master switch is off (they are what switches it on). Finishing the wizard and every switch change need a
# fresh confirmation; the emergency stop does not (it must work in a second and only ever switches the company off).
RULES.update({"setup_get": ADMIN_READ, "setup_switches_get": ADMIN_READ,
              "setup_apply": _r("admin", "write", "settings"), "setup_switch_set": _r("admin", "write", "settings"),
              "setup_skip": ADMIN_WRITE, "setup_emergency_stop": ADMIN_WRITE,
              "setup_demo_on": ADMIN_WRITE, "setup_demo_off": ADMIN_WRITE})

SAFE_METHODS = ("GET", "HEAD", "OPTIONS")

# Adding a factor when the user already has one needs a fresh confirmation with an existing factor (security review
# A1): otherwise a hijacked session enrols the attacker's own authenticator and keeps the account. The first factor
# needs none (there is nothing to confirm with yet). ``security_api.gate`` applies this; the table cannot express it.
FACTOR_ENROL = ("totp_finish", "passkey_finish")

Decision = collections.namedtuple("Decision", "status body confirm")
Decision.__new__.__defaults__ = (None,)


def rule(endpoint):
    return RULES.get(endpoint)


def is_write(rule_, method):
    return rule_.kind == "write" or (rule_.kind != "self" and method.upper() not in SAFE_METHODS)


def decide(endpoint, method, user, security_on=None, must_enroll=False):
    """What happens with this request before its route runs.

    Returns None (go on) or a Decision(status, body, confirm). ``confirm`` is the purpose when the route needs a
    fresh confirmation (status None then: the caller checks the token). ``user`` is the signed-in user dict or None;
    service-token users (``api``) and anonymous callers are left to the route (its own 401 / 404).
    """
    r = RULES.get(endpoint)
    if endpoint is None:
        return None                                  # unknown URL: Flask answers 404
    if r is None:
        # fail closed: a route without a line is for admins only
        r = ADMIN_WRITE
    if r.area and not switches.enabled(None if r.area == "*" else r.area):
        return None                                  # the route itself answers 404 while its area is off ("*" = master)
    if r.kind == "public" or not user or user.get("api"):
        return None
    role = user.get("role") if user.get("role") in RANK else "guest"
    if security_on is None:
        security_on = switches.enabled("security")
    if role == "guest" and is_write(r, method):
        return Decision(403, {"error": "Guests can only read.", "guest": True})
    if RANK[role] < RANK[r.role]:
        return Decision(403, {"error": "Admins only." if r.role == "admin" else "Not allowed for guests.",
                              "role_required": r.role})
    if security_on and must_enroll and r.kind != "self":
        return Decision(403, {"error": "Add a second factor first (passkey or authenticator app).",
                              "must_enroll": True})
    if security_on and r.confirm and method.upper() not in SAFE_METHODS:
        return Decision(None, None, r.confirm)
    return None
