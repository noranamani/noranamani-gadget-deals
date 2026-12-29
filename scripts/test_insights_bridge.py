"""Offline fixtures. No owner identifiers, live Office/Drive calls, task registration or publication."""
import json
from datetime import date, timedelta
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from test_insights_handoff import NOW, PRE, TITLES, blank, fixture, imp, routine
from insights import feedback, measure, workspace
from insights.topics import SITE


def payload(now=NOW):
    tabs = fixture(now)
    tabs[imp.QUERIES] = [r for r in tabs[imp.QUERIES] if r[1] != "ガチャ"]
    tabs[imp.ROUTES].pop()
    tabs[imp.QUERIES][2][6:] = ["'" + SITE + "/guide-hub-display", 1, 200, 0.005, 7.25]
    return {"format": "gadget-week-v1", "tables": tabs}


class Delivery(unittest.TestCase):
    def setUp(self):
        sandbox = TemporaryDirectory()
        self.addCleanup(sandbox.cleanup)
        self.root = Path(sandbox.name).resolve()
        self.inbox = self.root / "handoff"
        self.drive = self.root / "mirror"
        for p in (self.root / "inputs", self.inbox, self.drive):
            p.mkdir()
        for k, v in blank().items():
            (self.root / "inputs" / (k + ".csv")).write_bytes(v)

    def receive(self, now=NOW, apply=True):
        return imp.receive(self.root, self.inbox, self.drive, now, TITLES, apply=apply)

    def write(self, packet, drive=False):
        path = (self.drive if drive else self.inbox) / imp.FILENAME
        path.write_text(json.dumps(packet), encoding="utf-8")
        return path

    def test_only_the_opted_in_file_gets_the_security_check(self):
        from unittest.mock import Mock
        path = self.write(payload(), drive=True)
        check = Mock(return_value=-1)
        def receive(apply):
            return imp.receive(self.root, self.inbox, self.drive, NOW, TITLES, apply=apply, protection=check)
        self.assertEqual(receive(True)["status"], "LOCAL_ONLY")
        check.assert_not_called()
        (self.inbox / "drive-ready.txt").write_text("gadget-week-v1", encoding="utf-8")
        with self.assertRaisesRegex(imp.Stop, "mirror-replaced"):
            receive(True)
        check.assert_called_once_with(path, True)
        self.assertFalse(list(self.root.glob("before-week-*")))
        check.return_value = path.stat().st_ino
        self.assertEqual(receive(False)["status"], "PREVIEW")
        check.assert_called_with(path, False)
        self.assertEqual(receive(True)["status"], "APPLIED")
        self.assertEqual(receive(True)["status"], "UNCHANGED")

    def test_cycle_calendar_and_scheduled_budget(self):
        # Thu 31 Dec -> Tue 5 Jan, the calendar year changes. The weekly draft budget follows run time.
        for day in range(7):
            week, start, end = routine.reporting_period(NOW + timedelta(days=day))
            self.assertEqual((str(start), str(end)), ("2026-12-21", "2026-12-27"))
            self.assertEqual(week, "2026-W53" if day < 4 else "2027-W01")
        self.assertEqual(str(routine.reporting_period(NOW.replace(hour=9))[2]), "2026-12-20")
        self.assertEqual(str(routine.reporting_period(NOW + timedelta(days=7))[2]), "2027-01-03")
        self.assertEqual(str(routine.reporting_period(PRE - timedelta(days=2))[2]), "2026-12-13")
        self.write(payload())
        self.assertEqual(self.receive(NOW + timedelta(days=5))["status"], "APPLIED")
        self.assertEqual(self.receive(NOW + timedelta(days=7))["status"], "WRONG_WEEK")
        with self.assertRaisesRegex(ValueError, "price-priority"):
            self.receive(NOW.replace(hour=7))

    def test_opt_in_preview_history_and_exact_query_reuse(self):
        self.write(payload(), drive=True)
        self.assertEqual(self.receive()["status"], "LOCAL_ONLY")
        (self.inbox / "drive-ready.txt").write_text("gadget-week-v1", encoding="utf-8")
        self.assertEqual(self.receive(apply=False)["status"], "PREVIEW")
        self.assertEqual(self.receive()["status"], "APPLIED")
        self.assertEqual(self.receive()["status"], "UNCHANGED")
        self.assertEqual(len(list(self.root.glob("before-week-*"))), 1)
        tuesday = NOW + timedelta(days=5)
        _, start, end = routine.reporting_period(tuesday)
        queries, _ = routine.queries(self.root, start, end, tuesday.date())
        self.assertEqual(queries["rows"], 1)
        self.assertIn("hub-display", queries["topics"])
        self.assertNotIn("USB-Cハブ", str(queries))
        index = feedback.positions(routine.export(self.root, "search"), TITLES, end)
        self.assertEqual(index[str(end), "guide-hub-display"], (200, 1, 7.25))
        self.assertNotIn("example.invalid", str(index))

    def test_unavailable_partial_busy_unauthorized_and_conflicting(self):
        flag = self.inbox / "drive-ready.txt"
        flag.write_text("gadget-week-v1", encoding="utf-8")
        self.assertEqual(self.receive()["status"], "WAITING")
        flag.write_text("maybe", encoding="utf-8")
        with self.assertRaisesRegex(imp.Stop, "drive-opt-in"):
            self.receive()
        flag.unlink()
        with self.assertRaisesRegex(imp.Stop, "duplicate-key"):
            imp.packet(b'{"format":"a","format":"b"}')
        for mutate in (lambda p: p.pop("format"), lambda p: p["tables"][imp.ROUTES].pop(),
                       lambda p: p["tables"][imp.QUERIES][1].__setitem__(1, "other"),
                       lambda p: p["tables"][imp.QUERIES][2].__setitem__(10, "NaN"),
                       lambda p: p["tables"][imp.HISTORY][1].__setitem__(6, 1)):
            body = payload()
            mutate(body)
            self.write(body)
            with self.assertRaises(imp.Stop):
                self.receive()
        self.write(payload()).write_bytes(b"x" * (imp.MAX_PACKET + 1))
        with self.assertRaisesRegex(imp.Stop, "source-size"):
            self.receive()
        self.write(payload())
        with workspace.locked(self.root), self.assertRaises(FileExistsError):
            self.receive()
        self.assertEqual(len(list(self.root.glob("before-week-*"))), 0)
        self.receive()
        b = payload()
        b["tables"][imp.WEEKLY][1][8] = 7
        self.write(b)
        with self.assertRaisesRegex(imp.Stop, "changed-value"):
            self.receive()
        self.assertEqual(len(list(self.root.glob("before-week-*"))), 1)


