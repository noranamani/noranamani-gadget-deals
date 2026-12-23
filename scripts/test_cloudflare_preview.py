"""Offline regression for the isolated Cloudflare release and public verifier."""
from __future__ import annotations

import json
import re
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import cloudflare_preview as cf
from pipeline_common import PipelineError, digest, write_json


class CloudflarePreviewTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.root = self.base / "repo"
        self.bundle = self.base / "bundle"
        self.docs = self.bundle / "docs"
        self.docs.mkdir(parents=True)
        self.now = datetime(2026, 12, 4, 0, 0, tzinfo=timezone.utc)
        self.source = "a" * 40
        self.product_hash = "b" * 64
        self.status = {"collectedAt": (self.now - timedelta(hours=2, minutes=50)).isoformat(),
                       "productsSha256": self.product_hash}
        write_json(self.root / "config/cloudflare-publication.json", {
            "enabled": True, "affiliateSiteRegistered": True, "siteUrl": cf.SITE, "mode": "preview"})
        write_json(self.root / "config/rakuten-campaign-banners.json", {
            "enabled": False, "468x60": None, "234x60": None})
        write_json(self.root / "config/sim-service-affiliate.json", {"enabled": False, "source_html": None})
        write_json(self.root / "data/collection-status.json", self.status)
        write_json(self.root / "data/products.json", {"categories": []})
        for name in cf.REQUIRED:
            p = self.docs / name
            p.parent.mkdir(parents=True, exist_ok=True)
            if name.endswith(".html"):
                p.write_text(f'<html><head><link rel="canonical" href="{cf.LEGACY}/{name}"></head><body>Test</body></html>', encoding="utf-8")
            elif name == "sitemap.xml":
                p.write_text("<urlset>" + "".join(f"<url><loc>{cf.LEGACY}/{n}</loc></url>" for n in sorted(cf.REQUIRED) if n.endswith(".html")) + "</urlset>", encoding="utf-8")
            else:
                p.write_text("fixture", encoding="utf-8")
        (self.docs / "404.html").write_bytes(cf.missing_page.CONTENT)
        self.manifest()
        # The real site contract is exercised by existing pipeline integration
        # tests. These fixtures isolate the mirror, path and manifest guards.
        mock = patch.object(cf, "validate_site_publication", return_value={})
        mock.start()
        self.addCleanup(mock.stop)
        self.output = self.base / "output"
        self.previous = {"schemaVersion": 1, "mode": "setup"}

    def manifest(self, when=None):
        write_json(self.bundle / "publication-manifest.json", {
            "schemaVersion": 1, "purpose": "site", "includeNote": False,
            "sourceCommit": self.source, "preparedAt": (when or self.now).isoformat(),
            "sha256": {p.relative_to(self.bundle).as_posix(): digest(p) for p in self.docs.rglob("*") if p.is_file()}})

    def prepare(self):
        return cf.prepare(self.root, self.bundle, self.output, self.previous, self.source, self.now)

    def test_exact_copy_and_every_public_file_verification(self):
        self.assertTrue(self.prepare())
        for name in cf.REQUIRED:
            self.assertEqual((self.docs / name).read_bytes(), (self.output / name).read_bytes())
        self.assertFalse((self.output / "ads.txt").exists())
        self.assertFalse((self.output / "publication-manifest.json").exists())
        self.assertEqual((self.output / "_headers").read_bytes(), cf.HEADERS.encode())
        called = []
        def fetch(name):
            called.append(name)
            return (self.output / name).read_bytes(), "noindex"
        self.assertEqual(cf.verify_public(self.output, fetch), len(cf.REQUIRED) + 2)
        self.assertIn("404.html", called)
        self.assertIn("comparisons.html", called)
        self.assertIn("product-selector.html", called)
        with self.assertRaisesRegex(PipelineError, "CF_PREVIEW_NOINDEX_MISSING"):
            cf.verify_public(self.output, lambda n: ((self.output / n).read_bytes(), ""))
        with patch("builtins.print") as output, self.assertRaisesRegex(PipelineError, "CF_LIVE_BYTES_MISMATCH"):
            cf.verify_public(self.output, lambda n: (b"wrong" if n == "feed.json" else (self.output / n).read_bytes(), "noindex"))
        output.assert_called_once_with("CF_LIVE_DIFFERENCE file=feed.json", flush=True)

    def test_duplicate_generation_preserves_previous_release(self):
        self.assertTrue(self.prepare())
        self.previous = json.loads((self.output / "release-status.json").read_text(encoding="utf-8"))
        self.assertFalse(self.prepare())
        self.previous["productsSha256"] = "c" * 64
        with self.assertRaisesRegex(PipelineError, "CF_SAME_DAY_GENERATION_CONFLICT"):
            self.prepare()

    def test_production_requires_preview_and_new_generation(self):
        path = self.root / "config/cloudflare-publication.json"
        cfg = json.loads(path.read_text(encoding="utf-8"))
        write_json(path, {**cfg, "mode": "production"})
        with self.assertRaisesRegex(PipelineError, "CF_VERIFIED_PREVIEW_REQUIRED"):
            self.prepare()
        self.previous = {"schemaVersion": 1, "mode": "preview", "sourceCommit": self.source,
                         "collectedAt": self.status["collectedAt"], "productsSha256": self.product_hash}
        with self.assertRaisesRegex(PipelineError, "CF_MODE_CHANGE_REQUIRES_NEW_GENERATION"):
            self.prepare()
        self.previous["collectedAt"] = (self.now - timedelta(days=1)).isoformat()
        error_page = self.docs / "404.html"
        error_page.unlink()
        self.manifest()
        with self.assertRaisesRegex(PipelineError, "CF_ERROR_DOCUMENT_MISSING"):
            self.prepare()
        error_page.write_bytes(b"<script>not reviewed</script>")
        self.manifest()
        with self.assertRaisesRegex(PipelineError, "CF_ERROR_DOCUMENT_INVALID"):
            self.prepare()
        error_page.write_bytes(cf.missing_page.CONTENT)
        for name in ("index.html", "sim-optimizer.html"):
            page = self.docs / name
            old = cf.LEGACY + "/" + name
            page.write_text(f'<html><head><link rel="canonical" href="{old}"><meta property="og:url" content="{old}"><script type="application/ld+json">{{"url":"{old}","@id":"{old}#webapp"}}</script></head><body>Test</body></html>', encoding="utf-8")
        (self.docs / "robots.txt").write_text("User-agent: *\nAllow: /\nSitemap: " + cf.LEGACY + "/sitemap.xml\n", encoding="utf-8")
        self.manifest()
        self.assertTrue(self.prepare())
        self.assertEqual(json.loads((self.output / "release-status.json").read_text(encoding="utf-8"))["mode"], "production")
        self.assertEqual((self.output / "_headers").read_text(encoding="utf-8"), cf.PRODUCTION_HEADERS)
        for name in ("index.html", "sim-optimizer.html"):
            expected = cf.canonical_url(name)
            actual = (self.output / name).read_text(encoding="utf-8")
            self.assertIn(f'<link rel="canonical" href="{expected}">', actual)
            self.assertIn(f'<meta property="og:url" content="{expected}">', actual)
            self.assertIn(f'"@id":"{expected}#webapp"', actual)
            self.assertIn(cf.LEGACY, (self.docs / name).read_text(encoding="utf-8"))
        self.assertNotIn(cf.LEGACY, (self.output / "sitemap.xml").read_text(encoding="utf-8"))
        self.assertIn(cf.SITE + "/sitemap.xml", (self.output / "robots.txt").read_text(encoding="utf-8"))
        self.assertEqual((self.docs / "feed.json").read_bytes(), (self.output / "feed.json").read_bytes())
        self.assertEqual(cf.verify_public(self.output, lambda n: ((self.output / n).read_bytes(), "")), len(cf.REQUIRED) + 2)
        self.assertEqual((self.output / "404.html").read_bytes(), cf.missing_page.CONTENT)
        self.assertNotIn("/404", (self.output / "sitemap.xml").read_text(encoding="utf-8"))
        with self.assertRaisesRegex(PipelineError, "CF_PRODUCTION_NOINDEX_PRESENT"):
            cf.verify_public(self.output, lambda n: ((self.output / n).read_bytes(), "noindex"))

    def test_disabled_and_unregistered_rejected(self):
        path = self.root / "config/cloudflare-publication.json"
        cfg = json.loads(path.read_text(encoding="utf-8"))
        write_json(path, {**cfg, "affiliateSiteRegistered": False})
        with self.assertRaisesRegex(PipelineError, "CF_CONFIG_INVALID"):
            self.prepare()
        write_json(path, {**cfg, "enabled": False})
        with self.assertRaisesRegex(PipelineError, "CF_PREVIEW_DISABLED"):
            self.prepare()
        self.assertFalse(self.output.exists())

    def test_tampered_expired_and_unexpected_files(self):
        file = self.docs / "index.html"
        original = file.read_bytes()
        file.write_bytes(b"changed")
        with self.assertRaisesRegex(PipelineError, "PUBLICATION_ARTIFACT_HASH_MISMATCH"):
            self.prepare()
        file.write_bytes(original)
        self.manifest(self.now - timedelta(minutes=31))
        with self.assertRaisesRegex(PipelineError, "PUBLICATION_ARTIFACT_EXPIRED"):
            self.prepare()
        self.manifest()
        (self.docs / "secrets.json").write_text("fixture", encoding="utf-8")
        self.manifest()
        with self.assertRaisesRegex(PipelineError, "CF_UNEXPECTED_PUBLIC_FILE"):
            self.prepare()
        self.assertFalse(self.output.exists())


