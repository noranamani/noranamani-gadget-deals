import unittest
import build_site


class AudioGuideTests(unittest.TestCase):
    def test_legacy_layout_does_not_link_to_unbuilt_page(self):
        page = build_site.layout({}, '確認', '<h1>旧版</h1>')
        self.assertNotIn('href="windows-audio-guide.html"', page)

    def test_full_layout_links_to_guide_and_marks_current_page(self):
        site = {'site_url': 'https://example.invalid', '_audio_guide_built': True}
        page = build_site.layout(site, '音声', '<h1>音声</h1>', '説明',
                                 active_page='windows-audio-guide',
                                 canonical_file='windows-audio-guide.html')
        self.assertIn('aria-current="page" href="windows-audio-guide.html"', page)
        self.assertIn('https://example.invalid/windows-audio-guide.html', page)
        self.assertEqual(page.count('<h1'), 1)


if __name__ == '__main__':
    unittest.main()
