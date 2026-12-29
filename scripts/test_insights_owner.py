"""No network, production task, publisher or live workspace access."""
from datetime import datetime, timedelta
from importlib.util import module_from_spec, spec_from_file_location
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

HOME = Path(__file__).resolve().parents[1] / "operations" / "insights-owner"
SPEC = spec_from_file_location("review_clock", HOME / "review_clock.py")
rc = module_from_spec(SPEC)
SPEC.loader.exec_module(rc)
TUESDAY = datetime(2026, 12, 22, 13, 12, tzinfo=rc.JST)


def status(phase="weekly", **changes):
    stage = dict(made=0, topics="done", proof="ok", trendDays=7, officialFeeds=4, search="ok")
    stage.update(changes)
    return dict(published=0, phase=phase, period="2026-W52" if phase == "weekly" else "2026-12-22",
                mode="run", status="ok", stages=stage)


def topic(key, **extra):
    return {"topic": key, "intent": key, "score": 75, "eligible": True, "reasons": [],
            "routes": [], "refs": ["faq"], "gsc": None, **extra}


def report():
    return dict(publishable=False, dateJST="2026-12-22", search=None,
                bulletins={"feeds": {}, "items": [], "evidenceForDrafts": False},
                pastSevenDays={"models": {}, "manual": [], "topics": {}, "observedDays": []},
                references={"faq": {"valid": True, "url": "https://example.invalid/"}},
                reviews=[], problemImpressionChange=None, candidates=[topic("android-usb")])


