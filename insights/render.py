"""Private reading copies. No tracking, executable content, new ad, pricing, or publish command."""
from hashlib import sha256
from html import escape as e
import json

from .review import fingerprint, validate
from .sitecheck import Page, canonical
from .topics import SOURCES, TOPICS

CSS = """
*{box-sizing:border-box}html{scroll-padding-top:1.5rem}body{margin:0;background:#f4f6f3;color:#162e32;
font:1rem/1.92 -apple-system,BlinkMacSystemFont,"Yu Gothic","Meiryo",sans-serif;overflow-wrap:anywhere}
main,header,footer{max-width:68rem;margin:auto;padding:0 clamp(1rem,4vw,3rem)}
header{display:flex;gap:1rem;justify-content:space-between;align-items:center;padding-block:1.1rem;
font-weight:700;color:#124f48;font-size:.85rem}
header span{color:#7c4210;background:#ffefcf;border:1px solid #e8c698;border-radius:1.8rem;padding:.15rem .75rem}
.hero{background:#103841;color:white;padding:clamp(1.2rem,4vw,3rem);border-radius:1.25rem}
.kicker{font-size:.78rem;font-weight:700;letter-spacing:.08em;color:#a2e1d0;margin:0}
h1{font-size:clamp(1.52rem,4vw,2.45rem);line-height:1.48;margin:.5rem 0 1rem;letter-spacing:.012em;text-wrap:balance}
.dates{display:flex;gap:.25rem 1.2rem;flex-wrap:wrap}.dates span{white-space:nowrap}
.hero p:last-child{max-width:48em;margin-bottom:0;color:#f6fffb}
.frame{display:grid;grid-template-columns:minmax(0,1fr) 14rem;gap:2rem;padding-block:1.25rem}
aside{grid-column:2;grid-row:1;align-self:start;position:sticky;top:1rem}
article{min-width:0}article>p{margin:1rem .25rem}
h2,h3{line-height:1.55}h2{font-size:1.35rem;margin:2.1rem 0 1rem;border-left:4px solid #168071;padding-left:.75rem}
h3{font-size:1.07rem;margin:.4rem 0}a{color:#005c58;text-underline-offset:.23em}a:focus-visible,summary:focus-visible{outline:3px solid #af5512}
aside a,.routes a{display:block;padding:.65rem .5rem;font-weight:700}
aside a{border-bottom:1px solid #d3ddd8;font-size:.93rem}
small,.fine,footer{font-size:.86rem;color:#44585b}.box,details,.routes{padding:1.05rem 1.2rem;border-radius:.95rem;
border:1px solid #d7e0dc;background:white;margin:.8rem 0}
summary{cursor:pointer;font-weight:750;line-height:1.7}summary strong{color:#167064;padding-right:.4rem}
details p{margin:.7rem 0}dl{margin:0;display:grid;grid-template-columns:3.6rem 1fr;gap:.5rem;font-size:.94rem}
dd{margin:0}dt{color:#145c4a;font-weight:700}dt:nth-of-type(2){color:#8b490f}
.next{background:#e2f4ed;border-color:#b4d8c9}.routes a+a{border-top:1px solid #dce4e0}
li{padding:.45rem .2rem}ol{padding-left:1.55rem}footer{padding-block:1.5rem}
@media(max-width:50rem),(max-height:30rem){.frame{display:flex;flex-direction:column;gap:.45rem}
aside{display:flex;gap:.2rem .8rem;flex-wrap:wrap;position:static}aside a{padding:.48rem 0}
.box,details,.routes{padding:1rem}body{line-height:1.8}header{flex-wrap:wrap;gap:.35rem}}
@media print{aside{display:none}.frame{display:block}.hero{background:white;color:black}.hero p:last-child,.kicker{color:#222}}
"""
DISCLOSURE = "この記事に広告リンクはありません。リンク先の自サイトには楽天アフィリエイト広告があります。"
ORIGIN = "公式資料の条件と編集上の判断例を分けて構成した、生成AI支援の下書きです。実機での測定や契約体験に基づく記事ではありません。本人による内容確認と公開承認は未了です。"


def digest(body):
    return sha256(body.encode("utf-8")).hexdigest()


def render(key, card, titles, today):
    validate(key, card, titles, today)
    return _format_record(key, card)


