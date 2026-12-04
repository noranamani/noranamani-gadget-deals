"""Contextual first-party links use official destinations only."""
import unittest
from build_site import layout

class RelatedSitesTests(unittest.TestCase):
    SITE = {"site_name": "fixture", "site_url": "https://example.invalid",
            "note_url": "https://note.com/example"}
    URLS = ("https://harima-yorimichi.pages.dev/", "https://harima-gacha-navi.pages.dev/")
    def test_home_contains_one_clear_link_to_each_sister_site(self):
        html = layout(self.SITE, "ガジェット価格比較", "<h1>fixture</h1>",
                      active_page="home", canonical_file="index.html")
        for url in self.URLS:
            self.assertEqual(html.count('href="' + url + '"'), 1)
        self.assertIn('aria-labelledby="related-sites-title"', html)
        self.assertIn("同じ運営者", html)
        self.assertNotIn("noranamani.github.io", html)
        self.assertEqual(html.count('rel="canonical"'), 1)
    def test_product_and_tool_pages_do_not_get_sitewide_reciprocal_links(self):
        html = layout(self.SITE, "fixture", "<p>fixture</p>", canonical_file="deals.html",
                      active_page="deals")
        for url in self.URLS:
            self.assertNotIn(url, html)
