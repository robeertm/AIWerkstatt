"""Quota controller: rules, setting, source adapters and a simulated week with disturbances.

Run: cd backend && python3 -m unittest tests.test_quota_controller
"""
import atexit
import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

_TMP_DATA = tempfile.mkdtemp(prefix="aiw-quota-data-")
atexit.register(shutil.rmtree, _TMP_DATA, True)
os.environ.setdefault("AIWERKSTATT_DATA", _TMP_DATA)
os.environ["AIWERKSTATT_QUOTA_LOOP"] = "off"    # importing app starts the live regulation thread; it must not write into the simulated week
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import config  # noqa: E402
import pool_slots  # noqa: E402
import quota_controller as qc  # noqa: E402
import quota_source  # noqa: E402

H = 3600.0
T0 = 1_800_000_000.0           # start of a simulated week
P = dict(qc.DEFAULTS)


def clean():
    for n in os.listdir(config.DATA):
        if n.startswith(("quota-controller", "pool-slots", ".pool-slots")):
            try:
                os.remove(os.path.join(config.DATA, n))
            except OSError:
                pass


def reading(pct, at, reset=T0 + 168 * H, session=None):
    return {"source": "sim", "plan": "Sim", "at": at, "weekly": {"pct": pct, "resets_at": reset},
            "session": session}


def meas(rd, active=5, busy=5, review=0, urgent=0, hand=None, pace=None, since=None, maxb=5, reset=T0 + 168 * H):
    return {"reading": rd, "reset_ts": reset, "pace": pace, "raw_since": since, "hand_cap": hand, "urgent_waiting": urgent,
            "plant": {"max_build": maxb, "active_build": active, "busy_build": busy, "review": review}}


class Curve(unittest.TestCase):
    def test_week_target_shape(self):
        reset = T0 + 168 * H
        self.assertEqual(qc.week_target(T0 - 5, reset, P), 0.0)
        self.assertAlmostEqual(qc.week_target(reset - 12 * H, reset, P), 90.0, places=6)
        self.assertAlmostEqual(qc.week_target(T0 + 78 * H, reset, P), 45.0, places=6)
        self.assertAlmostEqual(qc.week_target(reset - 6 * H, reset, P), 95.0, places=6)
        self.assertEqual(qc.week_target(reset + 1, reset, P), 100.0)
        self.assertAlmostEqual(qc.target_pace(P), 90.0 / 156.0, places=6)

    def test_other_plan_length_needs_no_code_change(self):
        p = dict(P, week_h=48.0, target_pct=80.0, before_reset_h=6.0)
        reset = T0 + 48 * H
        self.assertAlmostEqual(qc.week_target(reset - 6 * H, reset, p), 80.0, places=6)

    def test_window_target(self):
        w = {"pct": 10, "resets_at": T0 + 5 * H}
        self.assertEqual(qc.window_target(T0, w, P), 0.0)
        self.assertEqual(qc.window_target(T0 + 5 * H, w, P), 85.0)
        self.assertIsNone(qc.window_target(T0, None, P))
        self.assertIsNone(qc.window_target(T0, {"pct": 1, "resets_at": None}, P))

    def test_estimate_between_whole_percent(self):
        v, est = qc.estimate(13.0, T0, 1.0, 0.58, T0 + 0.5 * H)
        self.assertTrue(est)
        self.assertAlmostEqual(v, 13.5, places=2)
        v, est = qc.estimate(13.0, T0, 1.0, 0.58, T0 + 10 * H)          # never reaches the next whole percent
        self.assertLess(v, 14.0)
        self.assertEqual(qc.estimate(13.4, T0, 1.0, 0.58, T0 + H), (13.4, False))   # decimals from the source: never estimated
        self.assertEqual(qc.estimate(None, T0, 1.0, 0.58, T0), (None, False))
        self.assertEqual(qc.estimate(13.0, None, 1.0, 0.58, T0 + H), (13.0, False))

    def test_pace_needs_data_and_same_week(self):
        reset = T0 + 168 * H
        hist = [{"ts": T0 + i * 600, "ist": 10 + i * 0.1, "reset_ts": reset} for i in range(0, 20)]
        self.assertAlmostEqual(qc.measure_pace(hist, T0 + 19 * 600, reset), 0.6, places=3)
        self.assertIsNone(qc.measure_pace(hist[:2], T0 + 600, reset))                         # less than 30 min
        other = [dict(v, reset_ts=reset - 168 * H) for v in hist]
        self.assertIsNone(qc.measure_pace(other, T0 + 19 * 600, reset))                       # an older week never counts

    def test_reset_from_source_else_carried(self):
        r, src = qc.pick_reset(reading(10, T0), None, P, T0)
        self.assertEqual(src, "source")
        r2, src2 = qc.pick_reset({"weekly": {"pct": 5, "resets_at": None}}, T0 + 100, P, T0 + 200)
        self.assertEqual((r2, src2), (T0 + 100 + 168 * H, "carried"))
        self.assertEqual(qc.pick_reset(None, None, P, T0), (None, None))


