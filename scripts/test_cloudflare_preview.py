"""Offline regression for the isolated Cloudflare release and public verifier."""
from __future__ import annotations

import json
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
        self.assertEqual(cf.verify_public(self.output, fetch), len(cf.REQUIRED) + 1)
        self.assertIn("comparisons.html", called)
        self.assertIn("product-selector.html", called)
        with self.assertRaisesRegex(PipelineError, "CF_PREVIEW_NOINDEX_MISSING"):
            cf.verify_public(self.output, lambda n: ((self.output / n).read_bytes(), ""))
        with self.assertRaisesRegex(PipelineError, "CF_LIVE_BYTES_MISMATCH"):
            cf.verify_public(self.output, lambda n: (b"wrong" if n == "feed.json" else (self.output / n).read_bytes(), "noindex"))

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
        self.assertEqual(cf.verify_public(self.output, lambda n: ((self.output / n).read_bytes(), "")), len(cf.REQUIRED) + 1)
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


if __name__ == "__main__":
    unittest.main()
