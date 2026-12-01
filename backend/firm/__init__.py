"""Company core of AIWerkstatt (docs/firm-core.md, blueprint docs/firm-blueprint.md).

Standard library only, so the long-lived ``firm`` worker container can import it without
Flask or Docker. Everything here sits behind the master switch ``AIWERKSTATT_FIRM``
(default off) and one switch per area (see ``switches``):

  events    internal event bus: ``emit``, claim with a lease, ack; exactly one reader per event
  register  services announce themselves (name, title, purpose, state, last/next run, switch)
            and each one has a kill switch file ``<data>/firm/OFF-<name>``
  audit     append-only audit log as a hash chain with a verify command
  worker    ``python -m firm.worker``: schedulers (register heartbeat, event retention)
"""
