"""Web wiring of the setup wizard, the switch page and the demo company (company entry E1, docs/firm-setup.md).

``install(app, connected)`` adds the routes. They live under ``/api/setup`` and, unlike the ``/api/firm`` routes, they do NOT
answer 404 while the master switch is off: switching the company on is what they are for. They are for signed-in admins
only (a service token never reaches them; the role table in ``firm/access.py`` has a line for each), and nothing changes
for an instance that never calls them: ``GET /api/me`` carries no ``setup`` entry until the company is on or an admin
has used the wizard.

  GET    /api/setup                state, mode in force, safe defaults, mode cards, the accounts the wizard may budget
  POST   /api/setup/apply          finish the wizard (fresh confirmation ``settings``)
  POST   /api/setup/skip           leave the wizard, change nothing
  GET    /api/setup/switches       master switch and every area with the source of its value
  PUT    /api/setup/switches/<key> one area on or off (``settings``); the master switch is ``master`` (``settings``)
  POST   /api/setup/emergency-stop master switch off now (no confirmation: it must work in a second)
  POST   /api/setup/demo           seed the demo company; DELETE removes it
"""
from flask import jsonify, request

from firm import setup, switches

ROUTES = ("setup_get", "setup_apply", "setup_skip", "setup_switches_get", "setup_switch_set",
          "setup_emergency_stop", "setup_demo_on", "setup_demo_off")


def install(app, admin_required, current_user, connected):
    """``connected()`` = the provider lookup of ``accounts.migrate_legacy`` (the web app reads it from its secret store)."""

    def admin_session(fn):
        from functools import wraps

        @wraps(fn)
        def wrap(*a, **k):
            u = current_user()
            if u and u.get("api"):
                return jsonify(error="Admins only."), 403
            return fn(*a, **k)
        return admin_required(wrap)

    def by():
        return current_user()["name"]

    def body():
        d = request.get_json(silent=True)
        return d if isinstance(d, dict) else None

    def call(fn):
        try:
            return fn()
        except (setup.Invalid, setup.Conflict) as e:
            return jsonify(error=str(e)), e.status

    def accounts_for_budget():
        if not switches.enabled("accounts"):
            return []
        try:
            from firm import accounts
            accounts.migrate_legacy(connected())
            return [{"id": a["id"], "name": a.get("name"), "provider": a.get("provider"), "kind": a.get("kind"),
                     "budget_tokens": a.get("budget_tokens"), "window": a.get("window")}
                    for a in accounts.list_accounts()]
        except Exception:                      # noqa: BLE001 - the wizard works without the budget step
            return []

    @app.get("/api/setup")
    @admin_session
    def setup_get():
        out = setup.status()
        out.update(cards=setup.mode_cards(), defaults=setup.defaults_check(), accounts=accounts_for_budget(),
                   journal=setup.read()["journal"][-10:])
        return jsonify(out)

    @app.post("/api/setup/apply")
    @admin_session
    def setup_apply():
        d = body()
        if d is None:
            return jsonify(error="Expected a JSON object."), 400
        return call(lambda: jsonify(setup.apply(d, by(), connected=connected())))

    @app.post("/api/setup/skip")
    @admin_session
    def setup_skip():
        return jsonify(setup.skip(by()))

    @app.get("/api/setup/switches")
    @admin_session
    def setup_switches_get():
        return jsonify(setup.switch_rows())

    @app.put("/api/setup/switches/<key>")
    @admin_session
    def setup_switch_set(key):
        d = body()
        if d is None or not isinstance(d.get("on"), bool):
            return jsonify(error="Send {\"on\": true} or {\"on\": false}."), 400
        if key == "master":
            return call(lambda: jsonify(setup.set_master(d["on"], by())))
        return call(lambda: jsonify(setup.set_area(key, d["on"], by())))

    @app.post("/api/setup/emergency-stop")
    @admin_session
    def setup_emergency_stop():
        return jsonify(setup.emergency_stop(by()))

    @app.post("/api/setup/demo")
    @admin_session
    def setup_demo_on():
        d = body() or {}
        def go():
            made = setup.demo_on(by(), lang=d.get("lang"))
            return jsonify(made=made is not None, status=setup.status())
        return call(go)

    @app.delete("/api/setup/demo")
    @admin_session
    def setup_demo_off():
        return call(lambda: jsonify(dict(setup.demo_off(by()), status=setup.status())))

    return set(ROUTES)
