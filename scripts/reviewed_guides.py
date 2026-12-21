"""Only owner-reviewed articles. No drafts, network access or price dependencies."""
from dataclasses import dataclass
from hashlib import sha256
from html import escape
from pathlib import Path

SOURCE = Path(__file__).with_name('approved_guides')


@dataclass(frozen=True)
class Guide:
    slug: str
    title: str
    description: str
    routes: tuple[str, str]
    approved_body: str

    @property
    def filename(self):
        return 'guide-' + self.slug + '.html'

    def body(self):
        body = (SOURCE / (self.slug + '.html')).read_text(encoding='utf-8').removesuffix('\n')
        if sha256(body.encode()).hexdigest() != self.approved_body:
            raise ValueError('GUIDE_REVIEW_REQUIRED')
        return body


GUIDES = (
    Guide(
        'family-data', '楽天モバイルとpovoの通信費比較。家族で「1か月」と「30日」をどうそろえる？',
        '家族の通信費を比べるとき、まずそろえたいのは金額より期間です。月ごとの使用量で料金が変わる回線と、買った時から有効期間が進む回線を同じ「月額」欄に入れると、次の購入が必要になる日を見落とします。',
        ('sim-optimizer', 'comparison-mobile-router-simfree'),
        '82657648411bfc51b89b47a44e00de597b99b8b4e81f6c6911ed18db4e9f3d54',
    ),
    Guide(
        'hub-display', 'USB-CハブのHDMIが映らないとき、買い直す前に確かめる4つのこと',
        'ハブにつないだマウスは動くのに、画面だけが真っ暗。こんなときは、ハブを注文する前にPC側の端子を1つずつ調べてみてください。データ通信ができたことだけでは、その端子から映像を送れるかは分かりません。',
        ('category-usb-c-hub', 'product-selector'),
        'f298952ce26e43ba026f36a1c80fcccd24ff0fa1c32e4b964a21b3922ffc4d8d',
    ),
)


def available(filenames):
    """Incomplete archives must not link to comparison pages they never built."""
    return tuple(g for g in GUIDES if all(r + '.html' in filenames for r in g.routes))


def related(page, selected=GUIDES):
    links = [f'<li><a href="{g.filename}">{escape(g.title)}</a></li>'
             for g in selected if page == 'index.html' or page.removesuffix('.html') in g.routes]
    if not links:
        return ''
    return ('<section class="guide-box" aria-label="悩み別ガイド">'
            '<h2>契約や買い替えの前に</h2><ul>' + ''.join(links) + '</ul></section>')


def write_guides(directory, site, layout):
    css = (SOURCE / 'guides.css').read_text(encoding='utf-8')
    for guide in site['_guides']:
        html = layout(site, guide.title, guide.body(), guide.description, canonical_file=guide.filename,
                      page_css=css, active_page='guide')
        (directory / guide.filename).write_text(html, encoding='utf-8')


def validate_guides(directory, sitemap, site_url, selected=GUIDES):
    if {p.name for p in directory.glob('guide-*.html')} != {g.filename for g in selected}:
        raise ValueError('GUIDE_SET_MISMATCH')
    for guide in selected:
        page = (directory / guide.filename).read_text(encoding='utf-8')
        expected = guide.body().replace('<h1>', '<h1 id="page-heading" tabindex="-1">', 1)
        if (page.count(expected) != 1 or page.count('<h1 ') != 1
                or 'noindex' in page or 'afl.rakuten.co.jp/' in page
                or 'この記事に広告リンクはありません' not in page):
            raise ValueError('GUIDE_READER_MISMATCH')
        if site_url and sitemap.count(f'<loc>{site_url}/{guide.filename}</loc>') != 1:
            raise ValueError('GUIDE_SITEMAP_MISMATCH')
        for route in guide.routes:
            name = route + '.html'
            if not (directory / name).is_file() or f'href="{name}" data-guide=' not in page:
                raise ValueError('GUIDE_ROUTE_MISSING')
        for name in ('index.html', *(route + '.html' for route in guide.routes)):
            html = (directory / name).read_text(encoding='utf-8')
            if html.count(related(name, selected)) != 1:
                raise ValueError('GUIDE_REVERSE_LINK_MISSING')