class ProductionNavigationTests(unittest.TestCase):
    def test_direct_paths_keep_raw_tracking_links_and_non_html_text_unchanged(self):
        names = {"index.html", "guide.html", "category-one.html", "privacy.html"}
        keep = ('<script>const a = \'<a href="guide.html">\';</script>'
                '<!--<a href="guide.html">-->\n'
                '<a href="https://example.test/guide.html">商品</a>'
                '<a href="guide.html?from=account">引数</a>'
                '<a href="guide.html#chapter">移動</a>'
                '<a href="unlisted.html">未収録</a>'
                '<a data-guide="category" href="category-one.html">計測</a>'
                '<a data-affiliate-code="mock" href="guide.html">保護</a>')
        before = '日本語\n<a class="brand" href="index.html">店</a><a href="guide.html">記事</a>'
        after = '日本語\n<a class="brand" href="/">店</a><a href="/guide">記事</a>'
        text = cf.direct_navigation("category-one.html", before + keep + before, names)
        self.assertEqual(text, after + keep + after)
        self.assertEqual(cf.direct_navigation("category-one.html", text, names), text)

    def test_home_preserves_pinned_note_and_tool_probes_without_an_extra_hop_elsewhere(self):
        pinned = ["comparisons", "product-selector", "sim-optimizer", "charger-planner"]
        names = {k + ".html" for k in pinned} | {"index.html", "category-ssd.html"}
        probes = "".join(f'<a href="{x}.html">{x}</a>' for x in pinned)
        text = probes + '<a class="active" href="category-ssd.html">SSD</a>'
        self.assertEqual(cf.direct_navigation("index.html", text, names),
                         probes + '<a class="active" href="/category-ssd">SSD</a>')
        self.assertEqual(cf.direct_navigation("category-ssd.html", probes, names),
                         "".join(f'<a href="/{x}">{x}</a>' for x in pinned))

    brand = '<a class="brand" href="index.html">noranamani GADGET DEALS</a>'
    start = '<nav class="breadcrumb" aria-label="パンくず"><a href="index.html">ホーム</a><span>›</span>'
    parent = '<a href="comparisons.html">条件別比較</a><span>›</span>'

    def read(self, name, body):
        metadata = cf.navigation_metadata(name, self.brand + body)
        self.assertIn('property="og:site_name" content="noranamani GADGET DEALS"', metadata)
        self.assertEqual(metadata.count("</script>"), 1)
        obj = json.loads(re.search(r'<script type="application/ld\+json">(.*?)</script>', metadata)[1])
        self.assertEqual(obj["@context"], "https://schema.org")
        self.assertNotIn(cf.LEGACY, metadata)
        self.assertNotIn("aggregateRating", metadata)
        return obj

    def test_site_name_is_the_visible_brand_only_on_the_production_homepage(self):
        self.assertEqual(self.read("index.html", ""), {"@context": "https://schema.org",
            "@type": "WebSite", "name": "noranamani GADGET DEALS", "url": cf.SITE + "/"})
        self.assertNotIn("WebSite", cf.navigation_metadata("privacy.html", self.brand))
        self.assertEqual(cf.navigation_metadata("index.html", "<h1>other</h1>"), "")

    def test_comparison_and_short_trails_match_visible_navigation_and_clean_routes(self):
        for filename, middle, expected in [
                ("comparison-usb-charger-65w.html", self.parent, ["", "comparisons", "comparison-usb-charger-65w"]),
                ("category-usb-charger.html", "", ["", "category-usb-charger"])]:
            with self.subTest(filename=filename):
                data = self.read(filename, self.start + middle + "<span>携帯 &amp; PC</span></nav>")
                self.assertEqual(data["@type"], "BreadcrumbList")
                items = data["itemListElement"]
                self.assertEqual([i["position"] for i in items], list(range(1, len(expected) + 1)))
                self.assertEqual([i["item"] for i in items], [cf.SITE + "/" + p for p in expected])
                self.assertEqual(items[-1]["name"], "携帯 & PC")
                self.assertTrue(all(i["@type"] == "ListItem" for i in items))

    def test_missing_or_unrecognized_navigation_cannot_create_extra_claims(self):
        for nav in ["", self.start + self.parent.replace("comparisons.html", "https://other.invalid/") +
                    "<span>Name</span></nav>", self.start + "<span></span></nav>"]:
            self.assertNotIn("BreadcrumbList", cf.navigation_metadata("deals.html", self.brand + nav))
        data = self.read("deals.html", self.start + "<span>&lt;/script&gt;</span></nav>")
        self.assertEqual(data["itemListElement"][-1]["name"], "</script>")


if __name__ == "__main__":
    unittest.main()
