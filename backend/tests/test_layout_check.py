"""Layout check: pure functions always; browser measurement only when Playwright and a browser are installed."""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "scripts"))
import layout_check as lc  # noqa: E402

FIX = os.path.join(os.path.dirname(__file__), "fixtures")


def _browser_ok():
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            pw.chromium.launch().close()
        return True
    except Exception:
        return False


class Pure(unittest.TestCase):
    def test_exception_needs_reason(self):
        with self.assertRaises(lc.LayoutError):
            lc.check_exceptions([{"kind": "*", "pattern": "card", "reason": "short"}])
        with self.assertRaises(lc.LayoutError):
            lc.check_exceptions([{"kind": "*", "pattern": "x", "reason": "a long enough reason here"}])
        with self.assertRaises(lc.LayoutError):
            lc.check_exceptions([{"kind": "nonsense", "pattern": "card", "reason": "a long enough reason here"}])
        self.assertEqual(len(lc.check_exceptions([{"kind": "half_row", "pattern": "card", "reason": "a long enough reason here"}])), 1)

    def test_split_and_line(self):
        f = [{"kind": "half_row", "level": "red", "element": "div.grid", "text": "One card", "measured": "", "width": 390},
             {"kind": "duplicate", "level": "red", "element": "div", "text": "x twin", "measured": "", "width": 390},
             {"kind": "ellipsis_hint", "level": "hint", "element": "", "text": "", "measured": "", "width": 390}]
        exc = lc.check_exceptions([{"kind": "half_row", "pattern": "one card", "reason": "intended single card in demo"}])
        o, e = lc.split(f, exc)
        self.assertEqual([b["kind"] for b in o], ["duplicate"])
        self.assertEqual(len(e), 1)
        self.assertEqual(lc.line([390, 1512], ["light", "dark"], o, 1, 1),
                         "LAYOUT: checked 390/1512 light/dark, findings 1 (duplicate 1), justified exceptions 1, hints 1 (look at the photo)")

    def test_small_phone_screens_are_known(self):
        # the review measures the small phone (375 x 812) and the smallest one (320 x 568) with their real height
        self.assertEqual(lc.HEIGHTS[375], 812)
        self.assertEqual(lc.HEIGHTS[320], 568)

    def test_missing_playwright_message(self):
        if _browser_ok():
            self.skipTest("playwright present")
        self.assertEqual(lc.main(["--file", os.path.join(FIX, "layout_good.html"), "--out", tempfile.mkdtemp()]), 2)


@unittest.skipUnless(_browser_ok(), "Playwright/Chromium not installed")
class Browser(unittest.TestCase):
    def run_fix(self, name, widths="390,1000"):
        out = tempfile.mkdtemp()
        rc = lc.main(["--file", os.path.join(FIX, name), "--widths", widths, "--browsers", "chromium", "--schemes", "light,dark",
                      "--wait", "0.2", "--out", out])
        import json
        with open(os.path.join(out, "layout_findings.json")) as f:
            return rc, json.load(f)

    def test_good_page_is_clean(self):
        rc, d = self.run_fix("layout_good.html")
        self.assertEqual((rc, d["open"]), (0, 0), d["findings"])

    def test_bad_page_finds_each_kind(self):
        rc, d = self.run_fix("layout_bad.html")
        kinds = {b["kind"] for b in d["findings"]}
        for k in ("uneven_bottoms", "half_row", "clipped", "duplicate", "raw_identifier", "tap_target_small", "horizontal_overflow", "select_clipped"):
            self.assertIn(k, kinds)
        self.assertEqual(rc, 1)
        self.assertFalse([b for b in d["findings"] if "Excused" in b["text"]])

    def test_rules_bad_probe_finds_each_rule(self):
        rc, d = self.run_fix("layout_rules_bad.html", "390")
        self.assertEqual(rc, 1)
        by = {}
        for b in d["findings"]:
            by.setdefault(b["kind"], []).append(b)
        # name cut to 40 %: red even without room beside it
        self.assertTrue([b for b in by.get("clipped_ellipsis", []) if "ell-hard" in b["element"] and "below 60 %" in b["measured"]], d["findings"])
        # table without a hint
        self.assertTrue([b for b in by.get("scroll_no_hint", []) if b["element"] == "div#table-bad"], d["findings"])
        # English country name, English word pair and a sentence on a German page
        texts = " ".join(b["text"] for b in by.get("foreign_language", []))
        for expected in ("Netherlands", "Germany exportiert", "The grid is stable"):
            self.assertIn(expected, texts)
        # 3 of 4 columns in the last row
        self.assertTrue([b for b in by.get("half_row", []) if b["element"] == "div#gap" and "3 of 4" in b["measured"]], d["findings"])

        # twin tiles 190 and 150 px wide in one row
        self.assertTrue([b for b in by.get("siblings_unequal", []) if b["element"] == "div#twins" and "190/150" in b["measured"]], d["findings"])

    def test_rules_good_probe_is_clean(self):
        rc, d = self.run_fix("layout_rules_good.html", "390")
        self.assertEqual((rc, d["open"]), (0, 0), d["findings"])
        # 75 % cut name is a hint only
        self.assertTrue(any(h["kind"] == "ellipsis_hint" and "ell-light" in h["element"] for h in d["hints"]), d["hints"])


if __name__ == "__main__":
    unittest.main()