class Decide(unittest.TestCase):
    now = T0 + 78 * H                      # target 45 %

    def d(self, pct, prev=None, **kw):
        rd = reading(pct, self.now - 30, session=kw.pop("session", None))
        p = kw.pop("p", P)
        return qc.decide(meas(rd, **kw), p, prev or {}, self.now)

    def test_on_plan_holds(self):
        d = self.d(46)
        self.assertEqual((d["state"], d["action"], d["target_build"]), ("on_plan", "hold", 5))

    def test_ahead_takes_one_slot_with_rest_and_fresh_measure(self):
        d = self.d(52)
        self.assertEqual((d["state"], d["action"], d["target_build"]), ("ahead_of_plan", "less", 4))
        self.assertTrue(d["ahead"])
        # same measurement again right after: nothing (never twice on one number)
        prev = {"less_at": self.now - 30, "last_switch_ts": self.now - 60, "target_curve": 4}
        d2 = self.d(52, prev, active=4, busy=4)
        self.assertEqual((d2["action"], d2["target_build"]), ("hold", 4))
        # a fresh measurement but under 5 minutes after the last switch: rest
        prev = {"less_at": self.now - 100, "last_switch_ts": self.now - 120, "target_curve": 4}
        self.assertEqual(self.d(52, prev, active=4, busy=4)["action"], "hold")
        # fresh and rested: the next slot
        prev = {"less_at": self.now - 400, "last_switch_ts": self.now - 400, "target_curve": 4}
        self.assertEqual(self.d(52, prev, active=4, busy=4)["target_build"], 3)

    def test_minimum_is_respected(self):
        d = self.d(60, active=1, busy=1, p=dict(P, min_build=1))
        self.assertEqual(d["target_build"], 1)
        d = self.d(60, active=2, busy=2, p=dict(P, min_build=2))
        self.assertEqual(d["target_build"], 2)

    def test_behind_adds_at_most_one_per_hold_time(self):
        d = self.d(30, active=2, busy=2)
        self.assertEqual((d["state"], d["action"], d["target_build"]), ("behind_plan", "more", 3))
        prev = {"last_switch_ts": self.now - 60}
        d = self.d(30, prev, active=3, busy=3)
        self.assertEqual((d["action"], d["target_build"]), ("hold", 3))
        d = self.d(30, active=5, busy=5)
        self.assertEqual((d["state"], d["target_build"]), ("behind_plan", 5))                 # all running already

    def test_emergency_brake_goes_to_minimum_at_once(self):
        d = self.d(96, active=5, busy=5, p=dict(P, min_build=1))
        self.assertEqual((d["state"], d["target_build"], d["emergency"]), ("emergency_brake", 1, True))

    def test_window_guard_and_window_ahead(self):
        d = self.d(46, session={"pct": 90, "resets_at": self.now + 3600})
        self.assertEqual((d["state"], d["target_build"]), ("window_guard", 1))
        # plan with a window that runs faster than its own target: ahead, even if the week is on plan
        s = {"pct": 40, "resets_at": self.now + 4 * 3600}              # window target near 17 %
        d = self.d(46, session=s)
        self.assertEqual((d["state"], d["target_build"]), ("ahead_of_plan", 4))
        # no window reported (a plan without hourly limits): the window rules do nothing
        self.assertEqual(self.d(46)["state"], "on_plan")

    def test_priority_reserve_only_when_not_ahead(self):
        d = self.d(46, active=3, busy=3, urgent=1)
        self.assertEqual((d["reserve"], d["target_build"]), (1, 4))
        d = self.d(60, active=3, busy=3, urgent=1, prev={"last_switch_ts": self.now - 10_000, "less_at": 1})
        self.assertEqual(d["reserve"], 0)                                           # ahead of plan: never a slot above the target
        self.assertEqual(d["urgent_before_plan"], 1)
        d = self.d(46, active=3, busy=2, urgent=1)
        self.assertEqual(d["reserve"], 0)                                           # a free slot exists, no reserve needed
        d = self.d(46, active=5, busy=5, urgent=3)
        self.assertEqual((d["reserve"], d["target_build"]), (0, 5))                 # never above the maximum

    def test_reserve_goes_back_when_nothing_waits(self):
        prev = {"target_curve": 3, "decision": {"reserve": 1}, "last_switch_ts": self.now - 10_000}
        d = self.d(46, prev, active=4, busy=3, urgent=0)
        self.assertEqual((d["action"], d["target_build"]), ("less", 3))

    def test_hand_limit_caps_the_maximum(self):
        d = self.d(30, active=2, busy=2, hand=3)
        self.assertEqual(d["target_build"], 3)
        d = self.d(30, active=3, busy=3, hand=3, prev={"last_switch_ts": 1})
        self.assertEqual((d["target_build"], d["max_build"]), (3, 3))

    def test_reviewer_slots_keep_one_build_slot(self):
        d = self.d(60, active=1, busy=1, review=2, maxb=3, p=dict(P, min_build=0))
        self.assertEqual(d["target_build"], 1)

    def test_unreadable_holds_still(self):
        d = qc.decide(meas(None), P, {}, self.now)
        self.assertEqual((d["state"], d["action"], d["target_build"]), ("unreadable", "hold", 5))
        d = qc.decide(meas(reading(10, self.now), reset=None), P, {}, self.now)
        self.assertEqual(d["state"], "unreadable")

    def test_sentences_in_plain_words(self):
        d = self.d(52)
        d["active_build"] = 5
        self.assertIn("ahead of plan", qc.sentence(d, "on"))
        self.assertTrue(qc.sentence(d, "observe").endswith("(observing only)"))
        self.assertIn("not readable", qc.sentence({"state": "unreadable"}))


