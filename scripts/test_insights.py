"""Offline fault injection for the private editorial pipeline. No live requests or real copy."""
from dataclasses import replace
from datetime import date, datetime, timedelta
from io import StringIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError

from insights import measure, prepress, review, signals, topics, workspace
from insights.render import DISCLOSURE, render
from insights.sitecheck import audit, canonical, valid_schema

NOW = datetime(2026, 12, 18, 13, tzinfo=signals.JST)
TODAY = NOW.date()
KEY = "hub-display"
TITLES = {route: route for t in topics.TOPICS.values() for route in t.routes}
START = date(2026, 12, 7)
END = date(2026, 12, 13)
GSC = "上位のクエリ,クリック数,表示回数,CTR,掲載順位\n"
WEEK = "サイト,対象開始,対象終了,比較開始,比較終了,指標,単位,今回,前回,差,増減率,状態\n"
MEASURES = "start,end,page,audience,metric,value\n"


def rss(*labels):
    return ("<rss><channel>" + "".join(
        "<item><title>" + label + "</title><pubDate>Thu, 17 Dec 2026 19:50:00 -0800</pubDate>"
        "<description>NEVER_CACHE</description></item>" for label in labels) + "</channel></rss>").encode()


def example(key=KEY):
    card = {field: "テスト用の項目" + str(i) for i, field in enumerate(sorted(review.FIELDS))}
    card["title"] = ("USB-CハブでHDMIが映らない時のテスト" if key == KEY else
                     "家族のpovoと楽天モバイルを比較するテスト")
    card["note_title"] = "別原稿の" + card["title"]
    card["scope"] = "・".join(review.SCOPES[key])
    card["links"] = ["比較ページを見る", "無料ツールを見る"]
    card["steps"] = [[f"設問その{i}", "確認する点", "次の手順へ", "ここで停止", ref]
                     for i, ref in enumerate(topics.TOPICS[key].refs)]
    if len(card["steps"]) == 3:
        card["steps"].append(["最後の設問", "条件の確認", "案内を見る", "次回に保留", "display"])
    return card


def queries(text, start=START, end=END):
    return signals.read_queries(StringIO(GSC + text), start, end, TODAY)


