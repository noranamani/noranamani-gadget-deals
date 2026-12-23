"""Synthetic weekly counts only. No external APIs, installed jobs or publishing."""
from datetime import date, timedelta
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from insights import measure, summary
from test_insights_decisions import decide, E, SUN, TODAY, weekly

TITLES = {"index": "", "guide-family-data": "", "guide-hub-display": "", "sim-optimizer": ""}
END = date(2026, 12, 27)
START = END - timedelta(days=6)


def rows(*lines, days=0):
    data = "start,end,page,audience,metric,value\n"
    for line in lines:
        data += f"{START - timedelta(days=days)},{END - timedelta(days=days)},{line}\n"
    return measure.page_rows(StringIO(data), TITLES, TODAY)


def view():
    return {"dateJST": str(TODAY), "decision": decide(weeks=weekly(), events=[E]),
            "weekly": {"state": "matched"}, "feedback": {},
            "pages": measure.coverage([], SUN - timedelta(days=6), SUN),
            "search": {"state": "no_matching_rows", "start": str(SUN - timedelta(days=6)), "end": str(SUN)},
            "actions": [{"topic": "family-data", "target": "guide-family-data",
                         "references": [{"reviewBefore": str(TODAY), "valid": False, "url": "private-url"}]}],
            "devices": {"unreviewed": ["private-device"]}, "noticesForReviewOnly": ["private-bulletin"]}


class Scopes(unittest.TestCase):
    def test_other_scopes_do_not_supply_canonical_page_measurements(self):
        samples = rows("account,rakuten,orders,0", "site,rakuten,orders,3", "note,rakuten,pending,1",
                       "property,unknown,organicSessions,4", "/sim-optimizer,owner,views,92",
                       "/guide-family-data,unknown,views,", "/index.html,unknown,views,4",
                       "campaign/guide_family_data,unknown,noteSessions,1",
                       "id-mapped/guide-family-data,rakuten,orders,1",
                       "/noranamani-gadget-deals/sim-optimizer,unknown,views,4")
        scope = measure.coverage(samples, START, END)
        self.assertEqual(scope["state"], "no_matching_rows")
        self.assertEqual(scope["rows"], 0)
        self.assertEqual(scope["groups"], dict.fromkeys(
            ("merchant-account", "merchant-site", "merchant-note", "property", "owner", "blank",
             "alias", "campaign", "mapped", "legacy"), 1))
        article = measure.article_week(samples, TITLES, START, END)["guides"]["guide-family-data"]
        self.assertEqual((article["status"], article["onPage"]), ("no-rows", []))
        self.assertEqual(article["merchant"][0]["metrics"], {"orders": 1})
        self.assertEqual(article["noteCampaign"][0]["metrics"], {"noteSessions": 1})

    def test_zero_is_observed_and_audience_or_alias_are_not_summed(self):
        sample = rows("/,unknown,views,0", "/,owner-excluded,views,0", "/index,unknown,views,5",
                      "/guide-family-data,unknown,impressions,0", "/,unknown,impressions,10",
                      "/guide-hub-display,unknown,impressions,", "/guide-hub-display,unknown,views,")
        scope = measure.coverage(sample, START, END)
        self.assertEqual(scope["state"], "matched")
        self.assertEqual((scope["rows"], scope["analyticsGroups"], scope["searchGroups"]), (3, 2, 2))
        self.assertEqual(scope["groups"], {"unknown": 2, "owner-excluded": 1, "alias": 1, "blank": 1})
        articles = measure.article_week(sample, TITLES, START, END)["guides"]
        self.assertEqual(articles["guide-family-data"]["status"], "observed")
        self.assertEqual(articles["guide-hub-display"]["status"], "no-rows")
        self.assertEqual(measure.coverage(sample, START - timedelta(days=7), END - timedelta(days=7))["groups"], {})
        with self.assertRaises(ValueError):
            measure.coverage(sample, START - timedelta(days=1), END)

    def test_gap_breaks_history_and_pre_release_paths_are_held(self):
        data = ("start,end,page,audience,metric,value\n"
                "2026-12-07,2026-12-13,/,unknown,views,0\n"
                "2026-12-14,2026-12-20,/,unknown,views,\n"
                "2026-12-21,2026-12-27,/,unknown,views,2\n")
        history = measure.page_rows(StringIO(data), TITLES, TODAY)
        self.assertEqual([r["consecutiveWeeks"] for r in history], [1, 0, 1])
        before = rows("/guide-family-data,unknown,views,1", days=7)
        self.assertEqual(measure.week_scope(before[0]), "unreleased")
        self.assertEqual(measure.coverage(before, START - timedelta(days=7), END - timedelta(days=7))["rows"], 0)


class Presentation(unittest.TestCase):
    def test_aggregates_only_separate_dates_and_labels(self):
        sample = rows("account,rakuten,rakutenClicks,99", "account,rakuten,orders,0", "account,rakuten,confirmedYen,")
        page = summary.render(view(), weekly(), sample, {})
        self.assertTrue(page.startswith(summary.HEADER))
        for text in ("default-src 'none'", "2026-12-27", "2027-01-10", "2027-01-14", "0/4週",
                     "確定額（円）</th><td>未取得", "発生注文</th><td>0", "Google検索表示0", "2週間以上前",
                     "要再確認", "該当する実測なし", "算出不可"):
            self.assertIn(text, page)
        for text in ("private-url", "private-device", "private-bulletin", "href=", "<script", "src=", "https:"):
            self.assertNotIn(text, page)

    def test_date_mismatch_invalid_decisions_and_html_escaping(self):
        data = view()
        data["weekly"] = {"state": "different_week"}
        data["decision"] = {"state": "invalid", "publishable": False, "nextReview": None}
        page = summary.render(data, weekly(89123), [], {})
        self.assertIn("判定を停止", page)
        self.assertIn("別の週", page)
        self.assertNotIn("89,123", page)
        self.assertNotIn("変更前後の比較", page)
        data = view()
        data["decision"]["nextReview"]["signal"] = '<script>alert("unsafe")</script>'
        page = summary.render(data, [], [], {})
        self.assertNotIn("<script", page)
        self.assertIn("&lt;script&gt;", page)
        data["decision"]["publishable"] = True
        with self.assertRaises(ValueError):
            summary.render(data, [], [], {})

    def test_atomic_replay_protects_unrelated_or_changed_files(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            directory = root / "reports"
            directory.mkdir()
            file = directory / "weekly-review.html"
            page = summary.render(view(), weekly(), [], {})
            summary.save(root, page)
            self.assertEqual(file.read_bytes(), page.encode())
            with patch.object(summary, "NamedTemporaryFile", side_effect=AssertionError("rewrote")):
                summary.save(root, page)
            summary.save(root, page + "\n")
            self.assertEqual(file.read_bytes(), (page + "\n").encode())
            file.write_bytes(b"other")
            with self.assertRaisesRegex(ValueError, "summary-target"):
                summary.save(root, page)
            self.assertEqual(file.read_bytes(), b"other")
            with self.assertRaises(ValueError):
                summary.save(root, "no marker")
            self.assertEqual(list(directory.iterdir()), [file])