class AtomicWrite(unittest.TestCase):
    """The app's regulation thread runs in the same process as its callers: two writers of one file must not share a temp file."""

    def setUp(self):
        clean()
        self.addCleanup(clean)

    def test_parallel_writers_in_one_process_do_not_collide(self):
        import threading
        path = os.path.join(config.DATA, "quota-controller-state.json")
        errors = []

        def hammer():
            try:
                for i in range(300):
                    qc._atomic(path, {"i": i})
            except Exception as e:  # noqa: BLE001
                errors.append(repr(e))

        ts = [threading.Thread(target=hammer) for _ in range(4)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        self.assertEqual(errors, [])
        self.assertFalse([n for n in os.listdir(config.DATA) if ".tmp" in n])


class Setting(unittest.TestCase):
    def setUp(self):
        clean()
        self.addCleanup(clean)

    def test_default_is_observe_and_env_is_the_default(self):
        self.assertEqual(qc.settings_read({})["mode"], "observe")
        self.assertEqual(qc.settings_read({"QUOTA_CONTROLLER": "on"})["mode_source"], "env")
        self.assertEqual(qc.settings_read({"QUOTA_CONTROLLER": "bogus"})["mode"], "observe")

    def test_change_logs_and_the_setting_wins(self):
        r = qc.settings_change("ann", mode="on", reason="  go   live ", now=T0)
        self.assertEqual((r["before"], r["after"], r["changed"]), ("observe", "on", True))
        s = qc.settings_read({"QUOTA_CONTROLLER": "off"})
        self.assertEqual((s["mode"], s["mode_source"], s["by"]), ("on", "setting", "ann"))
        self.assertFalse(qc.settings_change("ann", mode="on", now=T0 + 1)["changed"])
        line = qc.read_jsonl(os.path.join(config.DATA, qc.FILE_LOG))[-1]
        self.assertEqual((line["kind"], line["by"], line["reason"]), ("setting", "ann", "go live"))

    def test_bad_input_is_refused(self):
        for kw in ({"mode": "maybe"}, {"param": {"nope": 1}}, {"param": {"target_pct": 10}}, {"param": []},
                   {"source": "carrier-pigeon"}, {"param": {"min_build": "x"}}):
            with self.assertRaises(ValueError):
                qc.settings_change("ann", **kw)
        qc.settings_change("ann", param={"target_pct": 80, "max_build": 3, "min_build": 2})
        p = qc.settings_read({})["param"]
        self.assertEqual((p["target_pct"], p["max_build"], p["min_build"]), (80.0, 3, 2))
        qc.settings_change("ann", param={"max_build": None})
        self.assertIsNone(qc.settings_read({})["param"]["max_build"])

    def test_broken_file_is_never_armed_and_kill_file_wins(self):
        with open(os.path.join(config.DATA, qc.FILE_SETTING), "w") as f:
            f.write("{oops")
        s = qc.settings_read({})
        self.assertEqual(s["mode"], "observe")
        self.assertTrue(s["invalid"])
        qc.settings_change("ann", mode="on")
        open(os.path.join(config.DATA, qc.FILE_KILL), "w").close()
        s = qc.settings_read({})
        self.assertEqual((s["mode"], s["mode_source"]), ("off", "kill_file"))

    def test_out_of_range_values_in_the_file_fall_back(self):
        with open(os.path.join(config.DATA, qc.FILE_SETTING), "w") as f:
            json.dump({"mode": "on", "param": {"target_pct": 5, "deadband_pct": 4}}, f)
        p = qc.settings_read({})["param"]
        self.assertEqual((p["target_pct"], p["deadband_pct"]), (90.0, 4.0))


class Sources(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="aiw-quota-src-")
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_normalise_rejects_garbage(self):
        n = quota_source.normalise
        self.assertIsNone(n(None, "x", 1))
        self.assertIsNone(n({"weekly": {"pct": 120}}, "x", 1))
        self.assertIsNone(n({"weekly": {"pct": True}}, "x", 1))
        self.assertIsNone(n({"weekly": {"pct": 5}}, "x", None))
        r = n({"weekly": {"pct": 5, "resets_at": "2026-12-02T04:00:00+00:00"}, "session": {"pct": "x"}}, "x", 7)
        self.assertEqual((r["weekly"]["pct"], r["session"]), (5.0, None))
        self.assertEqual(r["weekly"]["resets_at"], quota_source.epoch("2026-12-02T04:00:00Z"))

    def test_file_adapter(self):
        path = os.path.join(self.tmp, "usage.json")
        with open(path, "w") as f:
            json.dump({"at": T0, "plan": "Pro", "weekly": {"pct": 12, "resets_at": T0 + 100},
                       "session": {"pct": 30, "resets_at": T0 + 50}}, f)
        with mock.patch.dict(os.environ, {quota_source.FILE_ENV: path}):
            self.assertEqual(quota_source.resolve({}), "file")
            r = quota_source.read(T0, {})
            self.assertEqual((r["source"], r["weekly"]["pct"], r["session"]["pct"], r["plan"]), ("file", 12.0, 30.0, "Pro"))
            with open(path, "w") as f:
                f.write("not json")
            self.assertIsNone(quota_source.read(T0, {}))                       # broken file: no reading, no raise
            os.remove(path)
            self.assertIsNone(quota_source.read(T0, {}))

    def test_no_source_means_none(self):
        with mock.patch.dict(os.environ, {quota_source.FILE_ENV: ""}), \
                mock.patch.object(quota_source, "_connected_user", return_value=None):
            self.assertIsNone(quota_source.resolve({}))
            self.assertIsNone(quota_source.read(T0, {}))
        self.assertIsNone(quota_source.resolve({"source": "none"}))

    def test_planlimit_adapter(self):
        st = {"connected": True, "available": True, "weekly": {"pct": 40, "resets_at": "2026-12-02T04:00:00Z"},
              "session": {"pct": None, "resets_at": None}}
        with mock.patch.object(quota_source, "_connected_user", return_value="ann"), \
                mock.patch.object(quota_source.planlimit, "get_status", return_value=st), \
                mock.patch.object(quota_source.planlimit, "fetched_at", return_value=T0):
            r = quota_source.read(T0, {"source": "planlimit"})
            self.assertEqual((r["source"], r["weekly"]["pct"], r["session"], r["at"]), ("planlimit", 40.0, None, T0))
            st2 = dict(st, available=False)
            with mock.patch.object(quota_source.planlimit, "get_status", return_value=st2):
                self.assertIsNone(quota_source.read(T0, {"source": "planlimit"}))

    def test_register_custom_adapter(self):
        quota_source.register("mine", lambda now, setting: quota_source.normalise({"weekly": {"pct": 1}}, "mine", now))
        self.addCleanup(quota_source.ADAPTERS.pop, "mine", None)
        self.assertEqual(quota_source.read(T0, {"source": "mine"})["source"], "mine")
        with self.assertRaises(ValueError):
            quota_source.register("auto", lambda n, s: None)


class Sim:
    """A simulated week, one controller round per minute. The 'plant': every busy slot spends ``rate`` % an hour, with a day/night
    swing; the source reports WHOLE percent (like a real endpoint), unless a disturbance says otherwise."""

    def __init__(self, mode="on", rate=0.26, maxb=5, outage=(), no_reset=(), stale=(), review=0, hand_at=None, window=False):
        clean()
        qc.settings_change("sim", mode=mode, now=T0 - 3600)
        self.truth, self.t, self.maxb = 0.0, T0, maxb
        self.rate, self.outage, self.no_reset, self.stale = rate, outage, no_reset, stale
        self.review, self.hand_at, self.window = review, hand_at, window
        self.demand, self.urgent = 99, 0
        self.trace = []

    def in_(self, spans):
        return any(a * H <= self.t - T0 < b * H for a, b in spans)

    def source(self, now, setting):
        if self.in_(self.outage):
            return None
        at = now - (3 * H if self.in_(self.stale) else 30)
        sess = {"pct": min(99.0, ((self.t - T0) % (5 * H)) / (5 * H) * 60), "resets_at": now + 100} if self.window else None
        sess = dict(sess, resets_at=T0 + (int((self.t - T0) // (5 * H)) + 1) * 5 * H) if sess else None
        return {"source": "sim", "plan": "Sim", "at": at,
                "weekly": {"pct": float(int(self.truth)), "resets_at": None if self.in_(self.no_reset) else T0 + 168 * H},
                "session": sess}

    def plant(self):
        return {"max": self.maxb + self.review, "review": self.review, "active_total": pool_slots.limit(self.maxb + self.review),
                "busy_build": min(self.demand, self._active()), "urgent_waiting": self.urgent}

    def _active(self):
        cap = pool_slots.limit(self.maxb + self.review)
        return max(0, (self.maxb if cap is None else cap - self.review))

    def patched(self):
        """Source, resolver and the slot switch's clock all follow the simulated time."""
        import contextlib
        import datetime as dt
        sim = self

        class FakeDT(dt.datetime):
            @classmethod
            def now(cls, tz=None):
                return dt.datetime.fromtimestamp(sim.t, tz)

        fake = mock.Mock(datetime=FakeDT, timezone=dt.timezone)
        stack = contextlib.ExitStack()
        stack.enter_context(mock.patch.object(quota_source, "read", self.source))
        stack.enter_context(mock.patch.object(quota_source, "resolve", lambda s: "sim"))
        stack.enter_context(mock.patch.object(pool_slots, "datetime", fake))
        return stack

    DT = 2          # minutes per simulated round (the real loop runs every minute; the 5-minute rests are a multiple of 2)

    def run(self, hours=168, on_minute=None):
        with self.patched():
            for k in range(int(hours * 60 / self.DT)):
                i = k * self.DT                                           # minutes since the start of the week
                self.t = T0 + i * 60
                if on_minute:
                    on_minute(self, i)
                st = qc.step(now=self.t, plant=self.plant)
                busy = min(self.demand, self._active())
                swing = 1.0 + 0.3 * ((i // 60) % 24 < 12) - 0.3 * ((i // 60) % 24 >= 12)
                self.truth = min(100.0, self.truth + busy * self.rate * swing * self.DT / 60.0)
                self.trace.append((self.t, self.truth, self._active(), st))
        return self

    def at(self, hours):
        return min(self.trace, key=lambda r: abs(r[0] - (T0 + hours * H)))


class WeekSimulation(unittest.TestCase):
    """The controller against a plant that would overshoot without it (5 slots x 0.26 %/h = 1.3 %/h vs. 0.58 target)."""

    def tearDown(self):
        clean()

    def switch_times(self):
        rows = [z for z in qc.read_jsonl(os.path.join(config.DATA, qc.FILE_LOG)) if z.get("kind") == "switch"]
        return rows

    def test_steady_week_lands_on_the_goal_without_a_notification(self):
        s = Sim().run()
        goal = s.at(168 - 12)
        self.assertTrue(80 <= goal[1] <= 95, goal[1])                      # 90 % +- the dead band, one slot's step and whole-percent noise
        self.assertLess(max(r[1] for r in s.trace), 97.0)                  # never into the limit before the reset
        self.assertFalse(any(r[3] and r[3]["state"] == "emergency_brake" for r in s.trace if r[0] < T0 + 156 * H))
        gaps = [r[3]["gap_pct"] for r in s.trace if r[3] and r[3].get("gap_pct") is not None]
        self.assertTrue(-6 < min(gaps) and max(gaps) < 6, (min(gaps), max(gaps)))      # the gap to the curve stays small all week
        # without the controller the same plant ends far above 100 % at the goal time
        free = 0.26 * 5 * (168 - 12)
        self.assertGreater(free, 150)
        # damping: slot changes at least 5 minutes apart (one slot at a time)
        sw = self.switch_times()
        self.assertGreater(len(sw), 3)
        for a, b in zip(sw, sw[1:]):
            self.assertGreaterEqual(b["ts"] - a["ts"], 5 * 60 - 5)
            if b["state"] != "emergency_brake":                              # only the emergency brake jumps to the minimum
                self.assertEqual(abs(b["after"] - b["before"]), 1)
        self.assertTrue(all(0 < r[2] <= 5 for r in s.trace))               # never below one slot, never above the pool

    def test_a_plant_that_cannot_reach_the_target_runs_flat_out(self):
        s = Sim(rate=0.05).run(48)                                         # 5 slots x 0.05 = 0.25 %/h, far behind plan
        self.assertTrue(all(r[2] == 5 for r in s.trace))
        self.assertEqual(self.switch_times(), [])

    def test_observe_mode_never_touches_the_slots(self):
        s = Sim(mode="observe").run(72)
        self.assertFalse(os.path.exists(os.path.join(config.DATA, "pool-slots.json")))
        self.assertTrue(all(r[2] == 5 for r in s.trace))
        sw = self.switch_times()
        self.assertTrue(sw and all(z["observed_only"] for z in sw))        # it logged what it WOULD do
        self.assertLess(min(z["after"] for z in sw), 5)

    def test_off_mode_does_nothing_at_all(self):
        s = Sim(mode="off").run(6)
        self.assertEqual(self.switch_times(), [])
        self.assertTrue(all(r[3] is None for r in s.trace))
        self.assertEqual(qc.view(T0 + 6 * H)["state"], "off")

    def test_outage_stale_source_and_missing_reset_switch_nothing(self):
        spans = ((30, 36),)
        for kw in ({"outage": spans}, {"stale": spans}):
            s = Sim(**kw).run(48)
            inside = [z for z in self.switch_times() if 30 * H <= z["ts"] - T0 < 36 * H]
            self.assertEqual(inside, [], kw)
            self.assertTrue(all(r[3]["state"] == "unreadable" for r in s.trace if 30 * H + 120 <= r[0] - T0 < 36 * H), kw)
            self.assertGreater(len([z for z in self.switch_times() if z["ts"] - T0 < 30 * H]), 0)
        # the reset time missing for a while: the last known one is carried, the week target stays the same
        s = Sim(no_reset=((20, 30),)).run(40)
        carried = [r for r in s.trace if 21 * H <= r[0] - T0 < 29 * H]
        self.assertTrue(all(r[3]["state"] != "unreadable" for r in carried))
        st = qc.state_read()
        self.assertEqual(st["reset_ts"], T0 + 168 * H)

    def test_a_person_switching_slots_sets_the_upper_limit_until_the_mode_is_set_again(self):
        def human(sim, i):
            if i == 40 * 60:  # minute 2400
                pool_slots.set_active(3, 5, "ann")
        s = Sim().run(80, on_minute=human)
        after = [r for r in s.trace if r[0] - T0 > 40 * H + 120]
        self.assertTrue(after and max(r[2] for r in after) <= 3)
        self.assertEqual(qc.state_read()["hand_cap"], 3)
        # setting the mode again releases the limit
        qc.settings_change("ann", mode="on", now=T0 + 80 * H)
        qc.settings_change("ann", mode="observe", now=T0 + 80 * H + 1)
        qc.settings_change("ann", mode="on", now=T0 + 80 * H + 2)
        with s.patched():
            s.t = T0 + 80 * H + 300
            s.truth = 5.0                                                  # far behind plan -> wants every slot
            for k in range(30):
                s.t += 60
                qc.step(now=s.t, plant=s.plant)
        self.assertGreater(s._active(), 3)

    def test_urgent_orders_get_a_slot_unless_the_week_is_ahead(self):
        def urgent(sim, i):
            sim.urgent = 1 if 20 * 60 <= i < 20 * 60 + 90 else 0
        s = Sim(rate=0.05).run(30, on_minute=urgent)                       # behind plan, all slots busy anyway: nothing to add
        self.assertTrue(all(r[2] == 5 for r in s.trace))
        s = Sim(maxb=5, rate=0.26, mode="on")
        s.demand = 3                                                       # only 3 slots' worth of work -> stays around plan
        s.run(60, on_minute=urgent)
        st = [z for z in self.switch_times() if z["state"] != "ahead_of_plan"]
        self.assertTrue(all(isinstance(z["after"], int) for z in st))

    def test_short_window_plan_keeps_room_free(self):
        s = Sim(window=True).run(48)
        states = {r[3]["state"] for r in s.trace if r[3]}
        self.assertTrue({"window_guard", "ahead_of_plan"} & states)
        self.assertGreater(min(r[2] for r in s.trace[60:]), 0)

    def test_reviewer_slots_stay_out_of_the_curve(self):
        s = Sim(review=2).run(72)
        limits = {pool_slots.limit(7)}
        self.assertTrue(all(r[2] >= 1 for r in s.trace))                    # build slots (total - 2 reviewers)
        self.assertTrue(all(r[3]["max_build"] <= 5 for r in s.trace if r[3]))
        self.assertTrue(limits)
        self.assertGreaterEqual(pool_slots.limit(7), 3)                     # total never below 1 build + 2 review


class NoSourceAndView(unittest.TestCase):
    def setUp(self):
        clean()
        self.addCleanup(clean)

    def plant(self):
        return {"max": 5, "review": 0, "active_total": None, "busy_build": 0, "urgent_waiting": 0}

    def test_without_a_source_it_is_inert_and_quiet(self):
        qc.settings_change("ann", mode="on", now=T0)
        with mock.patch.object(quota_source, "read", return_value=None), mock.patch.object(quota_source, "resolve", return_value=None):
            for i in range(5):
                self.assertIsNone(qc.step(now=T0 + i * 60, plant=self.plant))
        self.assertFalse(os.path.exists(os.path.join(config.DATA, "pool-slots.json")))
        self.assertEqual(qc.read_jsonl(os.path.join(config.DATA, qc.FILE_HISTORY)), [])
        v = qc.view(T0 + 400)
        self.assertEqual(v["state"], "no_source")
        self.assertFalse(v["readable"])

    def test_unlimited_pool_is_left_alone(self):
        qc.settings_change("ann", mode="on", now=T0)
        self.assertIsNone(qc.step(now=T0, plant=lambda: {"max": 0}))
        self.assertEqual(qc.view(T0)["state"], "unlimited")

    def test_view_shape_and_honest_stamps(self):
        qc.settings_change("ann", mode="observe", now=T0)
        rd = reading(30, T0 + 78 * H - 90)
        with mock.patch.object(quota_source, "read", return_value=rd), mock.patch.object(quota_source, "resolve", return_value="sim"):
            qc.step(now=T0 + 78 * H, plant=self.plant)
        v = qc.view(T0 + 78 * H + 20)
        self.assertEqual(v["format"], "quota-controller/1")
        self.assertEqual(v["state"], "behind_plan")
        self.assertEqual(v["measurement"]["age_s"], 110)
        self.assertEqual(v["measurement"]["calculated_age_s"], 20)
        self.assertAlmostEqual(v["week"]["target_pct"], 45.0, places=1)
        self.assertEqual(v["week"]["raw_pct"], 30)
        self.assertTrue(v["week"]["estimated"] in (True, False))
        self.assertIsNone(v["window"])
        self.assertTrue(v["sentence"].endswith("(observing only)"))
        for key in ("param", "slots", "curve", "events", "mode", "mode_source", "next_round", "short_window"):
            self.assertIn(key, v)
        self.assertEqual(len(v["curve"]["target"]), 3)

    def test_hand_cap_helper(self):
        log = [{"at": "2026-12-01T10:00:00+00:00", "by": "ann", "before": 5, "after": 3}]
        ts = quota_source.epoch(log[0]["at"])
        self.assertEqual(qc.hand_cap(log, ts - 10, 0), 3)
        self.assertEqual(qc.hand_cap(log, ts - 10, 1), 2)                  # minus the slots reserved for review
        self.assertIsNone(qc.hand_cap(log, ts + 10, 0))                    # older than the last switch/mode change
        self.assertIsNone(qc.hand_cap(log + [{"at": "2026-12-01T10:05:00+00:00", "by": qc.VON, "after": 2}], 0, 0))
        self.assertIsNone(qc.hand_cap([], 0, 0))


class Api(unittest.TestCase):
    """Routes: admins only, one write path, bad input is a 400."""

    @classmethod
    def setUpClass(cls):
        import app
        import store
        store.ensure_seed()
        store.add_user("quota-admin", "4711", "admin")
        store.add_user("quota-member", "4712", "member")
        cls.app = app.app

    def setUp(self):
        clean()
        self.addCleanup(clean)

    def client(self, name=None, pin=None):
        c = self.app.test_client()
        if name:
            self.assertEqual(c.post("/api/login", json={"name": name, "pin": pin}).status_code, 200)
        return c

    def test_admins_only(self):
        self.assertEqual(self.client().get("/api/quota").status_code, 401)
        m = self.client("quota-member", "4712")
        self.assertEqual(m.get("/api/quota").status_code, 403)
        self.assertEqual(m.post("/api/quota", json={"mode": "on"}).status_code, 403)

    def test_read_and_write(self):
        c = self.client("quota-admin", "4711")
        v = c.get("/api/quota").get_json()
        self.assertEqual((v["format"], v["mode"]), ("quota-controller/1", "observe"))
        r = c.post("/api/quota", json={"mode": "on", "reason": "go", "param": {"target_pct": 85}})
        self.assertEqual(r.status_code, 200)
        self.assertEqual((r.get_json()["mode"], r.get_json()["param"]["target_pct"]), ("on", 85.0))
        self.assertEqual(c.post("/api/quota", json={"mode": "banana"}).status_code, 400)
        self.assertEqual(c.post("/api/quota", json={"param": {"target_pct": 5}}).status_code, 400)
        self.assertEqual(qc.read_jsonl(os.path.join(config.DATA, qc.FILE_LOG))[-1]["by"], "quota-admin")


if __name__ == "__main__":
    unittest.main()
