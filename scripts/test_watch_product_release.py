import json
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

from check_live_tools import Response
from watch_product_release import inspect, PRIOR_VERIFIED

NOW = datetime(2026, 12, 7, 2, 0, tzinfo=timezone.utc)
SOURCE = {"schemaVersion": 1, "collectedAt": "2026-12-06T21:10:00Z",
          "productsSha256": "a" * 64}
MARKER = {**SOURCE, "mode": "production"}

def response(marker):
    return Response(200, "application/json", json.dumps(marker))

class ProductReleaseWatchTests(unittest.TestCase):
    def test_delayed_schedule_checks_prior_release_without_calling_it_today(self):
        with patch("watch_product_release.inspect_current_snapshot", return_value={
                "feed.json": "READY", "home-data-source": "READY", "robots.txt": "READY"}) as live:
            for hour, minute in [(15, 0), (15, 39), (21, 9)]:
                now = NOW.replace(hour=hour, minute=minute)
                self.assertEqual(inspect(SOURCE, lambda _: response(MARKER), now,
                                         scheduled=True), PRIOR_VERIFIED)
                self.assertEqual(inspect(SOURCE, lambda _: self.fail("no fetch"), now),
                                 "SOURCE_NOT_TODAY")
            self.assertEqual(live.call_count, 3)
            for now in (NOW.replace(hour=21, minute=10), NOW.replace(day=8, hour=15)):
                self.assertEqual(inspect(SOURCE, lambda _: self.fail("no fetch"), now,
                                         scheduled=True), "SOURCE_NOT_TODAY")

    def test_overnight_mismatch_and_stale_data_still_fail(self):
        now = NOW.replace(hour=15, minute=39)
        stale = {**SOURCE, "collectedAt":"2026-12-06T15:39:00Z"}
        self.assertEqual(inspect(stale, lambda _:self.fail("no fetch"), now,
                                 scheduled=True), "SOURCE_NOT_TODAY")
        self.assertEqual(inspect(SOURCE, lambda _:response({**MARKER, "productsSha256":"b"*64}),
                                 now, scheduled=True), "LIVE_GENERATION_MISMATCH")
        with patch("watch_product_release.inspect_current_snapshot", return_value={"feed.json":"READY"}):
            self.assertEqual(inspect(SOURCE, lambda _:response(MARKER), now,
                                     scheduled=True), "LIVE_FEED_HOME_OR_ROBOTS_MISMATCH")

    def test_prior_day_never_resolves_or_creates_an_incident(self):
        from pathlib import Path
        workflow = (Path(__file__).resolve().parents[1] / ".github/workflows/free-tool-availability-watch.yml").read_text(encoding="utf-8")
        incident = workflow.split("Track one continuous product-release incident", 1)[1]
        guard = incident.split('if [ "$RESULT" = ' + PRIOR_VERIFIED + ' ]; then', 1)[1].split('fi', 1)[0]
        self.assertIn("exit 0", guard)
        self.assertLess(incident.index(PRIOR_VERIFIED), incident.index("gh issue"))

    def test_today_exact_marker_requires_visible_feed_home_robots(self):
        with patch("watch_product_release.inspect_current_snapshot", return_value={"feed.json":"READY","home-data-source":"READY","robots.txt":"READY"}) as check:
            self.assertEqual(inspect(SOURCE, lambda _:response(MARKER), NOW), "CURRENT_SOURCE_OBSERVED")
            check.assert_called_once()
        with patch("watch_product_release.inspect_current_snapshot", return_value={"feed.json":"FEED_NOT_CURRENT_SOURCE"}):
            self.assertEqual(inspect(SOURCE, lambda _:response(MARKER), NOW), "LIVE_FEED_HOME_OR_ROBOTS_MISMATCH")
    def test_distinguishes_missing_source_and_older_public_release(self):
        old = {**SOURCE, "collectedAt":"2026-12-05T21:10:00Z"}
        self.assertEqual(inspect(old, lambda _:self.fail("no fetch"), NOW), "SOURCE_NOT_TODAY")
        self.assertEqual(inspect(SOURCE, lambda _:response({**old,"mode":"production"}), NOW), "LIVE_RELEASE_BEHIND_SOURCE")
    def test_wrong_hash_future_and_http_failure_do_not_pass(self):
        for marker, expected in [
            ({**MARKER,"productsSha256":"b"*64}, "LIVE_GENERATION_MISMATCH"),
            ({**MARKER,"collectedAt":"2026-12-07T03:00:00Z"}, "LIVE_MARKER_INVALID_OR_UNAVAILABLE"),
            ({**MARKER,"mode":"preview"}, "LIVE_NOT_PRODUCTION")]:
            self.assertEqual(inspect(SOURCE, lambda _:response(marker), NOW), expected)
        self.assertEqual(inspect(SOURCE, lambda _:Response(404,"text/html",""), NOW), "LIVE_MARKER_UNAVAILABLE")

if __name__ == "__main__":
    unittest.main()
