"""Compare actual generated HTML without publishing or touching original data."""
import gzip
import re
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

import build_site


class HomePerformanceTests(unittest.TestCase):
    def test_compact_home_preserves_detail_pages_and_product_feed(self):
        # A current repository snapshot is read only. Both variants use exactly
        # the same source data and clock, and are generated in a temporary dir.
        root = Path(__file__).resolve().parents[1]
        class FrozenClock(build_site.datetime):
            @classmethod
            def now(cls, tz=None):
                return instant.astimezone(tz) if tz else instant.replace(tzinfo=None)
        instant = build_site.datetime.now(build_site.timezone.utc)
        with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
            stack.enter_context(patch.object(build_site, "datetime", FrozenClock))
            outputs = []
            for limit in (6, build_site.HOME_CATEGORY_LIMIT):
                dest = Path(tmp) / str(limit)
                with (patch.object(build_site, "DOCS", dest),
                      patch.object(build_site, "ASSETS", dest / "assets"),
                      patch.object(build_site, "HOME_CATEGORY_LIMIT", limit)):
                    build_site.main()
                outputs.append(dest)
            previous, current = outputs
            old, new = (previous / "index.html").read_bytes(), (current / "index.html").read_bytes()
            old_cards = old.count(b'class="product-card"')
            new_cards = new.count(b'class="product-card"')
            # Do not fail an otherwise valid future sparse/empty data snapshot.
            self.assertLessEqual(new_cards, old_cards)
            if new_cards < old_cards:
                self.assertLess(len(new), len(old))
            categories = build_site.load(root / "data/products.json", {}).get("categories", [])
            home = new.decode("utf-8")
            for cat in categories:
                category = build_site.category_filename(cat["id"])
                self.assertIn('href="' + category + '"', home)
                for target in (category,):
                    self.assertEqual((previous / target).read_bytes(), (current / target).read_bytes(), target)
            for name in ("feed.json", "sitemap.xml", "product-selector.html", "sim-optimizer.html", "deals.html", "price-drops.html"):
                self.assertEqual((previous / name).read_bytes(), (current / name).read_bytes(), name)
            self.assertEqual(set(p.name for p in previous.glob("*.html")), set(p.name for p in current.glob("*.html")))
            self.assertIn('aria-label="比較カテゴリへのショートカット"', home) if categories else None
            guide_label = 'aria-label="悩み別ガイド"'
            if guide_label in home and categories:
                self.assertEqual(home.count(guide_label), 1)
                self.assertLess(home.index('aria-label="比較カテゴリへのショートカット"'), home.index(guide_label))
                self.assertLess(home.index(guide_label), home.index('class="price-drop-home"'))
            self.assertNotIn('decoding="sync"', home)
            print("HOME_COMPACT_MEASURE:", {
                "oldBytes":len(old), "newBytes":len(new),
                "oldGzipBytes":len(gzip.compress(old)), "newGzipBytes":len(gzip.compress(new)),
                "oldCards":old_cards, "newCards":new_cards})


if __name__ == "__main__":
    unittest.main()
