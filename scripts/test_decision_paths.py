"""Do not load analytics or visit any URL. Exercise the same JS as the built pages."""
import json
import re
import shutil
import subprocess
import unittest
from unittest.mock import patch

import build_site
import product_selector
import sim_optimizer


class DecisionPaths(unittest.TestCase):
    def test_capacity_and_wifi_bands_are_not_5g_mobile(self):
        spec = {"id": "mobile-router-5g", "includeAnyGroups": [["5g"], ["wifi", "ルーター"]]}
        for label in ("WiFi 買い切り 100GB 20GB 5GB", "WiFi 5GHz", "WiFi 5G帯", "WiFi １５ＧＢ",
                      "WiFi 2.5G", "WiFi 5Gバイト"):
            self.assertFalse(build_site.item_matches_comparison({"name": label}, spec))
        for label in ("WiFi 5G対応", "モバイルルーター ５Ｇ 5GB付", "WiFi 5G/LTE"):
            self.assertTrue(build_site.item_matches_comparison({"name": label}, spec))
        charger = {"id": "usb-charger-65w", "includeAnyGroups": [["65w", "65 w"]]}
        self.assertFalse(build_site.item_matches_comparison({"name": "165W"}, charger))
        self.assertFalse(build_site.item_matches_comparison({"name": "65Wh"}, charger))
        self.assertTrue(build_site.item_matches_comparison({"name": "ＰＤ６５Ｗ対応"}, charger))

    def test_decisions_link_only_to_active_comparisons(self):
        self.assertEqual(build_site.decision_block("unknown"), "")
        self.assertEqual(len(build_site.DECISIONS), 12)
        for key in build_site.DECISIONS:
            text = build_site.decision_block(category=key)
            self.assertIn("購入前に", text)
            self.assertNotIn("http", text)
        for key, (_, _, other, _) in build_site.COMPARISON_NOTES.items():
            self.assertNotIn("href", build_site.decision_block(comparison=key))
            link = "comparison-" + other + ".html"
            block = build_site.decision_block(comparison=key, links={link})
            self.assertEqual(re.findall(r'href="([^"]+)"', block), [link])

    def test_scoped_shortcuts_only_for_present_categories(self):
        entry = build_site.selector_entry
        cfg = {"_selector_categories": {"usb-charger", "bad?param=1"}}
        for key in (None, "microsd", "bad?param=1"):
            self.assertIn('href="product-selector.html"', entry(cfg, key))
        self.assertIn('href="product-selector.html#pick-usb-charger"', entry(cfg, "usb-charger"))
        self.assertIn("カテゴリ全体", entry(cfg, "usb-charger", from_comparison=True))
        self.assertIn("条件は引き継ぎません", entry(cfg, "usb-charger", from_comparison=True))

    def test_home_does_not_assume_hub_or_a_published_article(self):
        for ids in ([], ["usb-c-hub"]):
            html = build_site.home_choices(ids)
            self.assertEqual(html.count("<article>"), 3)
            self.assertEqual('href="category-usb-c-hub.html"' in html, bool(ids))
            self.assertNotIn('href="guide-', html)
            self.assertNotIn('href="https:', html)
            self.assertIn('href="charger-planner.html"', html)
            self.assertIn('href="sim-optimizer.html"', html)
            self.assertIn('href="product-selector.html"', html)

    def test_only_activated_comparisons_are_listed_and_labels_escaped(self):
        cats = [("usb-charger", "USB-C <充電>")]
        self.assertEqual(product_selector.category_guides(cats, None), ("", ""))
        self.assertEqual(product_selector.category_guides([], []), ("", ""))
        activated = [{"parentCategory": "usb-charger", "id": "usb-charger-65w", "name": "65W & <選択>"},
                     {"parentCategory": "usb-charger", "id": "bad#url", "name": "不正"},
                     {"parentCategory": "microsd", "id": "other", "name": "別カテゴリ"}]
        targets, guide = product_selector.category_guides(cats, activated)
        self.assertIn('id="pick-usb-charger"', targets)
        self.assertIn('data-group="usb-charger" hidden', guide)
        self.assertIn('65W &amp; &lt;選択&gt;', guide)
        self.assertEqual(re.findall(r'href="([^"]+)"', guide),
                         ["category-usb-charger.html", "comparison-usb-charger-65w.html"])
        self.assertNotIn("100w", guide)

    def test_sim_check_has_no_external_plan_or_price(self):
        content = sim_optimizer.sim_page(show_router=False)
        advice = content.split('<details class="sim-before">')[1].split('</details>')[0]
        self.assertEqual(advice.count("<li>"), 3)
        self.assertIn("12回", advice)
        self.assertIn("30日", advice)
        self.assertNotRegex(advice, "href|<input|[0-9]円|rakuten|povo")
        self.assertNotIn("category-mobile-router.html", content)

    def test_no_tracking_when_disabled_and_no_new_script_on_unrelated_pages(self):
        body = build_site.home_choices([])
        with patch.object(build_site, "load", side_effect=lambda p, d: d):
            page = build_site.layout({}, "Test", body, active_page="home", canonical_file="index.html")
            self.assertNotIn("gadget_navigation", page)
        plain = build_site.layout({}, "Test", "<h1>Test</h1>", canonical_file="methodology.html")
        self.assertNotIn("gadget_navigation", plain)

    @unittest.skipUnless(shutil.which("node"), "Node.js not available")
    def test_fragment_refresh_no_usage_on_load_and_no_user_fields_in_events(self):
        program = r"""
const assert=require("node:assert/strict"), vm=require("node:vm");
const code=JSON.parse(require("node:fs").readFileSync(0,"utf-8"));
const handlers={}, events=[], nodes={};
function node(id){
  if(!nodes[id])nodes[id]={value:"",addEventListener(k,f){this[k]=f;},appendChild(){}};
  return nodes[id];
}
const items=["usb-c-hub","usb-charger"].map(category=>({dataset:{category},
  querySelector(){return {dataset:{score:"70",drop:"0",price:"2000",reviews:"4"}}}}));
node("selector-grid").querySelectorAll=()=>items;
node("selector-guides").children=items.map(c=>({dataset:{group:c.dataset.category}}));
const field=node("selector-category");
field.value="all";node("selector-order").value="score";node("selector-reviews").value="0";
const origin="https://unit.invalid";
const location={origin,hash:"#pick-usb-c-hub"};
const window={location,gtag(...args){events.push(args)},addEventListener(name,fn){handlers[name]=fn}};
const document={getElementById:node,readyState:"complete",addEventListener(n,f){handlers[n]=f}};
for(const src of code)vm.runInNewContext(src,{window,document,location,URL});
assert.equal(field.value,"usb-c-hub");
assert.equal(node("selector-guides").children[0].hidden,false);
assert.equal(node("selector-guides").children[1].hidden,true);
function change(hash,expected){location.hash=hash;handlers.hashchange();assert.equal(field.value,expected);}
change("#from-planner","usb-charger");
change("#pick-no-offers","all");
change("#pick-usb-charger?price=1","all");
change("#pick-usb-charger","usb-charger");
change("#page-heading","usb-charger");
assert.equal(events.length,0);
node("selector-price").value="314159";node("selector-price").input();
change("#pick-usb-c-hub","usb-c-hub");assert.equal(node("selector-price").value,"314159");
assert.deepEqual(events,[["event","product_selector_used"]]);
node("selector-reset").click();assert.equal(field.value,"all");
assert(node("selector-guides").children.every(s=>s.hidden));
function hit(href,kind,trusted=true,site=origin,prevented=false){
  const a={href:site+"/"+href,dataset:{guide:kind},getAttribute(){return href}};
  handlers.click({isTrusted:trusted,defaultPrevented:prevented,target:{closest(){return a}}});
}
hit("product-selector.html","tool",false);
hit("product-selector.html","tool",true,origin,true);
hit("product-selector.html","tool",true,"https://different.invalid");
hit("product-selector.html?price=1","tool");
hit("product-selector.html","314159");
hit("other.html","tool");
assert.equal(events.length,1);
hit("product-selector.html#from-planner","tool");
hit("comparison-usb-charger-65w.html","comparison");
assert.deepEqual(JSON.parse(JSON.stringify(events.slice(1))),[
 ["event","gadget_navigation",{destination_type:"tool",transport_type:"beacon"}],
 ["event","gadget_navigation",{destination_type:"comparison",transport_type:"beacon"}]]);
window.gtag=()=>{throw Error("unavailable")};hit("charger-planner.html","tool");
delete window.gtag;hit("charger-planner.html","tool");
"""
        subprocess.run(["node", "-e", program], check=True, timeout=15,
                       input=json.dumps([product_selector.SELECTOR_JS, build_site.GUIDE_EVENTS]), text=True)
