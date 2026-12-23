"""No network, credentials, real store URLs, or ad interaction."""
from datetime import datetime, timedelta, timezone
from statistics import median
from copy import deepcopy
from html.parser import HTMLParser
import shutil
import subprocess
import unittest

import build_site
import buying_cost as c
from affiliate_site_audit import _OutboundParser


NOW = datetime(2026, 12, 22, 21, 10, tzinfo=timezone.utc)
STAMP = NOW.isoformat().replace("+00:00", "Z")


def sample(prices=(1490, 1600, 1300, 1500, 1475, 1300, 1610), price=1500,
           category="usb-c-hub", code="fixture"):
    item = dict(price=price, baselinePrice=round(median(prices[-30:])), historySamples=len(prices) + 1,
                previousMin=min(prices[-30:]), code=code, categoryId=category, name="USB-C ハブ HDMI",
                reviewCount=11)
    today = NOW.date()
    history = {code: [{"price": v, "date": str(today - timedelta(days=len(prices)-i))}
                      for i, v in enumerate([*prices, price])]}
    return item, history


def markup(item, data):
    return c.observations(item["categoryId"], [item], data, STAMP, NOW)


class TestObservation(unittest.TestCase):
    def test_neither_today_nor_missing_days_count(self):
        item, data = sample()
        before = deepcopy((item, data))
        values = c.observed_prices(item, data, STAMP, NOW)
        self.assertEqual(values, (1490, 1600, 1300, 1500, 1475, 1300, 1610))
        result = markup(item, data)[0]
        self.assertIn("7回中4回", result)
        self.assertIn("1,300円", result)
        self.assertIn("200円高い", result)
        self.assertEqual(before, (item, data))
        data["fixture"][0]["date"] = str(NOW.date() - timedelta(days=30))
        self.assertEqual(len(c.observed_prices(item, data, STAMP, NOW)), 7)
        data["fixture"][0]["date"] = str(NOW.date() - timedelta(days=31))
        self.assertFalse(markup(item, data))

    def test_calendar_window_distinct_from_existing_median(self):
        item, data = sample(prices=[100] * 23 + [1300] * 7, price=1200)
        for i in range(23):
            data["fixture"][i]["date"] = str(NOW.date() - timedelta(days=60-i))
        result = markup(item, data)[0]
        self.assertIn("7回中0回", result)
        self.assertIn("1,300円", result)
        self.assertIn("100円低い", result)
        self.assertNotIn("最安", result)
        item, data = sample(prices=list(range(1000, 1080)))
        self.assertEqual(c.observed_prices(item, data, STAMP, NOW), tuple(range(1050, 1080)))

    def test_flat_tied_and_sparse_history(self):
        item, data = sample(prices=[1500] * 7)
        item["reviewCount"] = 1
        self.assertIn("全7回とも", markup(item, data)[0])
        self.assertIn("レビューが少ない", markup(item, data)[0])
        item, data = sample(prices=[1500] * 6 + [1550])
        self.assertIn("同額", markup(item, data)[0])
        self.assertFalse(markup(*sample(prices=[1500] * 6)))
        for history in (None, [], 0, "bad", {"fixture": 9}, {}):
            self.assertFalse(markup(item, history))

    def test_reject_mismatched_prices_and_invalid_rows(self):
        item, data = sample()
        for key, bad in (("baselinePrice", 999), ("price", 999), ("price", True), ("price", 0),
                         ("price", 1e4), ("historySamples", 7), ("previousMin", 1490),
                         ("code", None), ("name", ""), ("previousMin", None)):
            self.assertFalse(markup(dict(item, **{key: bad}), data), key)
        for index, bad in [(0, {}), (2, None), (4, data["fixture"][3]), (3, data["fixture"][5]),
                           (5, {"price": 1300, "date": "20261220"}),
                           (-1, {"price": 1500, "date": "2026-12-23"}),
                           (-1, {"price": 1500, "date": "bad"})]:
            invalid = deepcopy(data)
            invalid["fixture"][index] = bad
            self.assertFalse(markup(item, invalid))
        for value in (0, -2, False, "1300", 1300.0, 100000000):
            invalid = deepcopy(data)
            invalid["fixture"][2]["price"] = value
            self.assertFalse(markup(item, invalid))

    def test_freshness_and_utc_key(self):
        item, data = sample()
        for stamp in ("2026-12-23T06:10:00+09:00", STAMP):
            self.assertTrue(c.observed_prices(item, data, stamp, NOW+timedelta(hours=23, minutes=59)))
        for clock in (NOW-timedelta(seconds=1), NOW+timedelta(days=1), NOW.replace(tzinfo=None)):
            self.assertFalse(c.observed_prices(item, data, STAMP, clock))
        for stamp in (None, "", "2026-12-22", "2026-12-22T21:10:00", "2026-12-21T23:01:00Z"):
            self.assertFalse(c.observed_prices(item, data, stamp, NOW))

    def test_conservative_exclusions_and_category_scope(self):
        item, data = sample()
        for label in ("USB-C ハブ 3in1 ７ｉｎ１", "USB-C ハブ クーポン", "USBハブ 選べる",
                      "USB C ハブ タイプ選択", "USB-C 変換ケーブル"):
            self.assertFalse(markup(dict(item, name=label), data), label)
        for cat, label in [("microsd", "microSD 64GB/128GB"),
                           ("usb-charger", "USB充電器 65W 100W"),
                           ("car-charger", "車載USB充電器")]:
            self.assertFalse(markup(dict(item, name=label, categoryId=cat), data))
        self.assertFalse(markup(dict(item, saleEnd="2020-01-01 00:00"), data))
        self.assertFalse(markup(dict(item, saleStart="2099-01-01 00:00"), data))
        self.assertFalse(markup(dict(item, saleEnd="unknown"), data))
        self.assertFalse(c.observations("usb-c-hub", [item, item], data, STAMP, NOW))
        self.assertFalse(c.observations("microsd", [item], data, STAMP, NOW))

    def test_card_and_anchor_identity(self):
        item, data = sample()
        item.update(name='USB-C ハブ <b>" & ❄', url="https://example.invalid/item?test=1&no=2")
        note = markup(item, data)[0]
        def anchors(text):
            parser = _OutboundParser()
            parser.feed(text)
            parser.close()
            return parser.links
        original = build_site.product_card(item, placement="category-card")
        marked = build_site.product_card(item, placement="category-card", cost_record=note)
        self.assertEqual(marked.replace(note, ""), original)
        self.assertEqual(anchors(original), anchors(marked))
        self.assertEqual(len(anchors(marked)), 3)
        self.assertNotIn("<b>", marked)
        self.assertNotIn(note, build_site.product_card(item, placement="selector", cost_record=note))
        self.assertNotIn(note, build_site.product_card(item, placement="category-card",
                                                       cost_record=note, price_uncertain=True))

    def test_single_item_quote_omits_promotion_conditions_only_from_pilot(self):
        item, data = sample()
        for name in ("感謝祭P10倍", "台数限定特価", "２個目半額", "３点購入で１点無料",
                     "新店１０％ＯＦＦ", "900円引き", "Ｐ ５倍", "ポイント10倍",
                     "SALE期間中限定値下げ", "sALe【3in1】", "数量限定"):
            candidate = dict(item, name="USB-C ハブ " + name)
            self.assertFalse(markup(candidate, data), name)
            self.assertIn(name, build_site.product_card(candidate, placement="category-card"))
        for name in ("USB-C ハブ 3in1", "USBハブ 充電60% ON/OFF", "USB-C ハブ 2個セット",
                     "USB-C ハブ Salesman", "USBハブ 60Hz 3ポート"):
            self.assertTrue(markup(dict(item, name=name), data), name)

    def test_title_text_cannot_become_attributes_or_an_inferred_spec(self):
        for category, title, tag in (
                ("microsd", "microSD １２８ ＧＢ", "128GB"),
                ("microsd", "microSD 128GB/64GB", ""),
                ("microsd", "microSD 10GB/s 100MB/s", ""),
                ("usb-charger", "充電器 PD 65w / 65W", "65W"),
                ("usb-charger", "充電器 30W / 65W", ""),
                ("usb-charger", "充電器 10Wh", ""),
                ("usb-c-hub", 'ハブ ４-in-１" onfocus="1', "4in1"),
                ("usb-c-hub", "ハブ 3 USBポート 4K", ""),
                ("usb-c-hub", "ハブ 6in1 7in1", ""),
                ("other", "ハブ 6in1", "")):
            self.assertEqual(c.title_hint(category, title), tag)
        item, data = sample()
        result = markup(dict(item, name='USB-C ハブ 4in1" onfocus="bad'), data)[0]
        self.assertIn('data-cost-label="4in1"', result)
        self.assertNotIn("onfocus", result)

    def test_panel_has_no_destination_form_or_values_in_events(self):
        for key in c.PILOT:
            panel = c.panel(key)
            HTMLParser().feed(panel)
            for text in ("localStorage", "sessionStorage", "fetch(", "XMLHttpRequest", "sendBeacon",
                         "href=", "<form", "innerHTML", "affiliate_click", "http:", "https:"):
                self.assertNotIn(text, panel)
            self.assertEqual(panel.count("window.gtag("), 1)
            self.assertIn('window.gtag("event", "buying_cost_compared");', panel)
            self.assertIn("!counted && event && event.isTrusted", panel)
            self.assertIn('role="status"', panel)

    @unittest.skipUnless(shutil.which("node"), "Node required for JS checks")
    def test_difference_before_either_extra_is_known(self):
        check = r"""
        const assert=require("node:assert/strict");
        const {gapBeforeExtras:gap}=module.exports;
        const first=gap(2640, 2680, null);
        assert.match(first, /A が40円安い/);
        assert.match(first, /A の送料と別売品の合計が B より40円高いと総額は同じ、41円以上高いと B/);
        assert.doesNotMatch(first, /予算|無料/);
        assert.match(gap(2680,2640,2670), /B が40円安い/);
        assert.match(gap(2680,2640,2670), /B の送料と別売品の合計が A より40円高いと総額は同じ、41円以上高いと A/);
        assert.match(gap(2680,2640,2670), /A は商品代で予算を超えます。B は追加30円まで/);
        assert.match(gap(1,2,2), /2円以上高いと B .*A は追加1円まで.*B は追加費用がなければ/);
        assert.match(gap(123,123,null), /商品代は同額です。/);
        assert.doesNotMatch(gap(123,123,null), /安い|安く|1円/);
        assert.match(gap(123,123,0), /どちらも商品代だけで/);
        assert.match(gap(99999999,1,null), /99,999,999円以上高いと A/);
        """
        run = subprocess.run(["node", "-"], input=c.SCRIPT + "\n" + check, timeout=10,
                             capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(run.returncode, 0, run.stderr[:350])

    @unittest.skipUnless(shutil.which("node"), "Node required for JS checks")
    def test_production_js_math_and_formats(self):
        check = r"""
        const assert=require("node:assert/strict");
        const {amount, compare, threshold, caution}=module.exports;
        assert.equal(caution("65W","65W"), "");
        assert.equal(caution("", "128GB"), "");
        assert.match(caution("64GB", "128GB"), /A は64GB、B は128GB/);
        assert.match(threshold("A", 1000, 1700, 1500), /700円なら B と同額.*699円.*A.*500円以下/);
        assert.match(threshold("B", 1100, 1099, 1000), /B は商品代だけで A .*1円上回.*予算を超え/);
        assert.match(threshold("B", 1100, 1100, null), /0円なら A と同額/);
        assert.doesNotMatch(threshold("A", 1100, 1100, null), /安く|予算/);
        assert.match(threshold("A", 99, 100, 99), /1円なら B と同額.*0円まで.*0円以下/);
        assert.equal(amount(""),null);
        assert.equal(amount(" ５，０００ "),5000);
        assert.equal(amount("0"),0);
        assert.equal(amount("99,999,999"),99999999);
        for (const v of ["1,0","1.9","-4","1e3","Infinity","1 2","42円","100,000,000","000000000","?"])
          assert.ok(Number.isNaN(amount(v)),v);
        assert.match(compare(1579,1449,1500),/B が 130円.*予算内は B/);
        assert.match(compare(1449,1449,1449),/同額.*どちらも予算内/);
        assert.match(compare(1449,1500,1400),/A が 51円.*49円足りません/);
        assert.doesNotMatch(compare(10,10,null),/予算/);
        for (let x=0;x<10000;x++) {
          const a=100+(x*61)%3000,b=100+(x*53)%2800,limit=(x*961)%4000;
          const out=compare(a,b,limit);
          const hint=threshold("A",a,b,limit);
          const money=n=>n.toLocaleString("ja-JP")+"円";
          assert.ok(hint.includes(money(Math.abs(b-a))+(a>b?"上回":"なら")));
          assert.equal(hint.includes("安く"),a<b);
          assert.equal(hint.includes("予算"),limit<b);
          if(a<b) assert.ok(hint.includes(money(b-a-1)+"まで"));
          if(limit<b && a<=limit) assert.ok(hint.includes(money(limit-a)+"以下"));
          const valid=[a,b].filter(n=>n<=limit).length;
          assert.ok(out.includes(valid===2?"どちらも予算内":valid===0?"足りません":"だけ"));
          assert.ok(out.startsWith(a===b?"合計は同額":a<b?"A が":"B が"));
        }
        """
        run = subprocess.run(["node", "-"], input=c.SCRIPT + "\n" + check, timeout=30,
                             capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(run.returncode, 0, run.stderr[:350])
