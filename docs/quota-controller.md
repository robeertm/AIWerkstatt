# Quota controller — a target curve instead of a fixed credit limit

> With the company core on (`AIWERKSTATT_FIRM` + `AIWERKSTATT_FIRM_QUOTA`) one controller per provider account replaces
> this single controller; same rules, see [quota per account](quota-accounts.md).

The controller keeps the weekly spend of a plan on a **target curve** and moves exactly one control variable: the number of
**build slots** (the active worker slots minus the slots reserved for reviewers, see [review runner](review-runner.md)). It
works with any plan: week length, window length and all limits are parameters, and the usage numbers come from an exchangeable
**source adapter**. Without a usable source it does nothing.

Contract: format `quota-controller/1`, fields are only ever added. Code: `backend/quota_controller.py` (rules, one writer),
`backend/quota_source.py` (adapters), card `frontend/src/QuotaCard.tsx`. Tests: `backend/tests/test_quota_controller.py`.

## Modes

| Mode | Effect |
| --- | --- |
| `off` | Nothing is measured or switched. Slots are set by hand (the slot switch of the overview). |
| `observe` (default) | Measures every minute and logs what it **would** do (`observed_only`), switches nothing. It follows its own imaginary slot count, so the log develops like the real thing. |
| `on` | Switches the build slots through the one write path of the slot switch (`pool_slots.set_active`, author `quota-controller`). Running orders are never aborted: a smaller number only decides what may start. |

Where: the setting file `<data>/quota-controller.json` (written only by `POST /api/quota`, admins; every change is one line
in `quota-controller.jsonl` with the author and a reason). Default without a file: environment `QUOTA_CONTROLLER`
(`off|observe|on`), else `observe`. A broken file never arms the controller (it falls back to the default).

**Emergency switch:** an empty file `<data>/quota-controller-OFF` forces mode `off`, whatever is set (`mode_source: kill_file`).

## Usage source (adapter)

A source returns one reading: weekly percent and reset time, optionally a short window (hours) with its percent and reset, and
the time the **source** measured. `ADAPTERS` in `quota_source.py`:

| Adapter | Reads | Notes |
| --- | --- | --- |
| `file` | a JSON file named by `AIWERKSTATT_QUOTA_USAGE_FILE` | any script can write it: `{"at": <unix or ISO>, "plan": "...", "weekly": {"pct": 42, "resets_at": ...}, "session": {"pct": 10, "resets_at": ...}}`; `session` only if the plan has hourly limits; missing `at` = file time |
| `planlimit` | the plan windows the unmodified Claude CLI reported during the latest runs (`rate_limit_event`, see docs/security.md, "Provider sign-in") | per provider account (setting `account`), else the provider-wide reading or the only account that reported; nothing before the first run on a subscription, nothing for API keys; `source_user` is ignored |
| your own | `quota_source.register(name, fn)` | `fn(now, setting) -> reading or None` |

