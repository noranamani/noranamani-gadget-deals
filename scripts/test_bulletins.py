"""Isolated tests with generated RSS fixtures. Never contact publishers."""
from datetime import datetime, timedelta
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, Mock, patch
from io import StringIO

from insights import __main__ as cli, bulletins, signals, workspace
from insights.topics import RSS, TOPICS


NOW = datetime(2026, 12, 18, 14, tzinfo=signals.JST)
URL = "https://www.docomo.ne.jp/info/news_release/2026/12/17_00.html"
TITLES = {route: route for t in TOPICS.values() for route in t.routes}


def item(url=URL, text="Pixel 9a 発売開始 非公開", stamp="2026-12-17T10:00:00+09:00"):
    return (f'<item><title>{text}</title><link>{url}</link>'
            f'<dc:date>{stamp}</dc:date><description>Do not copy</description></item>')


def rdf(*items):
    return ('<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#" '
            'xmlns="http://purl.org/rss/1.0/" xmlns:dc="http://purl.org/dc/elements/1.1/">'
            '<channel><title>test</title></channel>' + "".join(items) + '</rdf:RDF>').encode()


def sample(text, now):
    raw = (f'<rss><channel><item><title>{text}</title>'
           f'<pubDate>{now:%a, %d %b %Y %H:%M:%S %z}</pubDate></item></channel></rss>').encode()
    return signals.observe(now, reader=lambda _: (raw, None, None))


