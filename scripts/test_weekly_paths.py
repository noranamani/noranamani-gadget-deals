"""Static fixtures only. No publish, draft or live merchant request."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from build_note_article import build_article
from build_note_manifest import build_manifest, SITE_URL, LEGACY_SITE_URL


def source(categories, label="2026/12/21〜2026/12/27"):
    items = [{"code": str(i), "categoryId": key, "category": "カテゴリ",
              "price": 2000 + i, "url": f"https://example.invalid/unchanged/{i}",
              "name": "商品の説明"} for i, key in enumerate(categories)]
    post = {"weekLabel": label, "title": "試験用", "generatedAt": "2026-12-26T21:40:00Z",
            "intro": "比較の条件を確認します。", "hashtags": ["予算", "比較", "テスト"],
            "featured": [{"code": v["code"]} for v in items]}
    return post, {"categories": [{"items": items}]}


class WeeklyPath(unittest.TestCase):
    def test_one_action_before_data_preserves_title_credit_item_and_footer(self):
        for category, target in [("usb-charger", "charger-planner"), ("microsd", "category-microsd"),
                                 ("usb-c-hub", "guide-hub-display"), ("mobile-router", "guide-family-data"),
                                 ("../untrusted?q=1", "product-selector"), ("car-charger", "product-selector")]:
            post, data = source([category])
            text = build_article(post, data)
            self.assertTrue(text.startswith("# 試験用\n\n比較の条件を確認します。"))
            self.assertLess(text.index(SITE_URL + target), text.index("## 今週のデータ"))
            self.assertEqual([s for s in text.splitlines() if s.startswith("https://")],
                             [SITE_URL+target, "https://example.invalid/unchanged/0", SITE_URL])
            self.assertNotIn("?q=1", text)
            self.assertEqual(text.count("楽天アフィリエイト"), 1)
            self.assertTrue(text.rstrip().endswith("#予算 #比較 #テスト"))

    def test_follows_edition_and_tie_order_without_rewriting_merchant_links(self):
        for cats, target in [(["mobile-router","usb-c-hub"], "guide-family-data"),
                             (["microsd","mobile-router","mobile-router"], "guide-family-data"),
                             (["usb-c-hub","mobile-router","usb-c-hub"], "guide-hub-display")]:
            text = build_article(*source(cats))
            self.assertEqual([s for s in text.splitlines() if s.startswith(SITE_URL)], [SITE_URL+target, SITE_URL])
            self.assertEqual([s for s in text.splitlines() if s.startswith("https://example.invalid/")],
                             [f"https://example.invalid/unchanged/{i}" for i in range(len(cats))])

    def test_previous_editions_and_an_empty_feature_list_get_no_extra_link(self):
        for label, root in [("2026/11/23〜2026/11/29", LEGACY_SITE_URL),
                            ("2026/11/30〜2026/12/06", SITE_URL), ("2026/12/14〜2026/12/20", SITE_URL)]:
            text = build_article(*source(["usb-c-hub"], label))
            self.assertEqual([line for line in text.splitlines() if line.startswith(root)], [root])
        self.assertEqual(build_article(*source([])).count(SITE_URL), 1)

    def test_manifest_still_binds_the_original_homepage(self):
        post, data = source(["usb-c-hub"])
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "note/latest").mkdir(parents=True)
            (root / "data").mkdir()
            (root / "data/note-weekly.json").write_text(json.dumps(post), encoding="utf-8")
            path = root / "note/latest/article.md"
            article = build_article(post, data)
            path.write_text(article, encoding="utf-8")
            self.assertEqual(build_manifest(root)["source_url"], SITE_URL)
            path.write_text(article.replace("\n"+SITE_URL+"\n", "\n"), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "source URL mismatch"):
                build_manifest(root)
