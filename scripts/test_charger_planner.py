"""Offline tests of the exact calculation code embedded in the HTML."""
import json
import re
import shutil
import subprocess
import unittest

import build_site
import charger_planner as planner
import check_live_tools as live
import watch_free_tools as watch
from test_live_tools import ID, snapshots


class PlannerTests(unittest.TestCase):
    def test_budget_shortcut_requires_comparable_chargers(self):
        for available in (False, True):
            page = planner.planner_page({"usb-charger"}, set(), charger_offers=available)
            self.assertEqual('href="product-selector.html#from-planner"' in page, available)
            self.assertEqual('href="product-selector.html"' in page, not available)
            self.assertNotIn("product-selector.html?", page)

    def test_home_shortcuts_are_local_and_legacy_layout_remains_independent(self):
        html = build_site.home_quick_tools()
        self.assertEqual(re.findall(r'href="([^"]+)"', html), [
            "product-selector.html", planner.FILENAME, "price-drops.html", "sim-optimizer.html"])
        self.assertNotIn("data-affiliate", html)
        self.assertNotIn("<script", html)
        legacy = build_site.layout({}, "確認", "<h1>過去のデータ</h1>",
                                   active_page="home", canonical_file="index.html")
        self.assertNotIn(planner.FILENAME, legacy)
        self.assertNotIn("home-tools", legacy)

    def test_output_does_not_depend_on_prices_or_future_comparisons(self):
        empty = planner.planner_page(set(), set())
        self.assertNotIn("category-usb-charger.html", empty)
        self.assertNotIn("comparison-usb-charger-", empty)
        self.assertIn("product-selector.html", empty)
        single = planner.planner_page({"usb-charger"}, {"usb-charger-65w"})
        self.assertIn("category-usb-charger.html", single)
        self.assertIn("comparison-usb-charger-65w.html", single)
        self.assertNotIn("comparison-usb-charger-100w.html", single)

    def test_metadata_and_contextual_links(self):
        site = {"site_url": "https://example.invalid"}
        page = build_site.layout(site, planner.TITLE, planner.planner_page(set(), set()),
                                 planner.DESCRIPTION, active_page="charger-planner",
                                 canonical_file=planner.FILENAME, page_css=planner.STYLE)
        payload = json.loads(re.search(r'<script type="application/ld\+json">(.*?)</script>', page, re.S)[1])
        self.assertEqual(payload["applicationCategory"], "UtilitiesApplication")
        self.assertEqual(payload["url"], site["site_url"] + "/" + planner.FILENAME)
        self.assertEqual(payload["offers"]["price"], 0)
        self.assertEqual(page.count("<h1"), 1)
        self.assertIn('<h1 id="page-heading" tabindex="-1">', page)
        self.assertEqual(page.count('inputmode="decimal"'), 8)
        self.assertIn('aria-live="polite"', page)
        for cat in ("usb-charger", "usb-c-cable", "mobile-router"):
            category = build_site.layout(site, "比較", "<section></section>", active_category_id=cat)
            self.assertEqual("必要なワット数を計算する" in category, cat != "mobile-router")

    def test_only_one_fixed_event_and_no_input_transport(self):
        markup = planner.planner_page({"usb-charger"}, {"usb-charger-100w"})
        self.assertNotIn("<form", markup)
        self.assertEqual(re.findall(r"window\.gtag\((.*?)\)", planner.SCRIPT),
                         ['"event", "charger_planner_used"'])
        for token in ("fetch(", "XMLHttpRequest", "sendBeacon", "localStorage", "sessionStorage",
                      "document.cookie", "location.", "innerHTML", "dataLayer", "FormData"):
            self.assertNotIn(token, planner.SCRIPT)

    def test_watch_works_for_legacy_and_for_new_release_without_mixing(self):
        rows = snapshots()
        site = {"site_url": live.SITE_URL}
        self.assertNotIn('href="charger-planner.html"', build_site.layout(
            site, "旧版", "", active_page="product-selector", canonical_file="product-selector.html"))
        for check in (live.inspect_site, watch.inspect_availability):
            self.assertNotIn(live.PLANNER, check(rows.__getitem__, ID))
        home = rows["index.html"].body + '<a href="charger-planner.html">W</a>'
        rows["index.html"] = live.Response(200, "text/html", home)
        self.assertEqual(live.inspect_site(rows.__getitem__, ID)[live.PLANNER],
                         "PLANNER_DISCOVERY_MISMATCH")
        sitemap = rows["sitemap.xml"].body.replace("</urlset>", "<loc>" + live.SITE_URL +
                                                    "/charger-planner.html</loc></urlset>")
        rows["sitemap.xml"] = live.Response(200, "application/xml", sitemap)
        rows[live.PLANNER] = live.Response(404, "text/html", "")
        for check in (live.inspect_site, watch.inspect_availability):
            self.assertEqual(check(rows.__getitem__, ID)[live.PLANNER], "HTTP_404")
        from unittest.mock import patch
        with patch.object(build_site, "load", side_effect=[[], {"ga4_measurement_id": ID}]):
            page = build_site.layout(site, planner.TITLE, planner.planner_page(set(), set()),
                                     planner.DESCRIPTION, active_page="charger-planner",
                                     canonical_file=planner.FILENAME)
        rows[live.PLANNER] = live.Response(200, "text/html", page)
        for check in (live.inspect_site, watch.inspect_availability):
            self.assertEqual(check(rows.__getitem__, ID)[live.PLANNER], "READY")
        rows[live.PLANNER] = live.Response(200, "text/html", page.replace("charger_planner_used", ""))
        self.assertEqual(watch.inspect_availability(rows.__getitem__, ID)[live.PLANNER],
                         "PLANNER_USAGE_EVENT_MISSING_OR_DUPLICATE")

    @unittest.skipUnless(shutil.which("node"), "Node is needed to test the client-side calculation")
    def test_real_javascript_calculation(self):
        script = planner.CALC + r"""
const assert = require('node:assert/strict');
assert.deepEqual(calculate([['45','35'],['20','30']],0),
 {count:2,checked:2,total:65,largest:45,target:65,gaps:['1台目は10W不足']});
assert.equal(calculate([['45','45'],['20','20']],10).target,72);
assert.equal(calculate([['４５',''],['２０．５','']],20).target,79);
assert.equal(calculate([['0.1',''],['0.2','']],0).total,0.3);
assert.equal(calculate([['100',''],['',''],['5','8']],0).checked,1);
assert.equal(calculate([['',''],['','']],0).field,'need1');
assert.equal(calculate([['','20']],0).field,'need1');
assert.equal(calculate([['45','-1']],0).field,'port1');
assert.equal(calculate([['45','']],50).field,'power-margin');
assert.equal(calculate(Array(4).fill(['240','240']),30).target,1248);
for (const invalid of ['0','0.0','-3','1e2','240.1','3.14','NaN','Infinity','<b>','20W','2,5'])
 assert.equal(calculate([['45',''],[invalid,'']],10).field,'need2');
"""
        subprocess.run(["node", "-"], input=script, encoding="utf-8", check=True, timeout=20)


if __name__ == "__main__":
    unittest.main()