class Signals(unittest.TestCase):
    def test_official_feed_keeps_no_full_title_news_body_or_unrelated_word(self):
        x = signals.parse_rss(rss("USB-Cハブ HDMIが映らない 個人情報", "USB-Cハブ HDMIが映らない 別経路",
                                  "ＵＳＢ-Ｃハブ HDMIが映らない 個人情報", "関係なし", "iPhone 17 接続できない"), NOW)
        self.assertEqual(x["items"], 4)
        self.assertEqual(len(x["hits"]), 2)
        self.assertEqual(x["hits"][0]["topic"], KEY)
        self.assertTrue(x["hits"][0]["problem"])
        self.assertEqual(x["hits"][1]["models"], ["iphone 17"])
        self.assertEqual(x["hits"][1]["symptoms"], ["接続"])
        for s in ("NEVER_CACHE", "個人情報", "関係なし", "別経路"):
            self.assertNotIn(s, str(x))

    def test_broken_feed_is_not_zero(self):
        for data in (b"", b"<bad>", b"<!DOCTYPE foo>", b"\0", b"A" * (signals.LIMIT + 1),
                     b"<rss><channel/></rss>", b"<rss><channel><item/></channel></rss>",
                     rss("povo").replace(b"2026", b"2027")):
            with self.subTest(length=len(data)):
                item = signals.observe(NOW, reader=lambda _: (data, None, None))
                self.assertEqual(item["status"], "unavailable")
                self.assertIsNone(item["items"])

    def test_request_is_bounded_and_conditional(self):
        opener = Mock()
        opener.open.side_effect = HTTPError(topics.RSS, 304, "", {}, None)
        with patch.object(signals, "build_opener", return_value=opener):
            self.assertIsNone(signals.fetch({"etag": '"ok"', "modified": "abc\ninvalid"}))
        r = opener.open.call_args.args[0]
        self.assertEqual(r.full_url, topics.RSS)
        self.assertEqual(r.get_header("If-none-match"), '"ok"')
        self.assertIsNone(r.get_header("If-modified-since"))
        self.assertIsNone(r.get_header("Authorization"))
        self.assertLessEqual(opener.open.call_args.kwargs["timeout"], 15)
        self.assertIsNone(signals.NoRedirect().redirect_request(None, None, None, None, None, None))

    def test_timeout_and_304_do_not_refresh_old_hits(self):
        prior = signals.observe(NOW, reader=lambda _: (rss("USB-Cハブ 映らない"), '"x"', None))
        self.assertEqual(len(signals.recent_hits(prior, NOW)), 1)
        later = NOW + timedelta(days=3)
        self.assertFalse(signals.recent_hits(prior, later))
        cached = signals.observe(later, prior, lambda _: None)
        self.assertEqual(cached["status"], "unchanged")
        self.assertFalse(signals.recent_hits(cached, later))
        failed = signals.observe(NOW, prior, Mock(side_effect=TimeoutError("private")))
        self.assertNotIn("private", str(failed))
        self.assertIsNone(signals.change(failed, prior, NOW))
        self.assertFalse(signals.recent_hits(failed, NOW))

    def test_feed_membership_not_query_volume(self):
        first = signals.observe(NOW, reader=lambda _: (rss("povo2.0 比較"), None, None))
        next_day = NOW + timedelta(days=1)
        second = signals.observe(next_day, reader=lambda _: (rss("USB-Cハブ"), None, None))
        diff = signals.change(second, first, next_day)
        self.assertIn(KEY, diff["entered"])
        self.assertIn("family-data", diff["left"])
        self.assertFalse(second["hits"][0]["problem"])
        self.assertIsNone(signals.change(second, first, next_day + timedelta(days=1)))

    def test_gsc_only_aggregate_intents_one_export_no_reposts(self):
        label = "USB-Cハブ HDMIが映らない 例@example.invalid"
        group = queries(f"{label},1,10\n{label},1,10\nUSB-Cハブ,0,5\n無関係,0,1\n")
        self.assertEqual(group["rows"], 3)
        self.assertEqual(group["topics"][KEY]["impressions"], 15)
        self.assertEqual(group["topics"][KEY]["problemImpressions"], 10)
        self.assertNotIn("example", str(group))
        self.assertNotIn("無関係", str(group))
        self.assertEqual(queries("")["topics"], {})

    def test_risky_and_unknown_source_stay_separate(self):
        x = queries("USB-Cハブ 画面が映らない 発熱,1,40\nAirPods Pro 音が途切れる,0,1\n")
        self.assertIn(KEY, x["manual"])
        self.assertNotIn(KEY, x["topics"])
        self.assertIn("earbuds", x["topics"])
        self.assertTrue(any(e["risk"] for e in x["leads"]))
        self.assertEqual(topics.classify("車載 ワイヤレス充電 止まる")[0], "wireless")
        self.assertTrue(topics.classify("microSD 画像データ消失")[2])

    def test_sheet_period_and_site_filter(self):
        header = "実行ID,サイト,開始日,終了日,種類,順位,検索語句 / ページ,クリック,表示\n"
        a = "abc,ガジェット,2026-12-07,2026-12-13,query,1,povo 料金,0,8\n"
        b = a.replace("ガジェット", "他サイト")
        x = signals.read_queries(StringIO(header + b + a), START, END, TODAY)
        self.assertEqual(x["topics"]["family-data"]["impressions"], 8)
        with self.assertRaises(ValueError):
            signals.read_queries(StringIO(header + a + a.replace("abc", "xyz")), START, END, TODAY)

    def test_disallow_ambiguous_data_or_windows(self):
        for s in ("povo,1,3\npovo,2,4", "povo,-1,2", "povo,0,=cmd", "povo,0,"):
            with self.assertRaises(ValueError):
                queries(s)
        with self.assertRaises(ValueError):
            queries("", START, TODAY)
        with self.assertRaises(ValueError):
            signals.read_queries(StringIO("Top queries,Last 28 days clicks,Previous clicks\n"), START, END, TODAY)
        current = queries("povo 料金,1,7\n")
        old = queries("povo 月額,0,2\n", START - timedelta(days=7), END - timedelta(days=7))
        self.assertEqual(signals.compare_queries(current, old)["family-data"], 5)
        with self.assertRaises(ValueError):
            signals.compare_queries(current, current)


