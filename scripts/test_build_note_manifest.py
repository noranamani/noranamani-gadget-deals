#!/usr/bin/env python3
"""Offline tests for the existing gadget weekly note -> common manifest adapter."""
from __future__ import annotations
import json
import tempfile
import unittest
from pathlib import Path
from build_note_manifest import build_manifest, site_url_for_week, SITE_URL, LEGACY_SITE_URL
from build_note_article import build_article

class ManifestTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.root=Path(self.temp.name)
        (self.root/"note/latest").mkdir(parents=True)
        (self.root/"data").mkdir()
        self.meta={
            "generatedAt":"2026-10-14T04:55:00Z",
            "weekLabel":"2026/10/12〜2026/10/18",
            "title":"テスト記事",
        }
        self.write_meta()
        (self.root/"note/latest/article.md").write_text("# テスト記事\n\n2026/10/12〜2026/10/18\n\n" + "記事本文。"*20,encoding="utf-8")
    def write_meta(self):
        (self.root/"data/note-weekly.json").write_text(json.dumps(self.meta,ensure_ascii=False),encoding="utf-8")
    def tearDown(self):
        self.temp.cleanup()
    def test_normal_manifest(self):
        m=build_manifest(self.root)
        self.assertEqual(m["issue_key"],"2026-W42")
        self.assertEqual(m["status"],"ready")
        self.assertIsNone(m["cover_path"])
        self.assertEqual(m["source_url"], LEGACY_SITE_URL)
    def test_title_mismatch(self):
        self.meta["title"]="違うタイトル"
        self.write_meta()
        with self.assertRaisesRegex(ValueError,"title"):
            build_manifest(self.root)
    def test_non_week_range(self):
        self.meta["weekLabel"]="2026/10/13〜2026/10/19"
        self.write_meta()
        with self.assertRaisesRegex(ValueError,"Monday-Sunday"):
            build_manifest(self.root)
    def test_naive_timestamp_rejected(self):
        self.meta["generatedAt"]="2026-10-14T04:55:00"
        self.write_meta()
        with self.assertRaisesRegex(ValueError,"timezone"):
            build_manifest(self.root)

    def test_selector_hint_only_in_future_editions_without_adding_links(self):
        for week, hint in (("2026/12/07〜2026/12/13", "比較サイトはこちらです。"),
                           ("2026/12/14〜2026/12/20", "「予算で絞り込む」")):
            meta = dict(self.meta, weekLabel=week, featured=[], points=[])
            article = build_article(meta, {"categories": [], "stats": {}})
            self.assertIn(hint, article)
            self.assertEqual(article.splitlines().count(SITE_URL), 1)

    def test_cutover_preserves_previous_week_and_new_article_matches_manifest(self):
        self.assertEqual(site_url_for_week("2026/11/23〜2026/11/29"), LEGACY_SITE_URL)
        self.assertEqual(site_url_for_week("2026/11/30〜2026/12/06"), SITE_URL)
        self.meta.update(weekLabel="2026/11/30〜2026/12/06",
                         generatedAt="2026-12-05T21:40:00+00:00",
                         intro="掲載情報を確認してください。" * 12,
                         featured=[], points=[], closing="最新の価格は販売ページをご確認ください。",
                         hashtags=["ガジェット", "価格比較", "楽天市場"])
        self.write_meta()
        article = build_article(self.meta, {"categories": [], "stats": {}})
        self.assertEqual(article.splitlines().count(SITE_URL), 1)
        self.assertNotIn(LEGACY_SITE_URL, article)
        p = self.root / "note/latest/article.md"
        p.write_text(article, encoding="utf-8")
        self.assertEqual(build_manifest(self.root)["source_url"], SITE_URL)
        p.write_text(article.replace(SITE_URL, LEGACY_SITE_URL), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "source URL"):
            build_manifest(self.root)

if __name__=="__main__":
    unittest.main()