class BulletinTests(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(d.name)
        for name in workspace.FOLDERS:
            (self.root / name).mkdir()

    def test_no_fetch_or_file_change_in_price_window(self):
        from argparse import Namespace

        with patch.object(cli, "datetime") as clock, patch.object(cli, "workspace") as access, \
                patch.object(cli, "bulletins") as reader:
            for hour, minute in ((6, 0), (6, 10), (6, 50), (7, 59)):
                clock.now.return_value = NOW.replace(hour=hour, minute=minute)
                for task in ("daily", "bulletins", "weekly", "measure"):
                    with self.assertRaisesRegex(ValueError, "price-priority"):
                        cli.run(Namespace(command=task))
            self.assertFalse(access.called or reader.called)

    def test_weekly_review_uses_local_files_only(self):
        with patch.object(signals, "build_opener") as network:
            report = workspace.plan(self.root, NOW, TITLES)[0]
        self.assertFalse(network.called)
        self.assertEqual(set(report["bulletins"]["feeds"].values()), {"not-run"})
        self.assertEqual(report["pastSevenDays"]["observedDays"], [])

    def test_official_locations_only_never_follow_links(self):
        opener = MagicMock()
        with patch.object(signals, "build_opener", return_value=opener):
            with self.assertRaises(KeyError):
                signals.fetch(None, source="https://example.net/")
            self.assertFalse(opener.open.called)
            response = opener.open.return_value.__enter__.return_value
            response.status = 200
            response.geturl.return_value = signals.FEEDS["product"]
            response.headers.get_content_type.return_value = "application/rdf+xml"
            response.read.return_value = rdf(item())
            signals.fetch(None, source="product")
            response.read.assert_called_once_with(signals.LIMIT // 4 + 1)
            self.assertEqual(opener.open.call_args.args[0].full_url, signals.FEEDS["product"])
            response.geturl.return_value = "https://example.net/"
            with self.assertRaises(ValueError):
                signals.fetch(None, source="product")
            self.assertEqual(response.read.call_count, 1)

    def test_untrusted_xmls_and_unusable_items_are_missing(self):
        for raw in (b"", b"<foo/>", rdf(), b"<!DOCTYPE test>" + rdf(item()), b"\x00", b"x" * 131073,
                    rdf(item("https://www.docomo.ne.jp.invalid/info/file.html")),
                    rdf(item(URL.replace("/info/", "/info/../"))), rdf(item(stamp="bad")),
                    rdf(item(stamp="2026-12-25T10:00:00+09:00"))):
            with self.subTest(length=len(raw)):
                row = bulletins.read_feed("product", NOW, reader=lambda *a, **k: (raw, None, None))
                self.assertIsNone(row["items"])
                self.assertFalse(row["facts"])

    def test_no_headline_or_untrusted_parameters_and_no_duplicate_credit(self):
        payload = rdf(item(URL + "?token=secret"), item(URL), item(URL + "#a"),
                      item("https://example.net/path"), item(URL, stamp="2021-01-01T00:00:00+09:00"))
        rows = bulletins.parse(payload, NOW)
        self.assertEqual((rows["items"], rows["skipped"], len(rows["facts"])), (5, 1, 1))
        self.assertEqual(rows["facts"][0]["models"], ["pixel 9a"])
        self.assertEqual(rows["facts"][0]["event"], "新製品")
        for word in ("非公開", "Do not copy", "secret", "#a", "example.net"):
            self.assertNotIn(word, str(rows))

    def test_day_cache_partial_failure_and_next_day_recovery(self):
        good = (rdf(item()), '"abc"', None)
        reader = Mock(side_effect=[TimeoutError("PRIVATE"), good, good, good])
        feeds, cached = workspace.bulletins(self.root, NOW, reader)
        self.assertEqual(cached, 0)
        self.assertEqual(feeds["product"]["status"], "unavailable")
        self.assertNotIn("PRIVATE", str(feeds))
        self.assertEqual(workspace.bulletins(self.root, NOW, reader), (feeds, 4))
        self.assertEqual(reader.call_count, 4)
        report, made = workspace.plan(self.root, NOW, TITLES, limit=2)
        items = report["bulletins"]["items"]
        self.assertEqual(len(items), 1)
        self.assertTrue(items[0]["manual"])
        self.assertIn("network", items[0]["channels"])
        self.assertFalse(report["bulletins"]["evidenceForDrafts"])
        self.assertFalse(made)
        recovered, _ = workspace.bulletins(self.root, NOW + timedelta(days=1), Mock(return_value=good))
        self.assertTrue(all(r["status"] == "ok" for r in recovered.values()))
        self.assertEqual(workspace.bulletin_review(self.root, NOW + timedelta(days=2))["items"], [])

    def test_same_device_announcement_has_two_sources_but_one_lead(self):
        product = "https://www.docomo.ne.jp/product/f53g/index.html"
        second = "https://www.docomo.ne.jp/info/news_release/2026/12/18_00.html"
        public = bulletins.read_feed("product", NOW, reader=Mock(return_value=(
            rdf(item(product, "F-53G 発売")), None, None)))
        press = bulletins.read_feed("news_release", NOW, reader=Mock(return_value=(
            rdf(item(URL, "F-53G 予約開始"), item(second, "F-53G 販売開始", "2026-12-18T12:00:00+09:00")),
            None, None)))
        rows = bulletins.consolidate({"product": public, "news_release": press})
        self.assertEqual(len(rows), 2)
        self.assertEqual(set(rows[1]["sources"]), {product, URL})
        self.assertEqual(set(rows[1]["channels"]), {"product", "news_release"})
        self.assertEqual(rows[0]["sources"], [second])

    def test_firmware_and_service_issues_only_prompt_human_review(self):
        link = "https://www.docomo.ne.jp/support/product_update/hr02/index.html"
        data = rdf(item(URL, "通信障害に関するお知らせ"), item(link, "ソフトウェア更新情報"))
        events = bulletins.consolidate({"support": bulletins.read_feed(
            "support", NOW, reader=Mock(return_value=(data, None, None)))})
        self.assertTrue(all(e["manual"] for e in events))
        self.assertIn(["hr02"], [e["models"] for e in events])

    def test_304_expires_without_changing_event_date(self):
        a = bulletins.read_feed("support", NOW, reader=Mock(return_value=(rdf(item()), '"etag"', None)))
        current = bulletins.read_feed("support", NOW + timedelta(days=1), a, Mock(return_value=None))
        expired = bulletins.read_feed("support", NOW + timedelta(days=30), a, Mock(return_value=None))
        self.assertEqual(a["facts"], current["facts"])
        self.assertEqual(expired["facts"], [])
        other = bulletins.read_feed("product", NOW, a, Mock(return_value=None))
        self.assertEqual(other["status"], "unavailable")

    def test_supplement_failure_never_raises_a_score(self):
        baseline = workspace.plan(self.root, NOW, TITLES)[0]["candidates"]
        workspace.bulletins(self.root, NOW, Mock(return_value=(rdf(item(text="USB-Cハブ 映らない")), None, None)))
        (self.root / "observations" / f"{NOW.date()}-product.json").write_text("{bad", encoding="ascii")
        data, _ = workspace.plan(self.root, NOW, TITLES)
        self.assertEqual(data["bulletins"]["feeds"]["product"], "invalid")
        self.assertEqual(data["candidates"], baseline)
        self.assertFalse(data["publishable"])
        reader = Mock()
        feeds, cached = workspace.bulletins(self.root, NOW, reader)
        self.assertEqual((cached, reader.call_count, feeds["product"]["status"]), (4, 0, "unavailable"))
        self.assertEqual(feeds["support"]["status"], "ok")

    def test_weekly_window_keeps_leads_not_old_points(self):
        for days in (7, 6, 4, 3):
            then = NOW - timedelta(days=days)
            label = "USB-Cハブ 映らない Pixel 9a" + (" 発熱" if days == 4 else "")
            record = sample(label, then)
            workspace.save(self.root / "observations" / f"{then.date()}.json", record)
        feed, week = workspace.weekly_signals(self.root, NOW)
        self.assertIsNone(feed)
        self.assertEqual((len(week["observedDays"]), len(week["missingDays"])), (3, 4))
        self.assertEqual(len(week["topics"]["hub-display"]["problemDays"]), 2)
        self.assertEqual(len(week["models"]["pixel 9a"]), 3)
        self.assertEqual(week["manual"], ["hub-display"])
        report = workspace.plan(self.root, NOW, TITLES)[0]
        score = next(c for c in report["candidates"] if c["topic"] == "hub-display")
        self.assertIsNone(score["trend"])
        self.assertIn("今回の関連語に安全審査が必要", score["reasons"])
        self.assertEqual(week["source"], RSS)

    def test_outage_is_not_a_signal_to_buy_a_new_plan(self):
        status = sample("ドコモ 通信障害", NOW)
        workspace.save(self.root / "observations" / f"{NOW.date()}.json", status)
        _, week = workspace.weekly_signals(self.root, NOW)
        self.assertEqual(week["networkAlertsForReview"], [str(NOW.date())])
        self.assertFalse(week["topics"])
        q = StringIO("Top queries,Clicks,Impressions\npovo 料金 通信障害,1,8\n")
        data = signals.read_queries(q, NOW.date() - timedelta(days=7), NOW.date() - timedelta(days=1), NOW.date())
        self.assertFalse(data["topics"])
        self.assertTrue(all(row["risk"] for row in data["leads"]))

    def test_misdated_rss_cannot_become_current(self):
        workspace.save(self.root / "observations" / f"{NOW.date()}.json", sample("USB-Cハブ", NOW - timedelta(days=1)))
        with self.assertRaises(ValueError):
            workspace.weekly_signals(self.root, NOW)
