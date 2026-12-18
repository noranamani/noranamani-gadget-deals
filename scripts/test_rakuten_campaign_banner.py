"""No network, impressions, live clicks, or writes to legacy output."""
from __future__ import annotations

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import rakuten_campaign_banner as banner
from pipeline_common import PipelineError, write_json
import test_cloudflare_preview as preview_tests
import cloudflare_preview as cf
from build_site import layout
from price_freshness import MARKER, notice_markup, decorate

ROOT = Path(__file__).resolve().parents[1]


class CampaignTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.out = self.root / "site"
        self.out.mkdir()
        self.config_path = self.root / "config/rakuten-campaign-banners.json"
        self.cfg = banner.read_config(ROOT)
        # This fixture is local-only; do not fetch the official ad URL.
        write_json(self.config_path, self.cfg)
        self.home = '<html><main class="main-content"><section class="hero">Home</section><a href="existing">product</a></main></html>'
        self.privacy = '<html><h2>広告について</h2><p>Existing</p><h2>データについて</h2></html>'
        (self.out / "index.html").write_bytes(self.home.encode())
        (self.out / "privacy.html").write_bytes(self.privacy.encode())
        (self.out / "comparison-usb-charger-65w.html").write_bytes(b"unchanged")

    def test_exact_originals_in_one_slot_no_product_changes(self):
        banner.apply(self.root, self.out)
        html = (self.out / "index.html").read_bytes().decode()
        if not self.cfg["enabled"]:
            self.assertEqual(html, self.home)
            return
        self.assertEqual(html.count(banner.START), 1)
        self.assertEqual(html.replace(banner.block(self.cfg), ""), self.home)
        for size in ("468x60", "234x60"):
            self.assertEqual(html.count(self.cfg[size]), 1)
        self.assertEqual((self.out / "comparison-usb-charger-65w.html").read_bytes(), b"unchanged")
        self.assertIn(banner.DISCLOSURE, (self.out / "privacy.html").read_text(encoding="utf-8"))
        with self.assertRaisesRegex(PipelineError, "CF_CAMPAIGN_PAGE_STRUCTURE_INVALID"):
            banner.apply(self.root, self.out)

    def test_real_home_layout_with_notice_keeps_timestamp_hero_products_and_originals(self):
        if not self.cfg["enabled"]:
            self.skipTest("campaign disabled")
        stamp = "2026-12-14T21:10:06.165975Z"
        write_json(self.root / "data/products.json", {"updatedAt": stamp})
        site = {"site_name": "fixture", "site_url": "https://example.invalid",
                "note_url": "https://note.com/example", "_price_data_updated_at": stamp}
        hero = '<section class="hero"><h1>見出し</h1></section>'
        body = hero + '<section><a href="product-selector.html">選ぶ</a></section>'
        original = layout(site, "テスト", body, canonical_file="index.html")
        home = self.out / "index.html"
        home.write_bytes(original.encode())
        banner.apply(self.root, self.out)
        html = home.read_bytes().decode()
        block = banner.block(self.cfg)
        self.assertIn(MARKER + notice_markup(stamp) + '<section class="hero">', original)
        self.assertTrue("</h1></section>" + block + '<section><a href="product-selector.html">' in html)
        self.assertTrue(html.replace(block, "", 1) == original)
        self.assertEqual(html.count(block), 1)

    def test_wrong_generation_duplicate_or_modified_notice_fails_before_writing(self):
        if not self.cfg["enabled"]:
            self.skipTest("campaign disabled")
        stamp = "2026-12-14T21:10:06.165975Z"
        write_json(self.root / "data/products.json", {"updatedAt": stamp})
        home = self.out / "index.html"
        notice = notice_markup(stamp)
        for bad in (notice_markup(None), notice_markup("2026-12-15T21:10:06Z"),
                    notice.replace("価格データ取得日時", "不正"), notice * 2, notice + "<hr>",
                    MARKER + notice, notice + '<section class="hero">追加</section>',
                    notice.replace("\n", "\r\n", 1)):
            with self.subTest(size=len(bad)):
                original = self.home.replace(MARKER, MARKER + bad)
                home.write_bytes(original.encode())
                with self.assertRaisesRegex(PipelineError, "CF_CAMPAIGN_PAGE_STRUCTURE_INVALID"):
                    banner.apply(self.root, self.out)
                self.assertEqual(home.read_bytes(), original.encode())
                self.assertEqual((self.out / "privacy.html").read_bytes(), self.privacy.encode())

    def test_crlf_notice_and_multiline_template_roundtrip(self):
        if not self.cfg["enabled"]:
            self.skipTest("campaign disabled")
        stamp = "2026-12-14T21:10:06Z"
        write_json(self.root / "data/products.json", {"updatedAt": stamp})
        original = decorate(self.home + "\n", "index.html", stamp).replace("\n", "\r\n")
        home = self.out / "index.html"
        home.write_bytes(original.encode())
        banner.apply(self.root, self.out)
        result = home.read_bytes()
        self.assertTrue(result.replace(banner.block(self.cfg).encode(), b"", 1) == original.encode())

    def test_disabled_and_tampered_html(self):
        write_json(self.config_path, {"enabled": False, "468x60": None, "234x60": None})
        banner.apply(self.root, self.out)
        self.assertEqual((self.out / "index.html").read_bytes(), self.home.encode())
        self.assertEqual((self.out / "privacy.html").read_bytes(), self.privacy.encode())
        if not self.cfg["enabled"]:
            return
        for changed in (
            self.cfg["468x60"] + "<script>alert(1)</script>",
            self.cfg["468x60"].replace('alt=""', 'onerror="alert(1)"'),
            self.cfg["468x60"].replace("hbb.afl.rakuten.co.jp", "example.invalid"),
            self.cfg["468x60"].replace("me_adv_id=", "me_adv_id=9"),
            self.cfg["468x60"].replace('style="margin:2px"', 'style="width:100%"'),
        ):
            with self.subTest(kind="tampered"):
                with self.assertRaises(PipelineError):
                    banner.validate({**self.cfg, "468x60": changed})

    @unittest.skipUnless(shutil.which("node"), "Node is optional for offline JS harness")
    def test_one_mount_per_page_and_resize_never_reloads(self):
        # Execute the real inline JS against a small DOM stub. No network.
        harness = r"""
const assert = require("node:assert/strict");
const vm = require("node:vm");
const script = process.argv[1];
for (const [width, expected] of [[1000,"468x60"],[480,"468x60"],[360,"234x60"],[246,"234x60"],[200,""]]) {
  const calls = [], events = [], resize = [];
  const parent = {clientWidth:width};
  const slot = {dataset:{}, hidden:true,parentElement:parent};
  const body = {appendChild:x=>calls.push(x),addEventListener:(n,cb)=>events.push(cb)};
  const document = {getElementById:id=>{
    if(id==="rakuten-campaign-slot")return slot;
    if(id==="rakuten-campaign-body")return body;
    return {content:{cloneNode:()=>id.split("rakuten-campaign-")[1]}};
  }};
  const window = {addEventListener:(n,cb)=>resize.push(cb),gtag:(...args)=>calls.push(args[1])};
  vm.runInNewContext(script,{document,window});
  vm.runInNewContext(script,{document,window});
  assert.deepEqual(calls,expected?[expected]:[]);
  if(expected){
    assert.equal(slot.hidden,false);
    parent.clientWidth=200;resize[0]();assert.equal(slot.hidden,true);
    parent.clientWidth=1000;resize[0]();assert.equal(slot.hidden,false);
    assert.deepEqual(calls,[expected]);
    events[0]({target:{closest:()=>null}});assert.deepEqual(calls,[expected]);
    events[0]({target:{closest:()=>({})}});assert.deepEqual(calls,[expected,"rakuten_banner_click"]);
  }else assert.equal(slot.hidden,true);
}
"""
        subprocess.run(["node", "-e", harness, banner.SCRIPT], check=True, capture_output=True, timeout=20)


