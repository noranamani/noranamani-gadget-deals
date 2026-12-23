"""Approved static guides share the production layout and validation boundary."""
from pathlib import Path
import json
import tempfile
import unittest
from unittest.mock import patch
import build_site
import cloudflare_preview as cf
import reviewed_guides as guides


class ApprovedGuides(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.site = {'site_url': cf.LEGACY, 'site_name': 'test', '_guides': guides.GUIDES}
        self.root = Path(tmp.name)
        guides.write_guides(self.root, self.site, build_site.layout)
        routes = {'index', *(r for g in guides.GUIDES for r in g.routes)}
        for route in routes:
            page = route + '.html'
            (self.root / page).write_text(build_site.layout(
                self.site, 'test', '<h1>test</h1>', canonical_file=page), encoding='utf-8')
        self.map = ''.join(f'<loc>{cf.LEGACY}/{g.filename}</loc>' for g in guides.GUIDES)
        self.one = guides.GUIDES[0]

    def check(self):
        guides.validate_guides(self.root, self.map, cf.LEGACY)

    def test_home_reading_before_products_moves_only_existing_links(self):
        start = '<nav aria-label="比較カテゴリへのショートカット"></nav>'
        products = '<section class="price-drop-home"><h2>履歴</h2></section>'
        for selected in (guides.GUIDES, guides.GUIDES[:1], ()):
            site = dict(self.site, _guides=selected)
            def render(content):
                return build_site.layout(site, 'test', content, active_page="home", canonical_file="index.html")
            related = guides.related("index.html", selected)
            result = render(start + products)
            self.assertIn(start + related + products, result)
            if selected:
                self.assertEqual(result.count(related), 1)
                self.assertEqual(render(start).count(related), 1)
            for guide in guides.GUIDES:
                self.assertEqual(result.count(f'href="{guide.filename}"'), int(guide in selected))
        other = 'category-usb-c-hub.html'
        page = build_site.layout(self.site, 'test', start + products, canonical_file=other)
        self.assertIn(start + products + guides.related(other), page)

    def test_approved_pair_and_metadata(self):
        self.check()
        self.assertEqual([g.slug for g in guides.GUIDES], ['family-data', 'hub-display'])
        for guide in guides.GUIDES:
            page = (self.root / guide.filename).read_text(encoding='utf-8')
            self.assertEqual(page.count('data-guide="'), 2)
            self.assertIn(f'<link rel="canonical" href="{cf.LEGACY}/{guide.filename}">', page)
            self.assertEqual(page.count('id="page-heading"'), 1)
            self.assertNotIn('price-freshness-notice', page)
            self.assertNotIn('非公開', page)
            self.assertNotIn('承認', page)
            meta = cf.navigation_metadata(guide.filename, page)
            data = json.loads(meta.split('application/ld+json">')[1].split('</script>')[0])
            self.assertEqual(data['itemListElement'][-1]['item'], cf.canonical_url(guide.filename))

    def test_non_full_archive_never_creates_dead_links(self):
        page = build_site.layout({}, 'test', 'test', canonical_file='sim-optimizer.html')
        self.assertNotIn(self.one.filename, page)
        self.assertEqual(guides.related('privacy.html'), '')

    def test_only_guides_with_both_routes_are_planned(self):
        self.assertEqual(guides.available({'sim-optimizer.html'}), ())
        selected = guides.available({route + '.html' for route in self.one.routes})
        self.assertEqual(selected, (self.one,))
        self.assertIn(self.one.filename, guides.related('index.html', selected))
        self.assertNotIn(guides.GUIDES[1].filename, guides.related('index.html', selected))

    def test_sitemap_duplicate_or_missing(self):
        original = self.map
        for change in ('', original*2):
            self.map = change
            with self.assertRaisesRegex(ValueError, 'GUIDE_SITEMAP_MISMATCH'):
                self.check()

    def test_unlisted_guide_blocked(self):
        (self.root / 'guide-draft.html').write_text('draft', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'GUIDE_SET'):
            self.check()

    def test_missing_reverse_link_or_destination(self):
        path = self.root / (self.one.routes[0] + '.html')
        path.write_text('missing', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'GUIDE_REVERSE'):
            self.check()
        path.unlink()
        with self.assertRaisesRegex(ValueError, 'GUIDE_ROUTE'):
            self.check()

    def test_modified_article_and_unapproved_direct_ads_rejected(self):
        path = self.root / self.one.filename
        original = path.read_text(encoding='utf-8')
        for changed in (original.replace('povo', 'unverified'), original + 'https://x.afl.rakuten.co.jp/',
                        original + '<meta name="robots" content="noindex">'):
            path.write_text(changed, encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'GUIDE_READER_MISMATCH'):
                self.check()
        with patch.object(guides, 'SOURCE', self.root):
            (self.root / (self.one.slug + '.html')).write_text('unreviewed', encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'GUIDE_REVIEW_REQUIRED'):
                self.one.body()
