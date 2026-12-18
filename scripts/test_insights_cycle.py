"""One-shot editorial round tests. All network endpoints and exports are fixtures."""
from datetime import timedelta, timezone
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from insights import measure, review, routine, signals, workspace
from scripts import test_insights as f
from scripts.test_bulletins import rdf, item

WEEK = f.WEEK + "ガジェット,2026-12-07,2026-12-13,2026-11-30,2026-12-06,検索表示,回,0,4\n"
SPAN = "2026-12-07,2026-12-13,"
PAGES = f.MEASURES + SPAN + "/sim-optimizer,unknown,sim_service_click,3\n"
SEARCH = ("実行ID,サイト,開始日,終了日,種類,順位,検索語句 / ページ,クリック,表示\n"
          "a,ガジェット,2026-12-07,2026-12-13,クエリ,1,USB-Cハブ HDMI 映らない 非公開,1,8\n"
          "b,ガジェット,2026-11-30,2026-12-06,クエリ,1,USB-Cハブ HDMI 映らない 非公開,1,5\n")


def feed(previous, *, source):
    return (f.rss("USB-Cハブ HDMI映らない") if source == "trends" else rdf(item())), None, None


class Rounds(f.StaticFixture):
    extra = {"category-usb-c-hub", "comparison-mobile-router-simfree"}

    def setUp(self):
        super().setUp()
        tmp = TemporaryDirectory(dir=self.root.parent)
        self.addCleanup(tmp.cleanup)
        self.private = Path(tmp.name)
        for name in workspace.FOLDERS:
            (self.private / name).mkdir()
        self.folder = self.private / "inputs"
        self.reports = self.private / "reports"
        cards = {k: f.example(k) for k in (f.KEY, "family-data")}
        cards[f.KEY]["lead"] = "ハブの出力条件を確認するテスト"
        pins = patch.dict(review.INPUTS, {k: review.fingerprint(k, v) for k, v in cards.items()}, clear=True)
        pins.start()
        self.addCleanup(pins.stop)
        for key, card in cards.items():
            workspace.save(self.folder / (key + ".json"), card)
        for name, value in (("weekly", WEEK), ("pages", PAGES), ("search", SEARCH)):
            (self.folder / (name + ".csv")).write_bytes(value.encode())
        self.reader = Mock(side_effect=feed)

    def daily(self, now=f.NOW, run=True):
        return routine.cycle(self.private, now, "daily", reader=self.reader, run=run)

    def weekly(self, limit=2, now=f.NOW, run=True):
        return routine.cycle(self.private, now, "weekly", self.root, limit, run, self.reader)

    def test_default_check_has_no_network_ledger_drafts_or_outputs(self):
        self.assertEqual(self.daily(run=False)["mode"], "check")
        self.assertEqual(self.weekly(run=False)["stages"]["made"], 0)
        self.reader.assert_not_called()
        self.assertEqual(workspace.inventory(self.private), {})
        self.assertEqual(list(self.reports.iterdir()), [])
        self.assertEqual(list((self.private / "observations").iterdir()), [])

    def test_daily_attempt_once_each_failure_isolated_next_day_independent(self):
        def temporary(previous, *, source):
            if source == "support":
                raise TimeoutError("DO_NOT_PRINT")
            return feed(previous, source=source)
        self.reader.side_effect = temporary
        first = self.daily()
        self.assertEqual(first["status"], "review")
        self.assertEqual(first["stages"]["support"], "unavailable")
        self.assertEqual(first["stages"]["trends"], "ok")
        self.assertNotIn("DO_NOT_PRINT", json.dumps(first))
        self.assertEqual(first, self.daily())
        self.assertEqual(self.reader.call_count, 5)
        self.reader.side_effect = feed
        self.assertEqual(self.daily(f.NOW + timedelta(days=1))["status"], "ok")
        self.assertEqual(self.reader.call_count, 10)

    def test_crash_after_request_does_not_repeat_and_prior_damage_is_local(self):
        obs = self.private / "observations"
        (obs / "2026-12-17.json").write_bytes(b"invalid")
        (obs / "2026-12-18-support.attempt").write_bytes(b"issued")
        state = self.daily()["stages"]
        self.assertEqual(state["trends"], "ok")
        self.assertEqual(state["support"], "unavailable")
        self.assertEqual(self.reader.call_count, 4)
        (obs / "2026-12-18.json").write_bytes(b"invalid")
        state = self.daily()["stages"]
        self.assertEqual(state["trends"], "invalid")
        self.assertEqual(state["product"], "ok")
        self.assertEqual(self.reader.call_count, 4)
        result = self.weekly()["stages"]
        self.assertEqual(result["topics"], "invalid")
        self.assertEqual(result["pages"], "done")

    def test_weekly_deduplication_private_claims_and_preserved_manual_reports(self):
        self.daily()
        old = self.reports / "2026-12-18-topics.json"
        old.write_bytes(b"existing")
        result = self.weekly()
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["stages"]["made"], 2)
        self.assertEqual(result["published"], 0)
        log = self.reports / "cycle-2026-W51-topics.json"
        payload = log.read_text(encoding="utf-8")
        self.assertNotIn("非公開", json.dumps(json.loads(payload)["payload"]["report"]["search"], ensure_ascii=False))
        self.assertEqual(json.loads(payload)["payload"]["report"]["problemImpressionChange"][f.KEY], 3)
        with patch.object(workspace, "plan", side_effect=AssertionError("duplicate")):
            again = self.weekly(now=f.NOW + timedelta(days=1))["stages"]
            self.assertEqual([again[k] for k in ("topics", "weekly", "pages")], ["kept"] * 3)
            self.assertEqual(again["made"], 0)
            self.assertEqual(self.weekly(limit=1)["status"], "review")
        self.assertEqual(len(workspace.inventory(self.private)), 2)
        self.assertEqual(old.read_bytes(), b"existing")
        self.assertEqual(self.reader.call_count, 5)
        self.assertEqual(self.weekly(now=f.NOW + timedelta(days=7))["stages"]["reviewsDue"], 1)
        self.assertEqual(len(workspace.inventory(self.private)), 2)

    def test_recover_measurements_without_replaying_drafts(self):
        self.daily()
        (self.folder / "weekly.csv").write_bytes(b"")
        (self.folder / "pages.csv").unlink()
        result = self.weekly(1)
        self.assertEqual(result["status"], "review")
        self.assertEqual(result["stages"]["weekly"], "invalid")
        self.assertEqual(result["stages"]["pages"], "missing")
        self.assertEqual(result["stages"]["made"], 1)
        (self.folder / "weekly.csv").write_bytes(WEEK.encode())
        (self.folder / "pages.csv").write_bytes(PAGES.encode())
        self.assertEqual(self.weekly(1)["status"], "ok")
        self.assertEqual(len(workspace.inventory(self.private)), 1)
        self.assertEqual(self.weekly(1)["stages"]["topics"], "kept")

    def test_draft_rename_survives_interruption_before_weekly_receipt(self):
        self.daily()
        persist = workspace.save

        def fail_topic_receipt(path, data):
            if path.name.endswith("-topics.json"):
                raise OSError("interrupted after draft")
            persist(path, data)

        with patch.object(workspace, "save", side_effect=fail_topic_receipt):
            self.assertEqual(self.weekly(1)["stages"]["topics"], "invalid")
        saved = workspace.inventory(self.private)
        self.assertEqual(len(saved), 1)
        recovered = self.weekly(1)
        self.assertEqual(recovered["status"], "ok")
        self.assertEqual(recovered["stages"]["made"], 0)
        self.assertEqual(workspace.inventory(self.private), saved)

    def test_scores_only_reject_undated_query_and_tampered_receipt(self):
        self.daily()
        (self.folder / "search.csv").write_bytes(f.GSC.encode())
        self.assertEqual(self.weekly(0)["stages"]["topics"], "invalid")
        (self.folder / "search.csv").unlink()
        result = self.weekly(0)
        self.assertEqual(result["stages"]["search"], "not-supplied")
        self.assertEqual(result["stages"]["made"], 0)
        log = self.reports / "cycle-2026-W51-topics.json"
        data = json.loads(workspace.read(log))
        data["payload"]["limit"] = 2
        workspace.save(log, data)
        self.assertEqual(self.weekly(2)["stages"]["topics"], "invalid")
        self.assertFalse(workspace.inventory(self.private))

    def test_site_problem_does_not_hide_valid_weekly_totals(self):
        (self.root / "robots.txt").write_bytes(b"Disallow: /")
        stage = self.weekly()["stages"]
        self.assertEqual((stage["site"], stage["weekly"], stage["topics"]), ("invalid", "done", "blocked"))
        self.assertEqual(workspace.inventory(self.private), {})

    def test_stale_exports_and_clock_guards(self):
        for invalid in [f.NOW.replace(hour=6), f.NOW.replace(hour=7, minute=59),
                        f.NOW.replace(tzinfo=None), f.NOW.astimezone(timezone.utc)]:
            with self.assertRaises(ValueError):
                self.daily(invalid)
        with self.assertRaises(ValueError):
            routine.cycle(self.private, f.NOW, "daily", site=self.root, run=True, reader=self.reader)
        with self.assertRaises(ValueError):
            self.weekly(3)
        self.reader.assert_not_called()
        later = self.weekly(now=f.NOW + timedelta(days=7))["stages"]
        self.assertEqual((later["weekly"], later["pages"]), ("invalid", "invalid"))
        self.assertGreater(later["referencesDue"], 0)
        self.assertNotIn("family-data", workspace.inventory(self.private))

    @patch.object(routine.sys, "platform", "win32")
    def test_system_drive_release_still_stops_before_measurement(self):
        system_disk = Mock()
        system_disk.resolve.return_value.drive = "C:"
        with self.assertRaisesRegex(ValueError, "local-release-required"):
            routine.cycle(self.private, f.NOW, "weekly", site=system_disk, limit=1, run=True, reader=self.reader)
        self.assertFalse(list(self.reports.iterdir()))
        self.reader.assert_not_called()

    def test_navigation_is_partitioned_and_never_treated_as_sales(self):
        current = SPAN + "/sim-optimizer,unknown,"
        csv = PAGES + current + "gadget_navigation,6\n" + current + "navigationToTool,1\n"
        csv += current + "navigationToComparison,3\n" + current + "navigationToCategory,2\n"
        csv += SPAN + "id-mapped/sim-optimizer,rakuten,confirmedYen,\n"
        rows = measure.page_rows(StringIO(csv), f.TITLES, f.TODAY)
        self.assertEqual(len(rows), 2)
        traffic = next(row for row in rows if row["audience"] == "unknown")["metrics"]
        self.assertEqual(traffic["navigationToComparison"], 3)
        self.assertNotIn("confirmedYen", traffic)
        self.assertIsNone(next(r for r in rows if r["audience"] == "rakuten")["metrics"]["confirmedYen"])
        with self.assertRaisesRegex(ValueError, "navigation-total"):
            measure.page_rows(StringIO(csv.replace("gadget_navigation,6", "gadget_navigation,4")), f.TITLES, f.TODAY)