class CampaignReleaseIntegration(unittest.TestCase):
    def test_production_prepare_with_campaign_and_strict_product_audit(self):
        from datetime import timedelta
        fixture = preview_tests.CloudflarePreviewTests()
        fixture.setUp()
        try:
            cfg = banner.read_config(ROOT)
            if not cfg["enabled"]:
                self.skipTest("campaign disabled")
            write_json(fixture.root / "config/rakuten-campaign-banners.json", cfg)
            write_json(fixture.root / "config/cloudflare-publication.json",
                       {"enabled": True, "affiliateSiteRegistered": True,
                        "siteUrl": cf.SITE, "mode": "production"})
            fixture.previous = {"schemaVersion": 1, "mode": "preview",
                                "sourceCommit": fixture.source,
                                "collectedAt": (fixture.now - timedelta(days=1)).isoformat(),
                                "productsSha256": fixture.product_hash}
            home = fixture.docs / "index.html"
            original = home.read_bytes().decode().replace(
                "<body>Test</body>", '<body><main class="main-content"><section class="hero">Test</section></main></body>')
            stamp = fixture.status["collectedAt"]
            write_json(fixture.root / "data/products.json", {"categories": [], "updatedAt": stamp})
            original = decorate(original, "index.html", stamp)
            home.write_bytes(original.encode())
            policy = fixture.docs / "privacy.html"
            policy.write_bytes(policy.read_bytes().replace(b"<body>Test</body>", '<body><h2>データについて</h2></body>'.encode()))
            (fixture.docs / "robots.txt").write_text("User-agent: *\nAllow: /\nSitemap: " + cf.LEGACY + "/sitemap.xml\n", encoding="utf-8")
            fixture.manifest()
            self.assertTrue(fixture.prepare())
            actual = (fixture.output / "index.html").read_text(encoding="utf-8")
            self.assertIn(banner.block(cfg), actual)
            self.assertEqual(actual.replace(banner.block(cfg), ""), original.replace(cf.LEGACY + "/index.html", cf.SITE + "/"))
            self.assertEqual(home.read_bytes(), original.encode())
            self.assertGreater(cf.verify_public(
                fixture.output, lambda n: ((fixture.output / n).read_bytes(), "")), 0)
        finally:
            fixture.doCleanups()

    def test_actual_preview_prepare_with_campaign(self):
        fixture = preview_tests.CloudflarePreviewTests()
        fixture.setUp()
        try:
            cfg = banner.read_config(ROOT)
            if not cfg["enabled"]:
                self.skipTest("campaign disabled")
            write_json(fixture.root / "config/rakuten-campaign-banners.json", cfg)
            home = fixture.docs / "index.html"
            original = home.read_bytes().decode().replace("<body>Test</body>", '<body><main class="main-content"><section class="hero">Test</section></main></body>')
            home.write_bytes(original.encode())
            policy = fixture.docs / "privacy.html"
            policy.write_bytes(policy.read_bytes().replace(b"<body>Test</body>", '<body><h2>データについて</h2></body>'.encode()))
            fixture.manifest()
            self.assertTrue(fixture.prepare())
            self.assertEqual(home.read_bytes(), original.encode())
            self.assertEqual((fixture.output / "index.html").read_bytes().decode().replace(banner.block(cfg), ""), original)
            self.assertIn(banner.DISCLOSURE, (fixture.output / "privacy.html").read_text(encoding="utf-8"))
            self.assertEqual((fixture.docs / "feed.json").read_bytes(), (fixture.output / "feed.json").read_bytes())
            self.assertGreater(cf.verify_public(
                fixture.output, lambda n: ((fixture.output / n).read_bytes(), "noindex")), 0)
        finally:
            fixture.doCleanups()


if __name__ == "__main__":
    unittest.main()
