import json
import shutil
import subprocess
import unittest
from price_freshness import decorate, is_price_page, notice_markup, SCRIPT, MARKER
from build_site import layout

STAMP = "2026-12-14T21:10:06.165975Z"
SITE = {"site_name": "fixture", "site_url": "https://example.invalid",
        "note_url": "https://note.com/example", "_price_data_updated_at": STAMP}


class PriceFreshnessTests(unittest.TestCase):
    def test_coverage_and_exemptions(self):
        for name in ("index.html", "categories.html", "comparisons.html", "deals.html",
                     "price-drops.html", "product-selector.html", "category-microsd.html",
                     "comparison-microsd-256gb.html"):
            self.assertTrue(is_price_page(name), name)
            page = layout(SITE, "test", "<h1>title</h1>", canonical_file=name)
            self.assertIn('id="price-freshness-notice"', page)
            self.assertIn("2026/12/15 06:10", page)
        for name in ("sim-optimizer.html", "charger-planner.html", "privacy.html",
                     "methodology.html", "../category-a.html", "feed.json", ""):
            self.assertFalse(is_price_page(name), name)
            self.assertEqual(decorate("unchanged", name, STAMP), "unchanged")

    def test_exact_insertion_preserves_original_links_and_text(self):
        original = '<html>' + MARKER + '<a href="https://example.invalid/">123円</a></main></html>'
        result = decorate(original, "deals.html", STAMP)
        self.assertEqual(result.replace(notice_markup(STAMP), "", 1), original)
        self.assertIn("取得時点の参考情報", result)
        self.assertIn("販売ページで最新価格", result)
        with self.assertRaises(ValueError):
            decorate(result, "deals.html", STAMP)
        with self.assertRaises(ValueError):
            decorate("missing main", "deals.html", STAMP)

    def test_unknown_timestamp_stays_truthful_without_javascript(self):
        for value in (None, "", "invalid", "2026-12-15T06:10:00", "<script>"):
            result = notice_markup(value)
            self.assertIn("取得日時未確認", result)
            self.assertNotIn('<time ', result)
            self.assertIn("購入前に販売ページ", result)
        # Historical two-tool layouts without a snapshot retain their old bytes.
        site = {k:v for k,v in SITE.items() if not k.startswith("_")}
        self.assertNotIn("price-freshness-notice", layout(site, "test", "<h1>title</h1>", canonical_file="index.html"))

    @unittest.skipUnless(shutil.which("node"), "Node not installed")
    def test_browser_clock_boundary_future_and_invalid_without_network(self):
        js = """
const vm=require('node:vm'), assert=require('node:assert/strict');
const script=JSON.parse(process.argv[1]);
function run(stamp,age,expected) {
 const status={textContent:'fallback'}, callbacks={};
 const start=Date.parse('2026-12-15T06:10:06+09:00');
 let now=start+age;
 const date={parse:Date.parse,now:()=>now};
 const notice={}, time={dateTime:stamp};
 const elements={'price-freshness-notice':notice,'price-freshness-time':time,'price-freshness-status':status};
 const document={getElementById:k=>elements[k],addEventListener:(k,fn)=>{callbacks[k]=fn}};
 const window={addEventListener:(k,fn)=>{callbacks[k]=fn},setInterval:fn=>{callbacks.tick=fn}};
 vm.runInNewContext(script,{Date:date,Number,document,window});
 assert.ok(status.textContent.includes(expected),status.textContent);
 return {status,advance:()=>{now=start+86400000;callbacks.tick();}};
}
const stamp='2026-12-15T06:10:06+09:00';
run(stamp,86400000-1,'リアルタイム');
run(stamp,86400000,'24時間以上');
run(stamp,-1,'確認できません');
run('bad',1,'確認できません');
const page=run(stamp,0,'リアルタイム');page.advance();
assert.ok(page.status.textContent.includes('24時間以上'));
"""
        subprocess.run([shutil.which("node"), "-e", js, json.dumps(SCRIPT)], check=True,
                       capture_output=True, text=True, encoding="utf-8")


if __name__ == "__main__":
    unittest.main()