class Decisions(unittest.TestCase):
    def setUp(self):
        self.cards = {key: example(key) for key in review.SCOPES}
        pins = {k: review.fingerprint(k, c) for k, c in self.cards.items()}
        pin = patch.dict(review.INPUTS, pins, clear=True)
        pin.start()
        self.addCleanup(pin.stop)

    def ranking(self, feed=None, searches=None, cards=None, titles=TITLES, prior=()):
        return {x["topic"]: x for x in review.rank(NOW, feed, searches, self.cards if cards is None else cards,
                                                  titles, prior)}

    def test_support_does_not_mean_measured_search_demand(self):
        results = self.ranking()
        self.assertEqual(sum(x["eligible"] for x in results.values()), 2)
        self.assertEqual(results[KEY]["parts"], [8, 30, 20, 20])
        self.assertIsNone(results[KEY]["trend"])
        self.assertIsNone(results[KEY]["gsc"])
        self.assertFalse(any(t["eligible"] for t in self.ranking(cards={}).values()))

    def test_score_cap_and_hard_blocks(self):
        hot = signals.observe(NOW, reader=lambda _: (rss("USB-Cハブ 映らない", "USB-Cハブ 映らない 2"), None, None))
        search = queries("USB-Cハブ 映らない,9,120\n")
        self.assertEqual(self.ranking(hot, search)[KEY]["score"], 100)
        self.assertFalse(self.ranking(hot, search, prior=[KEY])[KEY]["eligible"])
        unsafe = queries("USB-Cハブ 映らない,9,120\nUSB-Cハブ 発熱,2,10\n")
        self.assertFalse(self.ranking(hot, unsafe)[KEY]["eligible"])
        cold = queries("USB-Cハブ 映らない,9,120\n", START - timedelta(days=28), END - timedelta(days=28))
        self.assertIsNone(self.ranking(searches=cold)[KEY]["gsc"])
        for key in ("power-split", "storage", "portable", "in-car", "wireless"):
            self.assertFalse(self.ranking()[key]["eligible"])

    def test_source_role_dates_scope_and_url_are_binding(self):
        ref = topics.SOURCES["dock"]
        for alt in (replace(ref, role="未許諾"), replace(ref, days=0),
                    replace(ref, reviewed=TODAY + timedelta(days=1)), replace(ref, url="https://invalid.test/x"),
                    replace(ref, url=topics.SOURCES["ports"].url),
                    replace(ref, url="https://www.elecom.co.jp/different")):
            with patch.dict(topics.SOURCES, dock=alt):
                self.assertFalse(self.ranking()[KEY]["eligible"])
                self.assertTrue(self.ranking()["family-data"]["eligible"])
        with patch.dict(topics.SOURCES, clear=True):
            self.assertFalse(self.ranking()[KEY]["eligible"])

    def test_unsafe_text_experience_prices_or_drift_stop(self):
        for bad in ("確認して初期化する", "バッテリー膨張", "自分で実測した", "絶対に買い", "今だけ5,000円",
                    "http://invalid.test/", "<script>bad()", "同じ同じ同じ", "別の条件を根拠なしで追加"):
            with self.assertRaises(ValueError):
                review.validate(KEY, {**self.cards[KEY], "why": bad}, TITLES, TODAY)
        for change in ({"approved": True}, {"scope": "型番不明です"}, {"title": "関係のないテーマについての記述"},
                       {"steps": []}, {"steps": [None] * 4}):
            with self.assertRaises(ValueError):
                review.validate(KEY, {**self.cards[KEY], **change}, TITLES, TODAY)
        self.cards[KEY]["steps"][0][-1] = "povo"
        self.assertFalse(self.ranking()[KEY]["eligible"])

    def test_edition_and_existing_intent(self):
        for t in ({**TITLES, "new": "USB-CハブのHDMIが映らない時の別タイトル"},
                  {**TITLES, "guide-hub-display": "以前のタイトル"}, {}):
            self.assertFalse(self.ranking(titles=t)[KEY]["eligible"])
        with self.assertRaises(ValueError):
            render(KEY, self.cards[KEY], TITLES, TODAY + timedelta(days=30))
        html = render(KEY, self.cards[KEY], TITLES, TODAY)["site.html"]
        self.assertIn("noindex,nofollow", html)
        self.assertIn(DISCLOSURE, html)
        self.assertNotIn("<script", html)
        self.assertNotIn("afl.rakuten", html)
        note = render(KEY, self.cards[KEY], TITLES, TODAY)["note.md"]
        self.assertNotIn("/guide-", note)
        self.assertIn("utm_source=note.com", note)
        self.assertNotIn("utm_", html)

    def make_root(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        for name in workspace.FOLDERS:
            (root / name).mkdir()
        for key, card in self.cards.items():
            workspace.save(root / "inputs" / f"{key}.json", card)
        return root

    def test_exclusion_immutable_attempt_and_next_day_recovery(self):
        root = self.make_root()
        with workspace.locked(root):
            with self.assertRaises(FileExistsError):
                with workspace.locked(root):
                    self.fail()
        reader = Mock(side_effect=[OSError("hidden"), (rss("povo"), None, None)])
        self.assertEqual(workspace.daily(root, NOW, reader)[0]["status"], "unavailable")
        self.assertTrue(workspace.daily(root, NOW, reader)[1])
        self.assertEqual(reader.call_count, 1)
        self.assertEqual(workspace.daily(root, NOW + timedelta(days=1), reader)[0]["status"], "ok")
        self.assertEqual(len(list((root / "observations").iterdir())), 2)

    def test_zero_cap_idempotence_week_rollover_and_tamper_stop(self):
        root = self.make_root()
        self.assertFalse(workspace.plan(root, NOW, TITLES)[1])
        with self.assertRaises(ValueError):
            workspace.plan(root, NOW, TITLES, limit=3)
        self.assertEqual(len(workspace.plan(root, NOW, TITLES, limit=1)[1]), 1)
        self.assertEqual(len(workspace.plan(root, NOW, TITLES, limit=2)[1]), 1)
        self.assertFalse(workspace.plan(root, NOW, TITLES, limit=2)[1])
        self.assertFalse(workspace.plan(root, NOW + timedelta(days=3), TITLES, limit=2)[1])
        self.assertEqual(workspace.verify(root, TITLES, TODAY), (2, []))
        self.assertEqual(workspace.verify(root, TITLES, TODAY + timedelta(days=7)), (2, ["family-data"]))
        saved = workspace.inventory(root)
        manifest = saved[KEY] / "review.json"
        original = json.loads(workspace.read(manifest))
        self.assertIsNone(original["ownerApproval"])
        self.assertFalse(original["publishable"])
        workspace.save(manifest, {**original, "ownerApproval": True})
        self.assertEqual(workspace.verify(root, TITLES, TODAY)[1], [KEY])
        workspace.save(manifest, original)
        (saved[KEY] / "site.html").write_bytes(b"altered")
        self.assertEqual(workspace.verify(root, TITLES, TODAY)[1], [KEY])
        self.assertFalse(workspace.plan(root, NOW, TITLES, limit=2)[1])
        self.assertEqual((saved[KEY] / "site.html").read_bytes(), b"altered")

    def test_one_bad_input_does_not_halt_the_other_or_create_price_files(self):
        root = self.make_root()
        (root / "inputs" / (KEY + ".json")).write_bytes(b"not json")
        report, made = workspace.plan(root, NOW, TITLES, limit=2)
        self.assertFalse(report["publishable"])
        self.assertEqual(made, ["family-data"])
        self.assertIsNone(report["trends"])
        self.assertFalse((root / "docs").exists())
        self.assertFalse((root / "data").exists())

    def test_refuse_repo_and_unknown_paths(self):
        with self.assertRaises(ValueError):
            workspace.workspace(Path(__file__).resolve().parents[1])
        root = self.make_root()
        (root / "reviews" / "unexpected").mkdir()
        with self.assertRaises(ValueError):
            workspace.inventory(root)


class Measurement(unittest.TestCase):
    def test_rolling_windows_are_not_combined_and_no_row_is_not_zero(self):
        base = "ガジェット,2026-12-07,2026-12-13,2026-11-30,2026-12-06,"
        other = "ガジェット,2026-12-04,2026-12-10,2026-11-27,2026-12-03,"
        data = WEEK + base + "検索表示,回,0,4\n" + base + "検索クリック,回,0,1\n"
        data += base + "商品リンククリック,件,,0\n" + other + "検索表示,回,5,3\n"
        data += base.replace("ガジェット", "別") + "検索表示,回,99,99\n"
        groups = measure.weekly(StringIO(data), TODAY)
        self.assertEqual(groups["otherWindowsNotSummed"], 2)
        now, old = groups["weeks"]
        self.assertIsNone(now["values"]["affiliate_click"])
        self.assertEqual(old["values"]["affiliate_click"], 0)
        self.assertIsNone(now["ctr"])
        self.assertEqual(old["ctr"], .25)
        with self.assertRaises(ValueError):
            measure.weekly(StringIO(data + base + "検索表示,回,22,4"), TODAY)

    def test_no_implicit_sales_or_owner_exclusion(self):
        span = "2026-11-16,2026-12-13,"
        data = MEASURES + span + "/sim-optimizer,unknown,sim_service_click,3\n"
        data += span + "account,rakuten,confirmedYen,\n" + span + "/sim-optimizer,owner,sim_service_click,1\n"
        rows = measure.page_rows(StringIO(data), TITLES, TODAY)
        self.assertEqual(len(rows), 3)
        self.assertIsNone(next(r for r in rows if r["audience"] == "rakuten")["metrics"]["confirmedYen"])
        for r in rows:
            if r["audience"] != "rakuten":
                self.assertEqual(list(r["metrics"]), ["sim_service_click"])
                self.assertEqual(r["consecutiveWeeks"], 0)
        for row in ("account,unknown,orders,1", "/sim-optimizer,rakuten,confirmedYen,30",
                    "/sim-optimizer?personal,unknown,views,1", "id-mapped/bad,rakuten,pending,2",
                    "https://invalid.test/,unknown,views,1", "/sim-optimizer,unknown,views,=1"):
            with self.assertRaises(ValueError):
                measure.page_rows(StringIO(MEASURES + span + row), TITLES, TODAY)

    def test_old_and_current_paths_keep_their_own_metrics(self):
        span = "2026-11-20,2026-12-17,"
        data = MEASURES
        for path in ("/", "/index.html", "/noranamani-gadget-deals", "/noranamani-gadget-deals/",
                     "/noranamani-gadget-deals/index.html", "/sim-optimizer", "/noranamani-gadget-deals/sim-optimizer.html"):
            data += span + path + ",unknown,activeUsers,1\n"
        data += span + topics.SITE + "/sim-optimizer,unknown,affiliate_click,0\n"
        data += span + "/noranamani-gadget-deals/sim-optimizer.html,unknown,affiliate_click,1\n"
        data += span + "property,unknown,activeUsers,2\n"
        rows = measure.page_rows(StringIO(data), {**TITLES, "index": "Home"}, TODAY)
        self.assertEqual(len(rows), 8)
        self.assertEqual(sum(r["page"] == "index" for r in rows), 5)
        by_path = {r["observedPath"]: r for r in rows}
        self.assertEqual(by_path[None]["metrics"], {"activeUsers": 2})
        self.assertEqual(by_path["/sim-optimizer"]["metrics"]["affiliate_click"], 0)
        old = by_path["/noranamani-gadget-deals/sim-optimizer.html"]
        self.assertEqual((old["pathFamily"], old["metrics"]["affiliate_click"]), ("legacy-path", 1))
        self.assertIn("ホスト名", old["review"])

    def test_one_property_total_per_window_never_imputes_pages(self):
        data = MEASURES
        for start in ("2026-09-19", "2026-11-20"):
            data += start + ",2026-12-17,property,unknown,directSessions,8\n"
            data += start + ",2026-12-17,property,unknown,noteSessions,\n"
            data += start + ",2026-12-17,property,unknown,legacyReferralSessions,3\n"
            data += start + ",2026-12-17,property,unknown,product_selector_used,2\n"
            data += start + ",2026-12-17,/sim-optimizer,unknown,views,3\n"
        rows = measure.page_rows(StringIO(data), TITLES, TODAY)
        self.assertEqual(len(rows), 4)
        for row in rows:
            if row["page"] == "property":
                self.assertIsNone(row["metrics"]["noteSessions"])
                self.assertEqual(row["metrics"]["directSessions"], 8)
                self.assertIsNone(row["observedPath"])
            else:
                self.assertEqual(row["metrics"], {"views": 3})
        with self.assertRaises(ValueError):
            measure.page_rows(StringIO(data + "2026-11-20,2026-12-17,property,unknown,directSessions,9\n"), TITLES, TODAY)

    def test_legacy_window_is_not_history_for_the_new_path(self):
        data = MEASURES
        for n in range(4):
            offset = timedelta(days=7 * n)
            prefix = "/noranamani-gadget-deals" if n >= 2 else ""
            data += f"{START - offset},{END - offset},{prefix}/sim-optimizer,unknown,views,3\n"
        groups = measure.page_rows(StringIO(data), TITLES, TODAY)
        self.assertEqual([row["consecutiveWeeks"] for row in groups], [1, 2, 1, 2])

    def test_only_allowlisted_routes_without_identifiers_or_sales(self):
        span = "2026-11-20,2026-12-17,"
        for path in ("/noranamani-gadget-deals-other/", "//sim-optimizer", "/.html",
                     "/noranamani-gadget-deals/%2fsim-optimizer", "/noranamani-gadget-deals/../sim-optimizer",
                     "/noranamani-gadget-deals/other.html", "/noranamani-gadget-deals//sim-optimizer",
                     "/noranamani-gadget-deals/sim-optimizer.html?secret", "/sim-optimizer#personal",
                     topics.SITE + ".invalid/sim-optimizer", topics.SITE + "@example.org/sim-optimizer"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                measure.page_rows(StringIO(MEASURES + span + path + ",unknown,views,1"), TITLES, TODAY)
        for invalid in ("property,rakuten,confirmedYen,8", "property,unknown,orders,1",
                        "property,unknown,landingSessions,8", "/sim-optimizer,unknown,directSessions,8",
                        "/noranamani-gadget-deals/sim-optimizer.html,rakuten,orders,1"):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                measure.page_rows(StringIO(MEASURES + span + invalid), TITLES, TODAY)
        with self.assertRaises(ValueError):
            measure.page_rows(StringIO(MEASURES + "20261120,2026-12-17,property,unknown,sessions,1"), TITLES, TODAY)

    def test_four_week_review_is_advisory_and_not_a_projection(self):
        data = MEASURES
        for n in range(4):
            offset = timedelta(days=7 * n)
            data += f"{START - offset},{END - offset},/sim-optimizer,unknown,impressions,0\n"
        groups = measure.page_rows(StringIO(data), TITLES, TODAY)
        self.assertEqual(groups[-1]["consecutiveWeeks"], 4)
        self.assertIn("登録", groups[-1]["review"])


class StaticFixture(unittest.TestCase):
    extra = set()

    def setUp(self):
        # The Windows runner's ordinary TEMP can be on the system disk.
        # Keep the synthetic site on the same drive as the checked-out tests.
        tmp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1])
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.names = ["index", *sorted(topics.TOOLS | self.extra)]
        links = "".join(f'<a href="{n}.html#top">link</a>' for n in self.names)
        for n in self.names:
            obj = {"@context": "https://schema.org", "@type": "WebApplication", "url": canonical(n),
                   "name": n, "isAccessibleForFree": True, "offers": {"price": 0, "priceCurrency": "JPY",
                                                                     "@type": "Offer"}}
            ld = f'<script type="application/ld+json">{json.dumps(obj)}</script>' if n != "index" else ""
            body = f'<title>{n}</title><link rel="canonical" href="{canonical(n)}">{ld}'
            body += '<meta name="viewport" content="width=device-width">'
            body += f'<meta name="description" content="{n}"><main><h1 id="top">{n}</h1>{links}</main>'
            (self.root / (n + ".html")).write_text(body, encoding="utf-8")
        (self.root / "robots.txt").write_text(
            f"User-agent: *\nAllow: /\nSitemap: {topics.SITE}/sitemap.xml\n", encoding="utf-8")
        refs = "".join(f"<url><loc>{canonical(n)}</loc></url>" for n in self.names)
        (self.root / "sitemap.xml").write_text(
            f'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{refs}</urlset>', encoding="utf-8")