def _format_record(key, card):
    # Identical bytes from the pinned card, independent of the review clock.
    t = TOPICS[key]
    c = {k: e(v) for k, v in card.items() if isinstance(v, str)}
    refs = [SOURCES[k] for k in t.refs]
    checked = min(r.reviewed for r in refs)
    until = min(r.until for r in refs)
    url = canonical("guide-" + key)
    parts, notes = [], []
    heading = {"hub-display": "映像の切り分け", "family-data": "通信費の見直し",
               "android-usb": "USBでの写真転送"}[key]
    for i, (q, check, yes, no, ref) in enumerate(card["steps"], 1):
        index = t.refs.index(ref) + 1
        parts.append(f"""<details open><summary><strong>{i:02d}</strong>{e(q)}</summary>
<p>{e(check)} <a href="#ref-{index}" aria-label="根拠資料{index}">[{index}]</a></p>
<dl><dt>はい</dt><dd>{e(yes)}</dd><dt>いいえ</dt><dd>{e(no)}</dd></dl></details>""")
        notes.append(f"## {i}　{q}\n\n{check}（資料{index}）\n\n- はい → {yes}\n- いいえ → {no}")
    sources = "".join(f'<li id="ref-{i}"><a href="{e(r.url)}">{e(r.title)}</a><br>'
                      f'<small>{r.role} ・ {r.reviewed} 確認</small></li>' for i, r in enumerate(refs, 1))
    routes = "".join(f'<a href="{canonical(k)}">{e(label)} →</a>' for k, label in zip(t.routes, card["links"]))
    # Only first-party, already-released URLs receive a fixed campaign label in the note draft.
    note_links = "\n".join(f"- [{label}]({canonical(k)}?utm_source=note.com&utm_medium=referral"
                           f"&utm_campaign=guide_{key.replace('-', '_')})" for k, label in zip(t.routes, card["links"]))
    citations = "\n".join(f"{i}. [{r.title}]({r.url}) （{r.reviewed} 確認）" for i, r in enumerate(refs, 1))
    html = f"""<!doctype html>
<html lang="ja"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex,nofollow"><meta name="referrer" content="no-referrer">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<link rel="canonical" href="{url}"><title>{c['title']}</title>
<meta name="description" content="{c['lead']}"><style>{CSS}</style></head>
<body><header>noranamani　/　選び方ガイド <span>非公開・確認用</span></header>
<main><div class="hero"><p class="kicker">{heading}　 /　 {len(parts)} つの質問</p>
<h1>{c['title']}</h1><p>{c['lead']}</p></div>
<div class="frame"><aside aria-label="ページ内の目次">
<a href="#start">最初の確認</a><a href="#check">判断の手順</a><a href="#decide">次にすること</a>
<a href="#links">比較とツール</a><a href="#refs">公式資料</a></aside>
<article>
<p class="fine dates"><span>資料確認日　{checked}</span><span>再確認が必要になる日　{until}</span></p>
<div class="box"><strong>このガイドの対象</strong><p>{c['scope']}</p><div class="fine">{c['version']}</div></div>
<h2 id="start">まず、手元で確認すること</h2><p>{c['first']}</p><p>{c['why']}</p>
<h2 id="check">当てはまる方を順に確認</h2><p class="fine">見出しを押すと各項目を折りたためます。条件が分からなければ先に公式窓口で確認してください。</p>
{''.join(parts)}
<div class="box"><strong>考え方の例</strong><p>{c['example']}</p></div>
<h2 id="decide">次にすること</h2><div class="box next"><h3>いまのままで済むとき</h3>{c['skip']}</div>
<h3>判断に迷ったら</h3><p>{c['support']} <a href="#refs">公式資料を確認</a></p>
<h3>変更が必要なときだけ</h3><p>{c['buy']}</p>
<h2 id="links">条件がそろったら比較</h2><div class="routes"><p class="fine">{DISCLOSURE}</p>{routes}</div>
<h2 id="refs">根拠と相談の入口</h2><ol>{sources}</ol><p class="fine">{ORIGIN}</p>
</article></div></main><footer>確認用のため、公開サイトマップには含まれていません。</footer></body></html>
"""
    note = "\n\n".join((
        f"# {card['note_title']}", "【非公開・本人確認用】", DISCLOSURE, card["lead"],
        card["scope"], card["version"], "## まず用意するもの", card["first"],
        card["note_tip"], *notes, "## どこで止めていい？", card["skip"], card["support"],
        "## それでも変更が必要なとき", card["buy"], note_links,
        "## 参照した公式資料", citations, f"{until} 以降は資料の再確認が必要です。{ORIGIN}",
    )) + "\n"
    page = Page(html)
    expected = [canonical(k) for k in t.routes] + [r.url for r in refs]
    if (page.title != card["title"] or page.headings != [page.title] or page.canonicals != [url]
            or page.metadata.get("robots") != "noindex,nofollow" or page.duplicates
            or [h for h in page.hrefs if not h.startswith("#")] != expected
            or any(h[1:] not in page.ids for h in page.hrefs if h.startswith("#"))
            or DISCLOSURE not in html or DISCLOSURE not in note or url in note):
        raise ValueError("draft-layout")
    manifest = {"state": "review-only", "ownerApproval": None, "publishable": False, "topic": key,
                "canonicalProposal": url, "inPublicSitemap": False,
                "reviewBeforeJST": str(until), "facts": fingerprint(key, card),
                "checks": [s[-1] for s in card["steps"]],
                "hashes": {"site.html": digest(html), "note.md": digest(note)}}
    return {"site.html": html, "note.md": note,
            "review.json": json.dumps(manifest, ensure_ascii=False, sort_keys=True, indent=2) + "\n"}