The setting `source` chooses: `auto` (file if the environment names one, else the CLI's plan reading if there is one, else none), `file`,
`planlimit`, `none`. A reading older than `max_age_s` (30 min) or out of range is "unreadable": nothing is switched.

## Rules

- **Week.** The target rises linearly from the start of the week (`reset - week_h`) to `target_pct` (90 %) at
  `reset - before_reset_h` (12 h), then linearly to 100 % at the reset. The reset time comes from the source; if it is missing,
  the last known one plus the week length is used (`reset_source: carried`).
- **Short window** (only when the source reports one, e.g. a smaller plan): from `100 - window_margin_pct` (85 %) the build
  slots drop to the minimum. A window that runs faster than its own target (linear to 85 % at its end) + dead band counts as
  "ahead of plan".
- **Dead band and damping.** Dead band +-`deadband_pct` (3 points) around the curve. Ahead of plan: **one** slot less, but only on
  a fresh measurement of the source and `less_hold_min` (5 min) after the last switch. Behind plan: **one** slot more, at most
  every `more_hold_min` (5 min). A slot count never jumps by more than one, except for the emergency brake.
- **Priority reserve.** An urgent order (queue priority "urgent") that has waited longer than `urgent_wait_s` while every build
  slot is busy gets one extra slot, up to the maximum. Never while the week is ahead of plan: then the next slot that frees up
  goes to the urgent order (`urgent_before_plan`), and the reserve slot goes back as soon as nothing urgent waits.
- **Emergency brake.** Week at or above `emergency_pct` (95 %) -> minimum at once.
- **Hand limit.** If a person switches the slots after the controller's last switch (or the last mode change), that number is
  the upper limit until the mode is set again (`slots.hand_cap`). The controller never regulates against the operator.
- **Estimate between whole percents.** A source that reports whole percents jumps by 1; between two jumps the controller
  estimates (last jump + measured pace, never above the next whole percent). The estimate steers the gap but is **always
  labelled**: `week.estimated`, `week.raw_pct`. A source with decimals is never estimated.
- **Quiet.** No notification in normal operation; the state and the log are the interface.
- **Minimum.** `min_build` (1) and at least one build slot while reviewer slots exist. `max_build` (default: every slot).

## Parameters (all optional, `param` in `POST /api/quota`)

`target_pct` 50-100 · `before_reset_h` 0-72 · `week_h` 24-744 · `window_h` 1-24 · `deadband_pct` 0.5-20 ·
`window_margin_pct` 0-50 · `emergency_pct` 50-100 · `more_hold_min` 0-120 · `less_hold_min` 0-60 · `min_build` 0-9 ·
`max_build` 0-9 or null (= all) · `urgent_wait_s` 0-3600 · `max_age_s` 300-7200.

## Interface

`GET /api/quota` (admins) — format `quota-controller/1`:

```json
{"format": "quota-controller/1", "stamp": 1795964000, "mode": "observe", "mode_source": "default|env|setting|kill_file",
 "state": "on_plan|behind_plan|ahead_of_plan|window_guard|emergency_brake|unreadable|no_source|unlimited|off|unknown",
 "sentence": "6 points ahead of plan, the controller holds the slots.", "readable": true, "short_window": false,
 "source": "auto", "source_in_use": "file", "plan": "Pro", "param": {"target_pct": 90.0},
 "week": {"actual_pct": 63.0, "target_pct": 57.0, "gap_pct": 6.0, "reset": "<iso>", "goal": "<iso>", "goal_pct": 90.0,
          "pace_actual": 0.5, "pace_target": 0.577, "forecast_goal_pct": 80.0, "forecast_reset_pct": 88.0,
          "raw_pct": 63.0, "estimated": false, "reset_source": "source"},
 "measurement": {"measured": "<iso>", "age_s": 42, "calculated": "<iso>", "calculated_age_s": 8},
 "window": null,
 "slots": {"build_active": 4, "build_target": 4, "build_min": 1, "build_max": 5, "busy": 4, "review_reserved": 0,
           "hand_cap": null, "reserve": 0, "urgent_waiting": 0, "urgent_before_plan": 0, "switched": false},
 "curve": {"start_ts": 0, "goal_ts": 0, "reset_ts": 0, "target_pct": 90.0, "now_ts": 0,
           "target": [{"ts": 0, "pct": 0.0}], "actual": [{"ts": 0, "pct": 0.0}], "forecast": []},
 "events": [{"at": "<iso>", "kind": "switch|setting", "before": 5, "after": 4, "observed_only": true, "reason": "..."}],
 "next_round": "<iso>"}
```

The target curve, estimate and gap are recomputed on every call, never only at the last round. `measurement` is honest about
age: `age_s` is how old the source's number is, `calculated_age_s` how long ago the controller last ran.

`POST /api/quota` (admins) — body `{"mode": "off|observe|on", "param": {...}, "source": "...", "source_user": "...",
"reason": "..."}`; any key may be left out; 400 with a message on bad input; answers with the new view.

## Files in the data folder

`quota-controller.json` (setting) · `quota-controller-state.json` (last round, including the hand limit) ·
`quota-controller.jsonl` (switches and setting changes, tail of 400) · `quota-controller-history.jsonl` (one point every
10 minutes, 14 days; the chart and the measured pace read it).

## Tests

`backend/tests/test_quota_controller.py`: curve shape and other plan lengths, estimate, pace, rules (dead band, damping, reserve,
emergency, window, hand limit, reviewer slots, unreadable), setting and kill file, adapters (file, account, custom), API, and a
**simulated week** (one controller round every 2 simulated minutes against a plant that would overshoot without it) with
disturbances: source outage, stale source, missing reset time, a person switching the slots, urgent orders, a plan with a short
window, reviewer slots, observe and off.

## Not mirrored from the private control plane

Per-model limits (the usage endpoint behind the account adapter reports no per-model numbers), fine steps with "big pause" and
the night pause (they stop agents and depend on the private plan chain and its exceptions), start lock for plan orders (the
slot count itself caps what starts here), token-cost model and the plan chain's model choice. See the
[parity inventory](parity-inventory.md).