class ClockTests(unittest.TestCase):
    def test_budget_and_no_publish(self):
        self.assertNotIn("--run", rc.arguments("py", "weekly", False))
        daily = rc.arguments("py", "daily", True)
        self.assertNotIn("--limit", daily)
        self.assertNotIn("--site", daily)
        cmd = rc.arguments("py", "weekly", True)
        self.assertEqual(cmd[-3:], ["--limit", "1", "--run"])
        for bad in ("publish", "upload", "weekly --run", ""):
            with self.assertRaises(ValueError):
                rc.arguments("py", bad, True)

    def test_broken_or_extra_file(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            rows = {}
            for i in range(60):
                item = root / str(i)
                item.write_bytes(b"sample")
                rows[item.name] = rc.sha(item)
            index = root / "sha256.json"
            index.write_text(json.dumps(rows), encoding="utf-8")
            with patch.object(rc, "PIN", rc.sha(index)):
                rc.validate_kit(root)
                extra = root / "not-in-manifest"
                extra.write_bytes(b"")
                with self.assertRaises(ValueError):
                    rc.validate_kit(root)
                extra.unlink()
                item.write_bytes(b"changed")
                with self.assertRaises(ValueError):
                    rc.validate_kit(root)
                index.write_text("{}", encoding="utf-8")
                with self.assertRaises(ValueError):
                    rc.validate_kit(root)

    def test_safety_guard_and_crash(self):
        with patch.object(rc, "preflight"), patch.object(rc, "output") as out, \
                patch.object(rc.subprocess, "CREATE_NO_WINDOW", 0, create=True), \
                patch.object(rc.subprocess, "run") as child:
            for phase, background, moment in [("weekly", True, TUESDAY.replace(day=21)),
                                               ("weekly", False, TUESDAY),
                                               ("daily", True, TUESDAY.replace(hour=6))]:
                self.assertEqual(rc.start(phase, True, background, moment), 1)
            child.assert_not_called()
            child.side_effect = subprocess.TimeoutExpired(["private"], 235)
            self.assertEqual(rc.start("daily", True, True, TUESDAY), 1)
            child.assert_called_once()
            self.assertEqual(out.call_args.args[0]["reason"], "timeout")
            self.assertNotIn("private", str(out.call_args))

    def test_partial_feeds_not_success_or_retry(self):
        row = status("daily", **dict.fromkeys(rc.FEEDS, "unchanged"))
        row["stages"]["news_release"] = "unavailable"
        with self.assertRaises(ValueError):
            rc.summarize("daily", True, row, 0, TUESDAY)
        row["status"] = "review"
        self.assertEqual(rc.summarize("daily", True, row, 2, TUESDAY)["feedsMissing"], 1)

    def test_partial_and_held_are_independent(self):
        result = status(releasedMatches=2, archiveMatches=1, invalidArchives=0, referencesDue=1, proof="review")
        result.update(editorial="held", technical="complete")
        row = rc.summarize("weekly", True, result, 0, TUESDAY)
        self.assertEqual((row["editorial"], row["selection"], row["archiveMatches"]),
                         ("held", "held_for_review", 1))
        with self.assertRaisesRegex(ValueError, "inconsistent-summary"):
            rc.summarize("weekly", True, {**result, "technical": "invalid"}, 0, TUESDAY)

    def test_no_candidate_vs_missing_vs_drafted(self):
        for options, expected in [
            ({}, "no_eligible_topic"), ({"topics": "kept"}, "kept"), ({"made": 1}, "draft_pair"),
            ({"proof": "review"}, "held_for_review"), ({"topics": "blocked"}, "assessment_incomplete"),
            ({"trendDays": 6}, "no_draft_partial_signals"),
            ({"search": "no-rows"}, "no_draft_partial_signals"),
            ({"officialFeeds": 3}, "no_draft_partial_signals"),
        ]:
            row = rc.summarize("weekly", True, status(**options), 0, TUESDAY)
            self.assertEqual(row["selection"], expected)
        for row in (status(made=2), status() | {"published": True}, status() | {"period": "2026-W51"},
                    status(search="unknown value"), status() | {"mode": "check"}):
            with self.assertRaises(ValueError):
                rc.summarize("weekly", True, row, 0, TUESDAY)

    def test_cost_overlap_and_distinct_usb_intents(self):
        data = report()
        data["candidates"] += [topic("mobile-budget"), topic("hub-display"), topic("family-data")]
        titles = {"guide-family-data", "guide-hub-display"}
        rows = rc.prioritize(data, titles, [])["actions"]
        self.assertEqual([r["topic"] for r in rows if r["action"] == "weekly_candidate"], ["android-usb"])
        self.assertEqual(sum(r["target"] == "guide-family-data" for r in rows), 2)
        blocked = rc.prioritize(data, titles, ["family-data"])["actions"]
        self.assertEqual(sum(r["action"] == "safety_or_source_review" for r in blocked), 2)

    def test_manual_or_expired_overrides_any_score(self):
        for key in ("expired", "unsafe", "blocked", "missing"):
            data = report()
            blocked = []
            if key == "expired":
                data["references"]["faq"]["valid"] = False
            elif key == "unsafe":
                data["pastSevenDays"]["manual"].append("android-usb")
            elif key == "blocked":
                blocked = ["android-usb"]
            else:
                data["candidates"][0]["refs"] = []
            self.assertNotEqual(rc.prioritize(data, {}, blocked)["actions"][0]["action"], "weekly_candidate")
        data["bulletins"]["evidenceForDrafts"] = True
        with self.assertRaises(ValueError):
            rc.prioritize(data, {}, [])

    def test_notices_do_not_promote_unqualified_topics(self):
        data = report()
        data["candidates"] = [topic("android-usb", eligible=False)]
        data["bulletins"]["items"] = [{"models": ["A"], "manual": True, "sources": ["ref"]}] * 2
        data["pastSevenDays"]["models"] = {"A": ["2026-12-21"]}
        data["search"] = {"models": ["A"], "manual": [], "raw": "not in queue"}
        result = rc.prioritize(data, {}, [])
        self.assertEqual(result["devices"]["A"]["distinctChannels"], 3)
        self.assertEqual(result["devices"]["A"]["sources"], ["ref"])
        self.assertTrue(result["devices"]["A"]["manual"])
        self.assertEqual(result["actions"][0]["action"], "monitor")
        self.assertIsNone(result["actions"][0]["problemImpressions"])
        self.assertNotIn("not in queue", json.dumps(result))
        self.assertFalse(result["publishable"])

    def test_report_failure_does_not_retry_completed_round(self):
        row = status()
        payload = json.dumps(row).encode()
        with patch.object(rc, "preflight"), patch.object(rc, "output") as log, \
                patch.object(rc, "evaluation_time", return_value=TUESDAY), \
                patch.object(rc, "plain") as file, patch.object(rc, "private_view", side_effect=ValueError), \
                patch.object(rc.subprocess, "CREATE_NO_WINDOW", 0, create=True), \
                patch.object(rc.subprocess, "run") as child:
            child.return_value = subprocess.CompletedProcess([], 0, payload)
            file.return_value.read_bytes.return_value = payload
            self.assertEqual(rc.start("weekly", True, True, TUESDAY), 2)
            child.assert_called_once()
            self.assertEqual(log.call_args.args[0]["review"], {"state": "unavailable"})
            file.return_value.read_bytes.return_value = b"{}"
            self.assertEqual(rc.start("weekly", True, True, TUESDAY), 1)
            self.assertEqual(log.call_args.args[0]["status"], "stopped")

    def test_assessment_follows_completed_fetch_but_receipt_retains_start(self):
        beginning = TUESDAY.replace(hour=12, microsecond=637482)
        captured = beginning.replace(second=1, microsecond=0)
        finished = captured + timedelta(seconds=2)
        payload = json.dumps(status("daily", **dict.fromkeys(rc.FEEDS, "ok"))).encode()
        def review(at, save):
            self.assertTrue(save)
            if at < captured:
                raise ValueError("observation-date-or-source")
            return {"feedback": 0, "weeklyInput": "matched"}
        with patch.object(rc, "preflight"), patch.object(rc, "output") as log, \
                patch.object(rc, "receive_week", return_value={"status": "LOCAL_ONLY"}), \
                patch.object(rc, "plain") as file, patch.object(rc, "private_view", side_effect=review) as view, \
                patch.object(rc, "datetime") as clock, \
                patch.object(rc.subprocess, "CREATE_NO_WINDOW", 0, create=True), \
                patch.object(rc.subprocess, "run") as child:
            file.return_value.read_bytes.return_value = payload
            child.return_value = subprocess.CompletedProcess([], 0, payload)
            clock.now.return_value = finished
            self.assertEqual(rc.start("daily", True, True, beginning), 0)
            view.assert_called_once_with(finished, True)
            child.assert_called_once()
            self.assertEqual(log.call_args.args[1], beginning)
            clock.now.return_value = beginning
            self.assertEqual(rc.start("daily", True, True, beginning), 2)
            self.assertEqual(log.call_args.args[0]["review"]["reason"], "observation-date-or-source")
            self.assertEqual(child.call_count, 2)

    def test_clock_change_cannot_cross_receipt_or_report_window(self):
        thursday = TUESDAY.replace(day=24, hour=9, minute=59)
        with patch.object(rc, "datetime") as clock:
            for end in (thursday - timedelta(seconds=1), thursday + timedelta(days=1),
                        thursday + timedelta(minutes=1)):
                clock.now.return_value = end
                with self.assertRaises(ValueError):
                    rc.evaluation_time(thursday)

    @unittest.skipUnless(os.name == "nt", "Windows PowerShell mock")
    def test_operator_simulation(self):
        check = subprocess.run(["powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive",
                                "-File", str(HOME / "Test-Operator.ps1")],
                               capture_output=True, timeout=45, creationflags=subprocess.CREATE_NO_WINDOW)
        self.assertEqual(check.returncode, 0, check.stderr.decode(errors="replace")[:320])
        self.assertIn(b"SIMULATION_OK", check.stdout)