class StaticAudit(StaticFixture):
    def test_reviewed_404_is_not_a_search_page_and_other_404_documents_fail(self):
        from missing_page import CONTENT
        old = audit(self.root)
        page = self.root / "404.html"
        page.write_bytes(CONTENT)
        self.assertEqual(audit(self.root), old)
        page.write_bytes(CONTENT.replace(b"noindex", b"index"))
        with self.assertRaisesRegex(ValueError, "error-document"):
            audit(self.root)

    def test_invalid_fragment_canonical_unlisted_page_duplicate_title_and_schema(self):
        self.assertEqual(audit(self.root)["links"], 16)
        for file, before, after in (
                ("index.html", 'id="top"', 'id="other"'), ("index.html", "sim-optimizer.html", "unknown.html"),
                ("index.html", "canonical", "alternate"), ("index.html", "<title>index", "<title>sim-optimizer"),
                ("sim-optimizer.html", '"price": 0', '"price": 2'), ("sitemap.xml", "sim-optimizer", "guide-new"),
                ("robots.txt", "Allow: /", "Disallow: /")):
            page = self.root / file
            original = page.read_text(encoding="utf-8")
            with self.subTest(file=file, before=before):
                page.write_text(original.replace(before, after), encoding="utf-8")
                with self.assertRaises(ValueError):
                    audit(self.root)
                page.write_text(original, encoding="utf-8")

    def test_breadcrumb_cannot_point_outside_statics(self):
        obj = {"@context": "https://schema.org", "@type": "BreadcrumbList",
               "itemListElement": [{"@type": "ListItem", "name": "Home", "position": 1, "item": canonical("index")},
                                   {"@type": "ListItem", "name": "Here", "position": 2, "item": "unlisted"}]}
        self.assertFalse(valid_schema(obj, canonical("index"), {canonical("index")}))