class Priorities(unittest.TestCase):
    last = date(2026, 12, 27)
    page = "guide-hub-display"

    def evaluate(self, records="", current=(0, 0, None), previous=(0, 0, None), actions=()):
        stream = StringIO("start,end,page,audience,metric,value\n" + records)
        rows = measure.page_rows(stream, TITLES, NOW.date())
        positions = {(str(self.last), self.page): current, ("2026-12-20", self.page): previous}
        return feedback.review(self.last, TITLES, rows, positions, actions)

    def test_no_missing_as_zero_and_no_merchant_inference(self):
        lead = "2026-12-21,2026-12-27,"
        records = "".join(lead + suffix + "\n" for suffix in [
            "/guide-hub-display,unknown,views,500", "/guide-hub-display,unknown,affiliate_click,0",
            "/guide-hub-display,owner-excluded,views,500", "account,rakuten,rakutenClicks,500",
            "account,rakuten,orders,0", "/guide-hub-display.html,owner-excluded,views,90",
            "/guide-hub-display.html,owner-excluded,affiliate_click,0"])
        result = self.evaluate(records, (99, 0, 7), (99, 3, 1))
        self.assertFalse(result["publishable"])
        self.assertEqual(result["priorities"], [])
        self.assertEqual(result["searchEvidence"][self.page], "insufficient")
        self.assertFalse(self.evaluate(current=(100, 1, 7))["priorities"])

    def test_aligned_signals_sorted_followup_not_publish(self):
        records = "".join("2026-12-21,2026-12-27," + target + "\n" for target in [
            "/guide-hub-display,owner-excluded,views,100", "/guide-hub-display,owner-excluded,affiliate_click,0",
            "id-mapped/guide-hub-display,rakuten,rakutenClicks,33", "id-mapped/guide-hub-display,rakuten,orders,0"])
        actions = [{"action": "safety_or_source_review", "due": ["ref"], "topic": "test", "target": None},
                   {"action": "monitor", "problemDays": 0, "problemImpressions": 20, "impressionDelta": 11,
                    "topic": "test2", "target": None}]
        result = self.evaluate(records, (201, 1, 9), (200, 5, 5.5), actions)
        self.assertEqual([p["check"] for p in result["priorities"]],
                         ["source", "merchant", "position", "ctr", "purchase", "unmet"])
        feedback.compare({"through": "2026-12-20", "priorities": result["priorities"][:1]}, result)
        self.assertTrue(result["priorities"][0]["alsoLastWeek"])
        self.assertNotIn("alsoLastWeek", result["priorities"][1])
        self.assertEqual(result["nextEvaluation"], "2027-01-07")

    def test_prior_to_release_no_guide_metrics(self):
        self.last = date(2026, 12, 20)
        self.assertFalse(self.evaluate(current=(200, 0, 3))["priorities"])
