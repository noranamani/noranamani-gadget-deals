"""Rehearse individual guide changes on a temporary site copy. Never creates a release."""
from hashlib import sha256
from html import escape
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from .render import CSS, DISCLOSURE, ORIGIN, digest
from .sitecheck import Page, audit, canonical
from .topics import SOURCES, TOOLS, TOPICS
from .workspace import checked, finish_folder, inputs, inventory, verified_copy

ROBOTS = '<meta name="robots" content="noindex,nofollow">'
PRIVATE = "【非公開・本人確認用】"
PUBLIC_NOTE = "公式資料と編集上の判断例を分けて紹介しています。実機測定や契約体験に基づく記事ではありません。"
LABEL = '<span>非公開・確認用</span>'
FOOTER = '確認用のため、公開サイトマップには含まれていません。'


def once(body, old, new):
    if not old or body.count(old) != 1:
        raise ValueError("ambiguous-marker")
    return body.replace(old, new, 1)


def proposal(key, saved, title):
    """Reader text for the rehearsal only. The calling command never exports an indexable page."""
    slug = "guide-" + key
    site, note = saved["site.html"], saved["note.md"]
    note = once(once(note, PRIVATE + "\n\n", ""), ORIGIN, PUBLIC_NOTE)
    crumb = {"@context": "https://schema.org", "@type": "BreadcrumbList", "itemListElement": [
        {"@type": "ListItem", "position": 1, "name": "トップ", "item": canonical("index")},
        {"@type": "ListItem", "position": 2, "name": title, "item": canonical(slug)}]}
    ld = json.dumps(crumb, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
    home = '<a href="index.html">トップ</a>'
    site = once(once(once(site, ORIGIN, PUBLIC_NOTE), LABEL, home), FOOTER, "掲載条件は公式資料でご確認ください。")
    site = once(site, ROBOTS, '<script type="application/ld+json">' + ld + '</script>')
    for route in TOPICS[key].routes:
        kind = "tool" if route in TOOLS else "comparison" if route.startswith("comparison-") else "category"
        site = once(site, f'href="{canonical(route)}"', f'href="{route}.html" data-guide="{kind}"')
    if any(token in site + note for token in (PRIVATE, "非公開", "確認用", "承認は未了", "noindex")):
        raise ValueError("review-flag")
    if (Page(site).canonicals != [canonical(slug)] or DISCLOSURE not in site or DISCLOSURE not in note
            or any(f"]({canonical(route)}?utm_source=note.com&utm_medium=referral"
                   f"&utm_campaign=guide_{key.replace('-', '_')})" not in note for route in TOPICS[key].routes)):
        raise ValueError("routing")
    return site, note


GUIDE_STYLE = """
.read-guide{max-width:55rem;margin:auto;overflow-wrap:anywhere;line-height:1.9}
.read-guide .hero{padding:clamp(1rem,4vw,2rem);background:#103841;border-radius:1rem;color:white}
.read-guide .hero h1{font-size:clamp(1.4rem,3.5vw,2.3rem);line-height:1.5;letter-spacing:normal;text-wrap:balance}
.read-guide .hero p{color:inherit;margin-bottom:0}.read-guide .frame{display:block}
.read-guide .hero .kicker{font-size:.84rem;font-weight:bold;color:#a2e1d0;margin:0 0 .5rem}
.read-guide aside{position:static;display:flex;flex-wrap:wrap;gap: .3rem 1rem;padding:.8rem 0}
.read-guide aside a,.read-guide .routes a{padding:.65rem 0;text-decoration:underline}
.read-guide details,.read-guide .box,.read-guide .routes{margin:.85rem 0;padding:1rem;
border-radius:.95rem;background:#fff;border:1px solid #d2dcda;color:#162e32}
.read-guide .next{background:#e2f4ed}.read-guide .routes a{display:block}
.read-guide summary{cursor:pointer;font-weight:700}.read-guide summary strong{margin-right:.6rem}
.read-guide dl{margin:0;display:grid;grid-template-columns:3.6rem 1fr;gap:.4rem}
.read-guide dt{font-weight:700;color:#145c4a}.read-guide dd{margin:0}
.read-guide h2{margin:1.7rem 0 .6rem;line-height:1.5;font-size:1.3rem}
.read-guide [id],.read-guide summary{scroll-margin-top:9rem}
.read-guide .fine,.read-guide small{color:#44585b;font-size:.9rem}
.read-guide .dates span{display:inline-block;margin-right:.7rem}
.read-guide ol{padding-left:1.5rem}.read-guide li{margin-top:.65rem}
"""


def layout_inputs(key, reader):
    """Arguments for an isolated rehearsal of build_site.layout. Never write or register a guide."""
    slug = "guide-" + key
    page = Page(reader)
    if (key not in TOPICS or page.canonicals != [canonical(slug)] or page.headings != [page.title]
            or "noindex" in reader or DISCLOSURE not in reader or page.duplicates
            or reader.count("<main>") != 1 or reader.count("</main>") != 1):
        raise ValueError("reader-template")
    body = reader.partition("<main>")[2].partition("</main>")[0]
    if (any(tag in body for tag in ("<script", "<form", "<iframe", "data-affiliate", "afl.rakuten"))
            or body.count('data-guide="') != len(TOPICS[key].routes)):
        raise ValueError("reader-content")
    crumb = ('<nav class="breadcrumb" aria-label="パンくず"><a href="index.html">ホーム</a>'
             f'<span>›</span><span>{escape(TOPICS[key].intent)}</span></nav>')
    return {"title": page.title, "description": page.metadata["description"],
            "body": crumb + '<div class="read-guide">' + body + '</div>',
            "canonical_file": slug + ".html", "page_css": GUIDE_STYLE, "active_page": "guide"}


def snapshot(site):
    names = {"robots.txt", "sitemap.xml"} | {p.name for p in site.glob("*.html")}
    if len(names) > 500 or any(not re.fullmatch(r"[a-z0-9-]+\.html|robots\.txt|sitemap\.xml", n) for n in names):
        raise ValueError("unexpected-page")
    data = {}
    for name in sorted(names):
        path = checked(site / name)
        if not path.is_file() or path.stat().st_size > 8 * 1024 * 1024:
            raise ValueError("page-size")
        data[name] = path.read_bytes()
    return data


def rehearsal(root, site, initial, articles):
    """Test both apply and reverse transformations, without copying credentials or a release receipt."""
    original = snapshot(checked(site))
    with TemporaryDirectory(dir=root) as scratch:
        trial = Path(scratch)
        for name, data in original.items():
            (trial / name).write_bytes(data)
        if audit(trial) != initial:
            raise ValueError("changed-site")
        edits = []

        def insert(name, marker, markup):
            path = trial / name
            text = path.read_bytes().decode("utf-8")
            if markup in text:
                raise ValueError("existing-insertion")
            path.write_bytes(once(text, marker, markup + marker).encode())
            edits.append((path, markup))

        for key, title, html in articles:
            slug = "guide-" + key
            with (trial / (slug + ".html")).open("xb") as out:
                out.write(html.encode())
            insert("sitemap.xml", "</urlset>", f"<url><loc>{canonical(slug)}</loc></url>")
            for route in TOPICS[key].routes:
                insert(route + ".html", "</main>",
                       f'<p><a href="{slug}.html">関連ガイド　{escape(title)}</a></p>')
        proposed = audit(trial)
        proposed.pop("titles")
        if proposed["pages"] != initial["pages"] + len(articles):
            raise ValueError("count")
        for path, markup in reversed(edits):
            text = once(path.read_bytes().decode(), markup, "")
            path.write_bytes(text.encode())
        for key, _, _ in articles:
            (trial / ("guide-" + key + ".html")).unlink()
        if snapshot(trial) != original or audit(trial) != initial or snapshot(site) != original:
            raise ValueError("rollback")
    hashes = {name: sha256(raw).hexdigest() for name, raw in original.items()}
    return {"before": {k: v for k, v in initial.items() if k != "titles"}, "trial": proposed,
            "rollbackByteMatch": True, "referenceSha256": digest(json.dumps(hashes, sort_keys=True))}


STYLE = CSS + """
body{background:#f3f5f0}main{max-width:60rem;padding-bottom:2rem}
.mark{background:#fff3d7;color:#74400a;padding:.55rem 1rem;border-radius:.65rem;font-size:.9rem}
.pair{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,19rem),1fr));gap:1rem}
.pair section{display:flex;flex-direction:column;margin:0}.pair a{display:block;margin-top:auto;
padding:.7rem;background:#005d58;color:white;text-align:center;border-radius:.55rem;text-decoration:none}
.pair h3{font-size:1.12rem;margin:1rem 0}.pair small{margin-bottom:.7rem}
.tag{letter-spacing:.08em;color:#0d5a56;font-weight:bold}.prose{max-width:47rem;background:white;
padding:clamp(1rem,4vw,2.25rem);border-radius:1rem;margin:0 auto}.prose h1{font-size:1.55rem}
.prose h2{font-size:1.14rem}.prose p{white-space:pre-wrap}.prose small{display:block}
@media(max-height:42rem){aside{position:static}}"""


def private_document(title, body):
    return f"""<!doctype html><html lang="ja"><head><meta charset="utf-8">{ROBOTS}
<meta name="viewport" content="width=device-width, initial-scale=1"><meta name="referrer" content="no-referrer">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>{escape(title)}</title><style>{STYLE}</style></head><body>
<header>noranamani　/　原稿確認 <span>非公開・未承認</span></header><main>{body}</main></body></html>
"""


def previews(key, site, note, card, until, hashes):
    base = '<a href="index.html">確認一覧に戻る</a>'
    # Keep only local navigation active. No external requests or live analytics in either reading view.
    raw, scripts = re.subn(r'<script type="application/ld\+json">.*?</script>', ROBOTS, site)
    if scripts != 1 or "<script" in raw:
        raise ValueError("unexpected-script")
    raw = re.sub(r'<a href="(?!#)[^"]*"[^>]*>([^<]+)</a>', r'<strong>\1</strong>', raw)
    raw = once(raw, "</header>", base + " " + LABEL + "</header>")
    raw = once(raw, "</style>", ".routes strong{display:block;padding:.6rem} @media(max-height:42rem)"
               "{aside{position:static}}</style>")
    raw = once(raw, "<article>", '<article><p class="fine">外部遷移を止めた確認版です。出典URLと案内先は一覧にあります。</p>')
    body = [base, '<p class="mark">note用の読み見本です。実際の投稿画面では改行やリンクの表示が変わります。</p>',
            '<article class="prose">']
    for paragraph in note.strip().split("\n\n"):
        if paragraph.startswith("# "):
            body.append("<h1>" + escape(paragraph[2:]) + "</h1>")
        elif paragraph.startswith("## "):
            body.append("<h2>" + escape(paragraph[3:]) + "</h2>")
        else:
            block = re.sub(r"\[([^\]]+)\]\((https://[^)]+)\)", r"<strong>\1</strong><small>\2</small>",
                           escape(paragraph))
            body.append("<p>" + block + "</p>")
    files = {f"{key}-site.html": raw, f"{key}-note.html": private_document(
        card["note_title"], "".join(body) + "</article>")}
    topic = TOPICS[key]
    section = [f'<h2>{escape(topic.intent)}</h2><p>根拠の再確認が必要になる日　{until}（日本時間）</p>',
               '<div class="pair">']
    for medium, caption, field in (("site", "サイト", "title"), ("note", "note", "note_title")):
        section.append(f'<section class="box"><div class="tag">{caption}用</div><h3>{escape(card[field])}</h3>'
                       f'<small>確認番号　{hashes[medium][:12]}</small>'
                       f'<a href="{key}-{medium}.html">{caption}原稿を読む</a></section>')
    route_names = "、".join(escape(canonical(route)) for route in topic.routes)
    refs = "".join(f"<li>{escape(SOURCES[r].title)}（{SOURCES[r].reviewed} 確認）<br>"
                   f"<small>{escape(SOURCES[r].url)}</small></li>" for r in topic.refs)
    section.append(f'</div><details><summary>固定URL・関連記事・公式資料</summary>'
                   f'<p>サイト公開案　{canonical("guide-" + key)}</p><p>相互リンク案　{route_names}</p>'
                   f'<p>noteは既存ページだけを案内。週次価格ウォッチとは別の投稿素材です。</p><ol>{refs}</ol></details>')
    return files, "".join(section)


def proof(root, site, checks, today, selection=None):
    saved, cards = inventory(root), inputs(root)
    keys = sorted(saved if selection is None else selection)
    if not keys or len(set(keys)) != len(keys) or not set(keys) <= saved.keys():
        raise ValueError("proof-selection")
    files, items, articles, sections = {}, [], [], []
    for key in keys:
        card = cards[key]
        copy = verified_copy(saved[key], key, card, checks["titles"], today)
        m = json.loads(copy["review.json"])
        site_text, note = proposal(key, copy, card["title"])
        parts = layout_inputs(key, site_text)
        hashes = {"site": digest(site_text), "note": digest(note)}
        previews_by_name, section = previews(key, site_text, note, card, m["reviewBeforeJST"], hashes)
        files.update(previews_by_name)
        sections.append(section)
        articles.append((key, card["title"], site_text))
        for medium in ("site", "note"):
            items.append({"topic": key, "medium": medium, "ownerApproval": None, "facts": m["facts"],
                          "reviewBeforeJST": m["reviewBeforeJST"], "readerSha256": hashes[medium],
                          "originalSha256": m["hashes"]["site.html" if medium == "site" else "note.md"],
                          "layoutSha256": digest(json.dumps(parts, sort_keys=True)) if medium == "site" else None,
                          "urlProposal": m["canonicalProposal"] if medium == "site" else None,
                          "related": list(TOPICS[key].routes)})
    trial = rehearsal(root, site, checks, articles)
    heading = f"""<div class="hero"><p class="kicker">{today}　/　本人確認用</p>
<h1>公開前の原稿を確認する</h1><p>サイトとnoteの原稿を別々に確認できます。公開する場合は媒体と確認番号を指定してください。ここから公開・投稿されることはありません。</p></div>
<p class="mark">{escape(ORIGIN)} 料金・仕様や条件が変わった場合は期限内でも保留してください。</p>"""
    foot = (f'<p class="fine">隔離試験のみ。サイトマップ {trial["before"]["sitemap"]}件 → '
            f'{trial["trial"]["sitemap"]}件。元の内容への復元を照合済み。公開時は改めて通常の検証が必要です。</p>')
    files["index.html"] = private_document("原稿の確認", heading + "".join(sections) + foot)
    manifest = {"schema": 1, "dateJST": str(today), "publishable": False, "drafts": items, "simulation": trial,
                "previews": {name: digest(data) for name, data in files.items()}}
    files["manifest.json"] = json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    path = checked(root / "reports" / ("proof-" + str(today) + "-" + digest(files["manifest.json"])[:16]))
    if path.exists():
        if (not path.is_dir() or set(files) != {p.name for p in path.iterdir()} or
                any(checked(path / n).read_bytes() != body.encode() for n, body in files.items())):
            raise ValueError("proof-changed")
    else:
        with TemporaryDirectory(dir=root) as scratch:
            stage = Path(scratch) / "review"
            stage.mkdir()
            for name, body in files.items():
                (stage / name).write_bytes(body.encode())
            finish_folder(stage, path)
    return path.name, manifest