class ArticleProof(StaticFixture):
    extra = {"category-usb-c-hub", "comparison-mobile-router-simfree"}

    def setUp(self):
        super().setUp()
        tmp = tempfile.TemporaryDirectory(dir=self.root.parent)
        self.addCleanup(tmp.cleanup)
        self.private = Path(tmp.name)
        for name in workspace.FOLDERS:
            (self.private / name).mkdir()
        self.cards = {k: example(k) for k in (KEY, "family-data")}
        self.cards[KEY]["lead"] = "ハブの出力条件を確認するテスト"
        pins = patch.dict(review.INPUTS, {k: review.fingerprint(k, v) for k, v in self.cards.items()}, clear=True)
        pins.start()
        self.addCleanup(pins.stop)
        for key, card in self.cards.items():
            workspace.save(self.private / "inputs" / (key + ".json"), card)
        self.audit = audit(self.root)
        _, made = workspace.plan(self.private, NOW, self.audit["titles"], limit=2)
        self.assertCountEqual(made, self.cards)
        self.saved = workspace.inventory(self.private)

    def run_proof(self, day=TODAY, keys=None):
        return prepress.proof(self.private, self.root, self.audit, day, keys)

    def test_four_separate_unapproved_views_and_exact_rollback(self):
        original = prepress.snapshot(self.root)
        name, manifest = self.run_proof()
        folder = self.private / "reports" / name
        self.assertEqual(len({row["readerSha256"] for row in manifest["drafts"]}), 4)
        self.assertFalse(manifest["publishable"])
        self.assertTrue(all(row["ownerApproval"] is None for row in manifest["drafts"]))
        self.assertEqual(manifest["simulation"]["trial"]["sitemap"], len(self.names) + 2)
        self.assertEqual(manifest["simulation"]["trial"]["structured"]["BreadcrumbList"], 2)
        self.assertTrue(manifest["simulation"]["rollbackByteMatch"])
        self.assertEqual(original, prepress.snapshot(self.root))
        self.assertEqual(len(manifest["previews"]), 5)
        for file, digest in manifest["previews"].items():
            text = (folder / file).read_bytes().decode()
            self.assertIn(prepress.ROBOTS, text)
            self.assertNotIn("<script", text)
            self.assertFalse(any(":" in target for target in prepress.Page(text).hrefs))
            self.assertEqual(prepress.digest(text), digest)
        self.assertEqual(self.run_proof(), (name, manifest))
        self.assertEqual(workspace.verify(self.private, self.audit["titles"], TODAY), (2, []))
        self.assertFalse((folder / "sitemap.xml").exists())

    def test_change_to_view_is_not_overwritten(self):
        folder, _ = self.run_proof()
        page = self.private / "reports" / folder / "index.html"
        page.write_bytes(b"manual change")
        with self.assertRaisesRegex(ValueError, "proof-changed"):
            self.run_proof()
        self.assertEqual(page.read_bytes(), b"manual change")

    @patch("insights.workspace.sleep")
    def test_windows_sharing_retry_is_bounded_and_does_not_replace(self, pause):
        error = PermissionError("sharing")
        error.winerror = 32
        stage, target = Mock(), self.private / "reports" / "new"
        stage.rename.side_effect = [error, None]
        workspace.finish_folder(stage, target)
        self.assertEqual(stage.rename.call_count, 2)
        pause.assert_called_once_with(.05)
        stage.rename.side_effect = error
        with self.assertRaises(PermissionError):
            workspace.finish_folder(stage, target)
        self.assertEqual(stage.rename.call_count, 6)
        target.mkdir()
        with self.assertRaises(FileExistsError):
            workspace.finish_folder(stage, target)
        self.assertEqual(stage.rename.call_count, 6)

    def test_unknown_duplicate_selection_and_draft_tampering(self):
        for keys in ([], ["../other"], [KEY, KEY]):
            with self.subTest(keys=keys), self.assertRaisesRegex(ValueError, "proof-selection"):
                self.run_proof(keys=keys)
        (self.saved[KEY] / "note.md").write_bytes(b"edited")
        with self.assertRaisesRegex(ValueError, "modified draft"):
            self.run_proof()
        self.assertFalse(list((self.private / "reports").glob("proof-*")))

    def test_source_expiry_does_not_prevent_independent_proof(self):
        boundary = TODAY + timedelta(days=7)
        with self.assertRaisesRegex(ValueError, "evidence-required"):
            self.run_proof(day=boundary)
        _, m = self.run_proof(day=boundary, keys=[KEY])
        self.assertEqual([row["medium"] for row in m["drafts"]], ["site", "note"])
        self.assertEqual(m["simulation"]["trial"]["pages"], len(self.names) + 1)
        with self.assertRaisesRegex(ValueError, "evidence-required"):
            self.run_proof(day=TODAY + timedelta(days=30), keys=[KEY])

    def test_ambiguous_template_is_not_an_insertion_point(self):
        source = self.root / "sim-optimizer.html"
        data = source.read_bytes() + b"</main>"
        source.write_bytes(data)
        with self.assertRaisesRegex(ValueError, "ambiguous-marker"):
            self.run_proof()
        self.assertFalse(list((self.private / "reports").glob("proof-*")))
        self.assertEqual(source.read_bytes(), data)

    def test_existing_description_duplicate_is_rejected_in_combined_site(self):
        source = self.root / "index.html"
        source.write_bytes(source.read_bytes().replace(b'content="index"',
                           f'content="{self.cards[KEY]["lead"]}"'.encode()))
        self.audit = audit(self.root)
        with self.assertRaisesRegex(ValueError, "description"):
            self.run_proof()
        self.assertFalse(list((self.private / "reports").glob("proof-*")))

    def test_rehearse_reader_in_existing_template_with_navigation_and_disclosure(self):
        import build_site
        import cloudflare_preview as cf

        for key, card in self.cards.items():
            files = workspace.verified_copy(self.saved[key], key, card, self.audit["titles"], TODAY)
            candidate, note = prepress.proposal(key, files, card["title"])
            parts = prepress.layout_inputs(key, candidate)
            with patch.object(build_site, "load", side_effect=[[], {"ga4_measurement_id": "G-TEST000"}]):
                html = build_site.layout({"site_url": cf.LEGACY, "_planner_built": True}, **parts)
            name = "guide-" + key + ".html"
            self.assertIn(f'href="{cf.LEGACY}/{name}"', html)
            self.assertEqual(html.count('gtag("config",'), 1)
            self.assertEqual(html.count('"gadget_navigation"'), 1)
            self.assertIn(DISCLOSURE, html)
            self.assertIn(DISCLOSURE, note)
            self.assertNotIn("afl.rakuten.co.jp/", note)
            self.assertEqual(len(prepress.Page(cf.navigation_metadata(name, html)).schemas), 1)
            self.assertNotIn("guide-" + key, note)
            for bad in (files["site.html"], candidate.replace("<main>", "<main><form></form>")):
                with self.assertRaises(ValueError):
                    prepress.layout_inputs(key, bad)

    def test_approved_input_changed_between_read_and_rehearsal(self):
        source = self.root / "index.html"
        source.write_bytes(source.read_bytes().replace(b"<title>index", b"<title>review-edited"))
        with self.assertRaisesRegex(ValueError, "changed-site"):
            self.run_proof()
