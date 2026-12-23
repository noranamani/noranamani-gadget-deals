#!/usr/bin/env python3
from __future__ import annotations

import html
import json
import re
from unicodedata import normalize
from datetime import datetime, timedelta, timezone
from pathlib import Path

from affiliate_quality import (displayable, listing_period, merchant_promotion_claim,
                               recommendable, variant_price_uncertain)
from sim_optimizer import SIM_STYLE, sim_page
from product_selector import MAX_PER_CATEGORY, SELECTOR_STYLE, selector_page
import charger_planner
import buying_cost
import missing_page
import reviewed_guides
from price_freshness import decorate

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
ASSETS = DOCS / "assets"
DATA = ROOT / "data"
CONFIG = ROOT / "config"
HOME_CATEGORY_LIMIT = 3


def load(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def esc(v) -> str:
    return html.escape(str(v or ""), quote=True)


def yen(v) -> str:
    try:
        return f"¥{int(v):,}"
    except Exception:
        return "-"


def pct(v) -> str:
    if v is None:
        return ""
    return f"{float(v):.1f}%"


def format_updated_at(value) -> str:
    if not value:
        return "未更新"
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        jst = dt.astimezone(timezone(timedelta(hours=9)))
        return jst.strftime("%Y/%m/%d %H:%M 更新")
    except (TypeError, ValueError):
        return str(value)


def category_filename(category_id: str) -> str:
    return f"category-{category_id}.html"


def comparison_filename(comparison_id: str) -> str:
    return f"comparison-{comparison_id}.html"


def item_matches_comparison(item: dict, spec: dict) -> bool:
    text = normalize("NFKC", str(item.get("name") or "")).casefold()
    slug = str(spec.get("id") or "")
    # Substring matches confuse a prepaid 5GB data allowance and 5GHz Wi-Fi with 5G service.
    if slug == "mobile-router-5g" and not re.search(r"(?<![0-9.])5g(?![a-z0-9]|帯|ヘルツ|バイト)", text):
        return False
    unit = re.fullmatch(r"(?:usb-charger|microsd)-([0-9]+)(w|gb)", slug)
    if unit and not re.search(r"(?<![0-9.])" + unit[1] + r"\s*" + unit[2] + r"(?![a-z0-9]|/s)", text):
        return False
    for group in spec.get("includeAnyGroups", []):
        terms = [normalize("NFKC", str(term)).casefold() for term in group if str(term).strip()]
        if terms and not any(term in text for term in terms):
            return False
    for term in spec.get("excludeAny", []):
        if normalize("NFKC", str(term)).casefold() in text:
            return False
    return True


def comparison_price_is_uncertain(item: dict, spec: dict) -> bool:
    variant_type = str(spec.get("priceVariantType") or "")
    if not variant_type:
        return False
    text = str(item.get("name") or "").lower()
    if variant_type == "power":
        values = {int(x) for x in re.findall(r"(?<!\d)(\d{1,3})\s*w\b", text, flags=re.IGNORECASE)}
        return len(values) > 1
    if variant_type == "capacity":
        values = {(number, unit) for number, unit in re.findall(r"(?<![a-z0-9])(\d+(?:\.\d+)?)\s*(gb|tb)\b", text, flags=re.IGNORECASE)}
        return len(values) > 1
    return False


def unique_current_items(products: dict) -> list[dict]:
    by_code = {}
    for cat in products.get("categories", []):
        for item in cat.get("items", []):
            code = str(item.get("code") or "")
            if not code:
                continue
            current = by_code.get(code)
            if current is None or float(item.get("dropPct") or -999) > float(current.get("dropPct") or -999):
                by_code[code] = item
    return list(by_code.values())


def current_safe_deals(products: dict, now: datetime) -> list[dict]:
    """Render only currently listed offers, never orphaned deal snapshots.

    Collection can retain a deal that did not make the top-N category listing.
    The website audit deliberately allows only links from those listed items.
    Use the current category object itself to prevent a mismatched deal snapshot
    from introducing a price or destination that differs from the listing.
    """
    listed = {}
    for category in products.get("categories", []):
        for item in category.get("items", []):
            code = str(item.get("code") or "")
            group = str(item.get("categoryId") or "")
            url = str(item.get("url") or "")
            if code and group and url and displayable(item):
                listed[(code, group, url)] = item
    safe, seen = [], set()
    for deal in products.get("deals", []):
        key = (str(deal.get("code") or ""),
               str(deal.get("categoryId") or ""),
               str(deal.get("url") or ""))
        item = listed.get(key)
        if (not item or key in seen or not deal.get("isDeal")
                or not item.get("isDeal") or not recommendable(item, now)):
            continue
        safe.append(item)
        seen.add(key)
    return safe


def affiliate_attrs(item: dict, placement: str) -> str:
    """Public, non-secret GA4 dimensions. Never put full tracked URLs in events."""
    return (f' data-affiliate-code="{esc(item.get("code"))}"'
            f' data-affiliate-category="{esc(item.get("categoryId"))}"'
            f' data-affiliate-placement="{esc(placement)}"')


def product_card(item: dict, editorial_reason: str = "", sort_order: int = 0,
                 price_uncertain: bool = False, placement: str = "card", *,
                 cost_record: str = "") -> str:
    now = datetime.now(timezone.utc)
    period = listing_period(item, now)
    price_uncertain = price_uncertain or variant_price_uncertain(item)
    safe = recommendable(item, now) and not price_uncertain

    img = esc(item.get("image"))
    image_html = (f'''<img src="{img}" alt="" loading="lazy" decoding="async" onerror="this.hidden=true;this.nextElementSibling.style.display='grid'">'''
        '<div class="noimg" style="display:none">画像なし</div>') if img else '<div class="noimg">画像なし</div>'
    badges = []
    if price_uncertain:
        badges.append('<span class="badge variant">仕様・表示価格要確認</span>')
    if period == "upcoming":
        badges.append('<span class="badge variant">掲載開始前</span>')
    elif period == "ended":
        badges.append('<span class="badge variant">掲載期間終了</span>')
    elif period == "unverified":
        badges.append('<span class="badge variant">掲載期間未確認</span>')
    if safe and item.get("dealLevel") == "strong":
        badges.append('<span class="badge strong">大幅値下げ候補</span>')
    elif safe and item.get("isDeal"):
        badges.append('<span class="badge deal">特価候補</span>')
    if item.get("postageIncluded"):
        badges.append('<span class="badge">送料無料</span>')
    if int(item.get("pointRate") or 1) > 1:
        badges.append(f'<span class="badge">ポイント{int(item["pointRate"])}倍</span>')
    drop = item.get("dropPct")
    history_line = ""
    if safe and drop is not None and item.get("baselinePrice"):
        if float(drop) >= 0:
            change_text = f"{pct(drop)}安"
        else:
            change_text = f"{pct(abs(float(drop)))}高"
        history_line = f'<div class="history">履歴中央値 {yen(item["baselinePrice"])} → 現在 {yen(item["price"])}（{change_text}）</div>'
    reason = f'<p class="reason">{esc(editorial_reason)}</p>' if editorial_reason else ""
    data_price = int(item.get("price") or 0)
    data_score = -999.0 if not safe else float(item.get("score") or 0)
    data_reviews = int(item.get("reviewCount") or 0)
    data_drop = -999.0 if not safe else (float(drop) if drop is not None else -999.0)
    data_variant = 0 if safe else 1
    price_html = f'<div class="price">{yen(item.get("price"))}</div>'
    meta_html = f'<div class="meta">★ {float(item.get("reviewAverage") or 0):.2f} / {int(item.get("reviewCount") or 0):,}件 ・ 比較スコア {float(item.get("score") or 0):.1f}</div>'
    variant_note = ""
    if not safe:
        price_html = f'<div class="price"><span class="price-prefix">表示価格</span> {yen(item.get("price"))}</div>'
        meta_html = f'<div class="meta">★ {float(item.get("reviewAverage") or 0):.2f} / {int(item.get("reviewCount") or 0):,}件 ・ 価格比較対象外</div>'
        if price_uncertain:
            variant_note = '<p class="variant-note">容量・出力などの仕様選択があり、表示価格が希望する仕様の価格とは限りません。販売ページで価格をご確認ください。</p>'
        else:
            variant_note = '<p class="variant-note">楽天API上の掲載開始・終了時刻について確認が必要です。購入先で最新の掲載状況をご確認ください。</p>'
    if period == "upcoming":
        variant_note += f'<p class="variant-note">楽天API上の掲載開始予定：{esc(item.get("saleStart"))}（日本時間）。販売・セール開始を保証するものではありません。</p>'
    if merchant_promotion_claim(item):
        variant_note += '<p class="variant-note">セール・クーポン等は販売店の商品名に含まれる表記です。現在の適用条件は確認できていません。</p>'
    return f'''<article class="product-card" data-order="{sort_order}" data-price="{data_price}" data-score="{data_score}" data-reviews="{data_reviews}" data-drop="{data_drop}" data-variant="{data_variant}">
      <a class="product-image" href="{esc(item.get('url'))}" rel="sponsored nofollow noopener" target="_blank" aria-label="{esc(item.get('name'))}：楽天市場の商品ページを新しいタブで開く"{affiliate_attrs(item, placement + ":image")}>{image_html}</a>
      <div class="product-body">
        <div class="badges">{''.join(badges)}</div>
        <h3><a class="product-title-link" href="{esc(item.get('url'))}" rel="sponsored nofollow noopener" target="_blank"{affiliate_attrs(item, placement + ":title")}>{esc(item.get('name'))}</a></h3>
        {price_html}
        {meta_html}
        {history_line}{cost_record if safe and placement == "category-card" else ""}
        {variant_note}
        {reason}
        <div class="shop">{esc(item.get('shopName'))}</div>
        <p class="purchase-disclosure">広告・PR｜楽天市場</p>
        <a class="cta" href="{esc(item.get('url'))}" rel="sponsored nofollow noopener" target="_blank"{affiliate_attrs(item, placement + ":button")}>楽天市場で仕様・価格を確認</a>
      </div>
    </article>'''


def free_tool_schema(site: dict, active_page: str, canonical_file: str,
                     description: str) -> str:
    """Machine-readable, factual metadata for the browser-based free tools.

    No fabricated reviews, ratings, live mobile tariffs, or ranking promises.
    Only the canonical tool URLs get WebApplication markup.
    """
    details = {
        "sim-optimizer": ("sim-optimizer.html", "家族の通信費・格安SIM見直し診断",
                          "FinanceApplication"),
        "product-selector": ("product-selector.html", "ガジェット選定・価格比較ツール",
                             "ShoppingApplication"),
        "charger-planner": (charger_planner.FILENAME, charger_planner.TITLE, "UtilitiesApplication"),
    }
    if active_page not in details:
        return ""
    filename, name, category = details[active_page]
    if canonical_file != filename:
        raise ValueError("FREE_TOOL_CANONICAL_MISMATCH")
    site_url = str(site.get("site_url") or "").rstrip("/")
    if not site_url.startswith("https://"):
        raise ValueError("FREE_TOOL_SITE_URL_INVALID")
    url = site_url + "/" + filename
    schema = {
        "@context": "https://schema.org",
        "@type": "WebApplication",
        "@id": url + "#webapp",
        "name": name,
        "url": url,
        "description": description,
        "applicationCategory": category,
        "operatingSystem": "Any",
        "isAccessibleForFree": True,
        "inLanguage": "ja",
        "offers": {"@type": "Offer", "price": 0, "priceCurrency": "JPY"},
    }
    # Safe inside <script> even if a future description contains HTML.
    payload = json.dumps(schema, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
    return '<script type="application/ld+json">' + payload + '</script>'


def selector_entry(site, category, *, from_comparison=False):
    """Offer only a category that survived the existing selector's eligibility checks."""
    if category and category in site.get("_selector_categories", ()) and re.fullmatch(r"[a-z0-9-]+", category):
        caption = "同じカテゴリ全体を予算で絞る" if from_comparison else "このカテゴリを予算で絞る"
        scope = ("<p>比較中の出力・容量などの条件は引き継ぎません。候補の仕様を再確認してください。</p>"
                 if from_comparison else "")
        return (f'<p><a class="category-chip" data-guide="tool" href="product-selector.html#pick-{category}">'
                f'{caption}</a></p>' + scope)
    return ('<p><a class="category-chip" data-guide="tool" href="product-selector.html">'
            'ガジェット選定・価格比較ツールを使う</a></p>')


GUIDE_EVENTS = r"""
document.addEventListener("click", function(event) {
  if (!event.isTrusted || event.defaultPrevented || typeof window.gtag !== "function") return;
  const link = event.target.closest("main a[data-guide]");
  if (!link || !/^(?:product-selector\.html(?:#(?:pick-[a-z0-9-]+|from-planner))?|(?:charger-planner|sim-optimizer|category-[a-z0-9-]+|comparison-[a-z0-9-]+)\.html)$/.test(link.getAttribute("href"))) return;
  try {
    if (new URL(link.href).origin !== location.origin) return;
    const type = link.dataset.guide;
    if (!["tool", "comparison", "category"].includes(type)) return;
    window.gtag("event", "gadget_navigation", {destination_type: type, transport_type: "beacon"});
  } catch (_) { /* Internal links must work without analytics. */ }
});
"""


def layout(site: dict, title: str, body: str, description: str = "",
           active_category_id: str = "", active_page: str = "",
           canonical_file: str = "", page_css: str = "") -> str:
    site_name = esc(site.get("site_name", "noranamani GADGET DEALS"))
    desc = esc(description or site.get("tagline", "ガジェットの価格比較と特価候補"))
    canonical = ""
    if canonical_file and site.get("site_url"):
        if not re.fullmatch(r"[a-z0-9-]+\.html", canonical_file):
            raise ValueError("CANONICAL_FILENAME_INVALID")
        canonical_url = str(site["site_url"]).rstrip("/") + "/" + canonical_file
        canonical = (
            f'<link rel="canonical" href="{esc(canonical_url)}">'
            f'<meta property="og:url" content="{esc(canonical_url)}">'
            f'<meta property="og:type" content="website">'
            f'<meta property="og:title" content="{esc(title)} | {site_name}">'
            f'<meta property="og:description" content="{desc}">'
        )
    if active_page == "home" and canonical_file == "index.html":
        body += (
            '<section class="guide-box" aria-labelledby="related-sites-title">'
            '<h2 id="related-sites-title">おでかけ・暮らしに役立つ関連サイト</h2>'
            '<p>同じ運営者が公開している無料の情報サイトです。</p>'
            '<ul><li><a href="https://harima-yorimichi.pages.dev/">はりまよりみち</a>：'
            '播磨の立ち寄り先、家族旅行のプランと旅行費用の計算。</li>'
            '<li><a href="https://harima-gacha-navi.pages.dev/">播磨ガチャ入荷ナビ</a>：'
            '地域別にガチャ店舗の公式情報と新規掲載情報を確認。</li></ul></section>'
        )
    # Visitors arriving directly from search may never see the home page.
    # Offer the existing tools beside the comparison task without adding tracking
    # parameters, changing product links, or exposing any user-entered values.
    if active_category_id or active_page in {"comparisons", "deals", "price-drops"} or canonical_file == "categories.html":
        parent = site.get("_comparison_parents", {}).get(canonical_file)
        hint = ""
        if active_category_id == "usb-c-hub":
            hint = ("<p><strong>映像が出ない場合</strong>　手元のPCの型番と使う端子を控え、"
                    "PCとハブの説明書で映像出力の条件を照合してください。"
                    "設定や接続先の見直しで映れば、買い替えは不要です。</p>")
        tools = (
            '<nav class="guide-box" aria-label="無料比較ツールへの案内">'
            '<h2>条件を指定して商品を探す</h2>'
            f'{hint}'
            '<p>予算上限・最低レビュー件数・比較スコアで掲載候補を絞り込めます。'
            f'各カテゴリの比較可能な商品を最大{MAX_PER_CATEGORY}件掲載する無料ツールです。</p>'
            + selector_entry(site, parent or active_category_id, from_comparison=bool(parent))
        )
        if active_category_id in {"usb-charger", "usb-c-cable"} or canonical_file in {
                "comparison-usb-charger-65w.html", "comparison-usb-charger-100w.html"}:
            tools += ('<p>パソコンとスマホを一緒に充電する方へ。合計と各ポートの配分を確認できます。</p>'
                      '<p><a class="category-chip" data-guide="tool" href="charger-planner.html">必要なワット数を計算する</a></p>')
        if active_category_id == "mobile-router":
            tools += (
                '<p>回線契約の料金も見直す場合は、現在の契約と乗り換え候補の初年度総額を比較できます。</p>'
                '<p><a class="category-chip" data-guide="tool" href="sim-optimizer.html">家族の通信費・格安SIM見直し診断</a></p>'
            )
        tools += '</nav>'
        body = body.replace("</section>", "</section>" + tools, 1) if "</section>" in body else body + tools
    if site.get("_guides"):
        related = reviewed_guides.related(canonical_file, site["_guides"])
        if active_page == "home" and canonical_file == "index.html":
            # Keep the shortcuts first. Both price-history states share this
            # section. Older layouts without it still get the original links.
            first, marker, rest = body.partition('<section class="price-drop-home">')
            body = first + related + marker + rest
        else:
            body += related
    tool_jsonld = free_tool_schema(site, active_page, canonical_file,
                                    description or str(site.get("tagline") or ""))
    category_queries = load(CONFIG / "queries.json", [])
    analytics_cfg = load(CONFIG / "analytics.json", {})
    measurement_id = str(analytics_cfg.get("ga4_measurement_id") or "").strip()
    if measurement_id and not re.fullmatch(r"G-[A-Z0-9]{6,16}", measurement_id):
        raise ValueError("GA4_MEASUREMENT_ID_INVALID")
    analytics_tag = ""
    if measurement_id:
        analytics_tag = (
            f'<script async src="https://www.googletagmanager.com/gtag/js?id={measurement_id}"></script>'
            '<script>window.dataLayer=window.dataLayer||[];'
            'function gtag(){dataLayer.push(arguments);}'
            'gtag("js",new Date());'
            f'gtag("config","{measurement_id}");</script>'
        )

    category_nav_parts = []
    for row in category_queries:
        if not isinstance(row, dict):
            continue
        category_id = str(row.get("id") or "")
        active_class = ' class="active"' if category_id == active_category_id else ""
        category_nav_parts.append(
            f'<a{active_class} href="{esc(category_filename(category_id))}">{esc(row.get("name"))}</a>'
        )
    category_nav = "".join(category_nav_parts)
    home_class = ' class="active"' if active_page == "home" else ""
    comparisons_class = ' class="active"' if active_page == "comparisons" else ""
    drops_class = ' class="active"' if active_page == "price-drops" else ""
    deals_class = ' class="active"' if active_page == "deals" else ""
    sim_class = ' class="active"' if active_page == "sim-optimizer" else ""
    selector_class = ' class="active"' if active_page == "product-selector" else ""
    # The historical two-tool recovery also calls layout(). It cannot link to
    # files outside its fixed archive. Only a complete build emits this link.
    power_attr = ' class="active" aria-current="page"' if active_page == "charger-planner" else ""
    power_nav = (f'<a{power_attr} href="charger-planner.html">充電器の出力計算</a>'
                 if site.get("_planner_built") else "")
    if active_page == "home" and 'id="choose-by-need"' in body:
        page_css += NEED_STYLE
    css_tag = f"<style>{page_css}</style>" if page_css else ""
    guide_events = GUIDE_EVENTS if analytics_tag and 'data-guide="' in body else ""
    # Keep the reviewed <main> and campaign insertion point intact. Jump past
    # both navigation blocks to the visible heading with native focus.
    skip = ""
    if body.count("<h1>") == 1 and 'id="page-heading"' not in body:
        skip = '<a class="skip-link" href="#page-heading">本文へ移動</a>'
        body = body.replace("<h1>", '<h1 id="page-heading" tabindex="-1">', 1)
    sidebar = f'''<aside class="side-nav" aria-label="カテゴリナビゲーション">
      <div class="side-nav-title">カテゴリ</div>
      <a{home_class} href="index.html">ホーム</a>
      {category_nav}
      <a{comparisons_class} href="comparisons.html">条件別比較</a>
      <a{drops_class} href="price-drops.html">値下がりランキング</a>
      <a{deals_class} href="deals.html">今日の特価候補</a>
      <a{sim_class} href="sim-optimizer.html">通信費診断</a>
      <a{selector_class} href="product-selector.html">ガジェット選定</a>
      {power_nav}
    </aside>'''
    markup = f'''<!doctype html>
<html lang="ja"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{esc(title)} | {site_name}</title>
<meta name="description" content="{desc}">
{canonical}
<meta name="google-site-verification" content="SOlcKHA0_jr9rUKvudZcu9H27wc2si9Kq6B4anfCE6U" />
<link rel="stylesheet" href="assets/style.css">
{css_tag}
{analytics_tag}
{tool_jsonld}
</head><body{' id="from-planner"' if canonical_file == "product-selector.html" else ""}>{skip}
<header><div class="wrap header-inner"><a class="brand" href="index.html">{site_name}</a><nav><a href="comparisons.html">条件別比較</a><a href="price-drops.html">値下がりランキング</a><a href="deals.html">今日の特価候補</a><a href="methodology.html">比較方法</a><a href="sim-optimizer.html">通信費診断</a><a href="{esc(site.get('note_url'))}" target="_blank" rel="noopener">実体験note</a></nav></div></header>
<div class="site-shell">{sidebar}<main class="main-content">{body}</main></div>
<footer><div class="wrap"><p>このサイトには楽天アフィリエイトのリンクが含まれます。価格・在庫等は取得時点の情報です。購入前に販売ページをご確認ください。</p><p><a href="privacy.html">運営・プライバシー</a> ・ Supported by Rakuten Developers</p></div></footer>
<script>
{guide_events}document.addEventListener("click", function(event) {{
  const link = event.target.closest("a[data-affiliate-code]");
  if (!link || typeof window.gtag !== "function") return;
  try {{
    const destination = new URL(link.href, location.href);
    if (destination.hostname !== "hb.afl.rakuten.co.jp" || !destination.pathname.startsWith("/hgc/")) return;
    window.gtag("event", "affiliate_click", {{
      item_code: link.dataset.affiliateCode,
      item_category: link.dataset.affiliateCategory,
      link_placement: link.dataset.affiliatePlacement,
      link_target: "rakuten",
      transport_type: "beacon"
    }});
  }} catch (_) {{ /* Analytics must never prevent shopping navigation. */ }}
}});
document.addEventListener("click", function(event) {{
  const button = event.target.closest("[data-sort]");
  if (!button) return;
  const grid = document.getElementById("category-products");
  if (!grid) return;
  const key = button.dataset.sort;
  const items = Array.from(grid.querySelectorAll(".product-card"));
  const value = (item, name) => Number(item.dataset[name] || 0);
  items.sort((a, b) => {{
    const variantDiff = value(a, "variant") - value(b, "variant");
    if (variantDiff !== 0) return variantDiff;
    if (key === "price") return value(a, "price") - value(b, "price");
    if (key === "reviews") return value(b, "reviews") - value(a, "reviews");
    if (key === "drop") return value(b, "drop") - value(a, "drop");
    if (key === "score") return value(b, "score") - value(a, "score");
    return value(a, "order") - value(b, "order");
  }});
  items.forEach((item) => grid.appendChild(item));
  document.querySelectorAll("[data-sort]").forEach((x) => x.classList.remove("active"));
  button.classList.add("active");
}});
</script>
</body></html>'''
    if "_price_data_updated_at" in site:
        return decorate(markup, canonical_file, site["_price_data_updated_at"])
    return markup


NEED_STYLE = """
.need-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,245px),1fr));gap:14px;margin-bottom:20px}
.need-grid article{display:flex;flex-direction:column;align-items:flex-start;background:white;border:1px solid var(--line);
border-radius:16px;padding:18px;min-width:0;overflow-wrap:anywhere}
.need-grid h3{font-size:1.07rem;line-height:1.55;margin:0}
.need-grid p{font-size:.94rem;line-height:1.75;margin:10px 0 14px;flex:1;color:#344054}
.need-grid a{display:inline-flex;align-items:center;min-height:44px;padding:8px 12px;background:var(--soft);
color:#10598f;border-radius:10px;font-size:.92rem;font-weight:700}
.need-grid a:focus-visible,.need-grid a:hover{outline:2px solid var(--accent);text-decoration:underline}
@media(max-width:900px){.need-grid a{scroll-margin-top:148px}}
"""


# Compare intended use before the first merchant table. These are questions for
# the reader, not inferred product capabilities or promotional claims.
DECISIONS = {
    "usb-charger": ("PCとスマホを同時に充電するなら何W？",
                    "1台ならその端末の必要出力を、2台以上なら同時使用時の配分表も確認します。",
                    "1ポートの最大値だけで選ぶと、複数台では必要な出力に届かない場合があります。"),
    "wireless-charger": ("机に置くなら平置きとスタンドのどちら？",
                         "充電中に画面を見るなら角度と置く向き、持ち歩くなら折りたたんだ厚さを比べます。",
                         "ケースを付けたまま使えるか、必要な電源アダプターが別売りかで総額が変わります。"),
    "microsd": ("256GBと512GB、容量を増やす前に見るところは？",
                "機器の説明書で使える容量とカードの規格を確認し、残したいデータ量に合わせます。",
                "小容量を選択したときの価格で大容量を比べないよう、同じ容量を選んで送料も確認します。"),
    "car-charger": ("後席でも充電するなら、出力と配線のどちらを先に見る？",
                    "乗る人数と使う端子を書き出し、必要なケーブルの長さと同時使用時の出力を照合します。",
                    "車両側のソケット条件を確認できない場合や操作の妨げになる場合は取り付けを見送ります。"),
    "car-phone-holder": ("手持ちのスマホケースのまま固定できる？",
                         "ケース込みの幅・重さと固定方法を確認し、充電しながら使うなら端子の位置も比べます。",
                         "視界や操作を妨げずに取り付けられる場所を確かめてから、別売りの固定具も含めて比較します。"),
    "carplay-android-auto": ("今の車で無線アダプターを使える？",
                             "車種だけで判断せず、搭載機器の型番、スマホのOS、有線接続の対応条件を照合します。",
                             "まず手元のケーブルで接続を確認します。変換機器だけで未対応の機能を追加できるとは限りません。"),
    "dashcam": ("前後カメラの取り付けまで含めるといくら？",
                "本体価格に配線や取付工賃、必要な記録カードを加え、同じ録画範囲で比較します。",
                "駐車中にも使うなら、必要な追加部品と取り付け条件の見積もりを先に確認します。"),
    "mobile-router": ("端末を買い切る場合も通信費はかかる？",
                      "使う予定の月数を決め、本体代と初回の通信費、追加データ料金の合計で比べます。",
                      "付属データの有効期限と追加方法を確認し、手元の回線で足りる場合は端末代も含めて再検討します。"),
    "power-bank": ("通勤用か旅行用か、持ち運べる重さは？",
                   "普段の不足分を補うなら重さと端子を、複数台なら同時出力と本体の充電時間も比べます。",
                   "容量表記だけでスマホの充電回数は決まりません。手元のケーブルと必要な出力を確認します。"),
    "usb-c-cable": ("充電、データ転送、映像出力のどれに使う？",
                    "充電なら対応電力、保存機器なら転送規格、画面を映すなら映像対応の明記を確認します。",
                    "端子の形だけで機能を決めず、接続する両方の機器が目的に対応しているかも確認します。"),
    "usb-c-hub": ("HDMIと充電を同時に使えるハブを選ぶには？",
                  "PC側の映像出力と必要な解像度を確認し、給電も使うならPCに渡せる電力を比べます。",
                  "ハブの入力電力とPCに供給できる電力は分けて確認します。電源や映像ケーブルの別売りにも注意してください。"),
    "portable-ssd": ("外付けSSDをバックアップ用に選ぶなら？",
                     "保存したいデータ量を確認し、同じ容量・保証条件で本体の価格を比較します。",
                     "端子と転送規格はPC・SSD・ケーブルの3点を照合します。収納ケースだけの販売や容量選択にも注意してください。"),
}

COMPARISON_NOTES = {
    "usb-charger-65w": ("65Wで足りる場合と、100Wも比べたい場合",
                         "45Wと20Wなら合計65Wです。65Wと20Wを同時に使うなら合計85Wなので、上の出力計算で必要な配分を確認します。",
                         "usb-charger-100w", "100Wクラスも比較"),
    "usb-charger-100w": ("100Wに上げる前に確認すること",
                          "必要な同時出力が合計65W以内で各ポートの配分も合えば、65Wクラスも候補です。100W表記だけで各端子に100W出るとは判断できません。",
                          "usb-charger-65w", "65Wクラスも比較"),
    "microsd-256gb": ("256GBの価格を見比べる手順",
                       "商品名に複数の容量がある場合は、256GBを選び直した合計額を確認します。512GBと比較する場合は、同じ規格での価格差を見ます。",
                       "microsd-512gb", "512GBの掲載状況を見る"),
    "microsd-512gb": ("512GBは256GBを2枚買うより安い？",
                       "512GBを選んだ総額と、256GBを2枚注文した場合の総額を比べます。機器の容量上限や、途中でカードを入れ替えられるかも確認します。",
                       "microsd-256gb", "256GBの掲載状況を見る"),
    "mobile-router-5g": ("5G対応と5GB付きの違いは？",
                          "5Gは通信方式、5GBはデータ量の表記です。端末の型番から対応回線と周波数帯を確認し、容量や利用期限は別に比べます。",
                          "mobile-router-simfree", "SIMフリーの条件で比較"),
    "mobile-router-simfree": ("手持ちのSIMで使える？",
                               "端末の対応周波数と回線事業者の動作確認情報を照合します。データ付き商品を選ぶ場合は、付属分が切れた後の費用も確認します。",
                               "mobile-router-5g", "5G表記の候補を確認"),
}


def decision_block(category="", comparison="", links=()):
    if comparison in COMPARISON_NOTES:
        heading, advice, peer, label = COMPARISON_NOTES[comparison]
        path = comparison_filename(peer)
        trail = (f'<p><a class="category-chip" data-guide="comparison" href="{path}">{esc(label)}</a></p>'
                 if path in links else "")
        return f'<section class="guide-box"><h2>{esc(heading)}</h2><p>{esc(advice)}</p>{trail}</section>'
    if category in DECISIONS:
        heading, fit, caution = DECISIONS[category]
        return (f'<section class="guide-box"><h2>{esc(heading)}</h2><p>{esc(fit)}</p>'
                f'<p><strong>購入前に</strong>　{esc(caution)}</p></section>')
    return ""


def home_choices(categories):
    """Guidance for existing destinations only. No new article, offer, or model claim."""
    cards = [
        ("家族のスマホ代を見直したい",
         "まず普段の月と多い月の通信量を確認。今の契約も含め、乗り換え費用を足した初年度の総額を比べます。",
         "sim-optimizer", "tool", "家族の通信費を試算する"),
        ("充電器は何W必要？",
         "一緒に充電する機器だけを選び、合計とポートごとの配分を確認。手持ちで足りるか先に調べられます。",
         "charger-planner", "tool", "必要な出力を計算する"),
    ]
    if "usb-c-hub" in categories:
        cards.append(("ハブを買う前に確認したい",
                      "画面をつなぐなら、PCの型番と使う端子を説明書で確認。必要な映像出力と端子数を決めてから比べます。",
                      "category-usb-c-hub", "category", "USB-Cハブを比較する"))
    else:
        cards.append(("予算内で探したい", "候補の価格とレビュー件数を比べ、必要な条件で絞り込めます。",
                      "product-selector", "tool", "条件で商品を探す"))
    content = "".join(
        f'<article><h3>{title}</h3><p>{hint}</p><a data-guide="{kind}" href="{page}.html">{action} →</a></article>'
        for title, hint, page, kind, action in cards)
    return ('<section aria-labelledby="choose-by-need"><div class="section-head">'
            '<h2 id="choose-by-need">悩みから探す</h2><a data-guide="tool" href="product-selector.html">'
            '予算で絞り込む</a></div><div class="need-grid">' + content + '</div></section>')


def home_quick_tools() -> str:
    """Shortcuts for a complete build. Archived two-tool bundles do not call this."""
    return (
        '<nav class="home-tools" aria-label="やりたいことから選ぶ">'
        '<a data-guide="tool" href="product-selector.html">予算で絞り込む</a>'
        '<a data-guide="tool" href="charger-planner.html">充電器のW数を計算</a>'
        '<a href="price-drops.html">値下がりを見る</a>'
        '<a data-guide="tool" href="sim-optimizer.html">通信費を比べる</a>'
        '</nav>'
    )


def main() -> None:
    site = load(CONFIG / "site.json", {})
    site = {**site, "_planner_built": True}
    products = load(DATA / "products.json", {"categories": [], "deals": [], "stats": {}})
    cost_history = load(DATA / "history.json", {})
    site["_price_data_updated_at"] = products.get("updatedAt")
    editorial = load(DATA / "editorial.json", {})
    comparison_config = load(CONFIG / "comparisons.json", {"pages": []})
    display_clock = datetime.now(timezone.utc)
    def quality_ok(item):
        return recommendable(item, display_clock)
    safe_deals = current_safe_deals(products, display_clock)
    DOCS.mkdir(parents=True, exist_ok=True)
    ASSETS.mkdir(parents=True, exist_ok=True)

    featured_reasons = {x.get("code"): x.get("reason", "") for x in editorial.get("featuredDeals", []) if isinstance(x, dict)}
    notes = {x.get("categoryId"): x for x in editorial.get("categoryNotes", []) if isinstance(x, dict)}
    all_by_code = {}
    for cat in products.get("categories", []):
        for item in cat.get("items", []):
            if displayable(item):
                all_by_code[item.get("code")] = item

    min_samples = int(products.get("methodology", {}).get("dealMinSamples") or site.get("deal_min_samples", 5))
    current_unique = unique_current_items(products)
    price_drop_items = [
        item for item in current_unique
        if quality_ok(item) and item.get("dropPct") is not None
        and int(item.get("historySamples") or 0) >= min_samples
        and float(item.get("dropPct") or 0) > 0
    ]
    price_drop_items.sort(key=lambda x: (-float(x.get("dropPct") or 0), -float(x.get("score") or 0), -int(x.get("reviewCount") or 0)))
    watching_items = [
        item for item in current_unique
        if quality_ok(item) and int(item.get("historySamples") or 0) < min_samples
    ]
    watching_items.sort(key=lambda x: (-int(x.get("historySamples") or 0), -int(x.get("reviewCount") or 0), int(x.get("price") or 0)))

    category_by_id = {str(cat.get("id") or ""): cat for cat in products.get("categories", [])}
    today_jst = datetime.now(timezone(timedelta(hours=9))).date()
    rollout_text = str(comparison_config.get("rolloutStartDate") or today_jst.isoformat())
    try:
        rollout_start = datetime.fromisoformat(rollout_text).date()
    except ValueError:
        rollout_start = today_jst

    comparison_pages = []
    for spec in comparison_config.get("pages", []):
        if not isinstance(spec, dict):
            continue
        parent = category_by_id.get(str(spec.get("parentCategory") or ""))
        if not parent:
            continue
        matches = [item for item in parent.get("items", [])
                   if displayable(item) and item_matches_comparison(item, spec)]
        comparable_items = [item for item in matches
                            if quality_ok(item) and not comparison_price_is_uncertain(item, spec)]
        variant_items = [item for item in matches if item not in comparable_items]
        comparable_items.sort(key=lambda x: (-float(x.get("score") or 0), int(x.get("price") or 0), -int(x.get("reviewCount") or 0)))
        variant_items.sort(key=lambda x: (-int(x.get("reviewCount") or 0), int(x.get("price") or 0)))
        matches = comparable_items + variant_items
        activate_date = rollout_start + timedelta(days=int(spec.get("activateAfterDays") or 0))
        min_products = int(spec.get("minProducts") or 5)
        min_comparable = int(spec.get("minComparableProducts") or 0)
        # Once a configured theme reaches its rollout date, keep its URL
        # available even when today's eligible product count falls to zero.
        # The old thresholds now control the prominent ranking, never the
        # existence of the page or the eligibility of an individual SKU.
        if today_jst >= activate_date:
            limited = len(matches) < min_products or len(comparable_items) < min_comparable
            comparison_pages.append({"spec": spec, "items": matches, "comparableItems": comparable_items, "variantItems": variant_items, "parent": parent, "activateDate": activate_date, "limited": limited})

    featured = []
    for code, reason in featured_reasons.items():
        if code in all_by_code and quality_ok(all_by_code[code]):
            featured.append(product_card(all_by_code[code], reason, placement="home-featured"))

    hero = f'''<section class="hero"><p class="eyebrow">毎日自動更新</p><h1>{esc(editorial.get('dailyHeadline') or site.get('tagline'))}</h1><p>{esc(editorial.get('dailySummary'))}</p><div class="stats"><span>取得商品 {int(products.get('stats',{}).get('products',0))}</span><span>追跡商品 {int(products.get('stats',{}).get('tracked',0))}</span><span>特価候補 {len(safe_deals)}</span></div>{home_quick_tools()}</section>'''
    quick_links = "".join(
        f'<a class="category-chip" href="{esc(category_filename(str(cat.get("id") or "")))}">{esc(cat.get("name"))}</a>'
        for cat in products.get("categories", [])
    )
    quick_nav = ('<nav class="guide-box" aria-label="比較カテゴリへのショートカット">'
                 '<div class="section-head"><h2>比較したい商品を探す</h2>'
                 '<a href="categories.html">カテゴリ一覧</a></div>'
                 '<div class="category-chip-row">' + quick_links + '</div></nav>') if quick_links else ""
    sections = [hero, home_choices(category_by_id), quick_nav]
    site["_comparison_parents"] = {
        comparison_filename(row["spec"]["id"]): row["parent"]["id"] for row in comparison_pages
    }
    site["_guides"] = reviewed_guides.available({
        "sim-optimizer.html", "product-selector.html", *site["_comparison_parents"],
        *(category_filename(key) for key in category_by_id),
    })
    selector = selector_page(products, display_clock, product_card,
                             comparisons=[row["spec"] for row in comparison_pages])
    site["_selector_categories"] = {k for k in category_by_id if f'<option value="{k}">' in selector}
    if price_drop_items:
        top_drop_cards = ''.join(product_card(item, placement='home-price-drop') for item in price_drop_items[:3])
        sections.append(f'''<section class="price-drop-home"><div class="section-head"><div><p class="eyebrow">価格履歴ベース</p><h2>今日の値下がりTOP</h2></div><a href="price-drops.html">値下がりランキングを見る</a></div><div class="grid">{top_drop_cards}</div></section>''')
    else:
        sections.append(f'''<section class="price-drop-home"><div class="section-head"><div><p class="eyebrow">価格履歴ベース</p><h2>値下がりランキング</h2></div><a href="price-drops.html">履歴の状況を見る</a></div><div class="history-progress"><strong>価格履歴を蓄積中です</strong><p>判定には最低{min_samples}回の価格記録を使用します。現在 {len(watching_items)} 商品が判定待ちです。</p></div></section>''')
    if comparison_pages:
        comparison_home_cards = []
        for row in comparison_pages[:6]:
            spec = row["spec"]
            comparison_home_cards.append(f'''<article class="category-nav-card"><p class="eyebrow">条件別比較</p><h2><a href="{esc(comparison_filename(str(spec.get('id') or '')))}">{esc(spec.get('name'))}</a></h2><p>{esc(spec.get('summary'))}</p><div class="meta">価格比較 {len(row["comparableItems"])}件{f' ・ 価格比較対象外 {len(row["variantItems"])}件' if row["variantItems"] else ''}</div><a class="cta" href="{esc(comparison_filename(str(spec.get('id') or '')))}">比較ページを見る</a></article>''')
        sections.append(f'''<section><div class="section-head"><h2>条件別比較</h2><a href="comparisons.html">すべて見る</a></div><div class="category-nav-grid">{''.join(comparison_home_cards)}</div></section>''')
    if featured:
        sections.append('<section><div class="section-head"><h2>注目候補</h2><a href="deals.html">特価候補をすべて見る</a></div><div class="grid">' + ''.join(featured) + '</div></section>')

    for cat in products.get("categories", []):
        note = notes.get(cat.get("id"), {})
        summary = f'<p class="category-summary">{esc(note.get("summary"))}</p>' if note.get("summary") else ""
        watchouts = note.get("watchouts") or []
        watch_html = '<ul class="watchouts">' + ''.join(f'<li>{esc(x)}</li>' for x in watchouts[:3]) + '</ul>' if watchouts else ""
        top_code = note.get("topPickCode") or ""
        cards = []
        ordered = [item for item in cat.get("items", []) if displayable(item)]
        ordered.sort(key=lambda x: (not quality_ok(x),
                                   not (quality_ok(x) and x.get("code") == top_code),
                                   -float(x.get("score") or 0)))
        for item in ordered[:HOME_CATEGORY_LIMIT]:
            reason = "比較ピック" if quality_ok(item) and item.get("code") == top_code else ""
            cards.append(product_card(item, reason, placement="home-category"))
        category_url = category_filename(str(cat.get("id") or ""))
        sections.append(f'''<section id="{esc(cat.get('id'))}"><div class="section-head"><h2><a href="{esc(category_url)}">{esc(cat.get('name'))}</a></h2><div><span>{esc(cat.get('keyword'))}</span> ・ <a href="{esc(category_url)}">全{len(ordered)}件を比較</a></div></div>{summary}{watch_html}<div class="grid">{''.join(cards)}</div>{f'<p><a class="category-chip" href="{esc(category_url)}">全{len(ordered)}件の価格・レビューを比較する</a></p>' if len(ordered) > len(cards) else ""}</section>''')

    current_category_files = {
        category_filename(str(cat.get("id") or ""))
        for cat in products.get("categories", [])
    }
    for stale_path in DOCS.glob("category-*.html"):
        if stale_path.name not in current_category_files:
            stale_path.unlink()

    updated = format_updated_at(products.get("updatedAt"))
    sections.append(f'<p class="updated">最終データ更新: {esc(updated)}</p>')
    (DOCS / "index.html").write_text(layout(site, "ガジェット価格比較・値下がり情報", ''.join(sections), description="楽天市場の掲載商品を価格・レビュー・価格履歴などで比較。毎日の値下がり候補、条件別比較、無料の通信費診断とガジェット選定ツールを提供します。", active_page="home", canonical_file="index.html"), encoding="utf-8")

    active_comparison_files = set()
    comparison_index_cards = []
    for row in comparison_pages:
        spec = row["spec"]
        items = row["items"]
        comparable_items = row["comparableItems"]
        variant_items = row["variantItems"]
        parent = row["parent"]
        comparison_id = str(spec.get("id") or "")
        comparison_url = comparison_filename(comparison_id)
        active_comparison_files.add(comparison_url)
        comparison_index_cards.append(f'''<article class="category-nav-card"><p class="eyebrow">条件別比較</p><h2><a href="{esc(comparison_url)}">{esc(spec.get('name'))}</a></h2><p>{esc(spec.get('summary'))}</p><div class="meta">{esc(parent.get('name'))} ・ 価格比較 {len(row["comparableItems"])}件{f' ・ 価格比較対象外 {len(row["variantItems"])}件' if row["variantItems"] else ''}</div><a class="cta" href="{esc(comparison_url)}">この条件で比較する</a></article>''')

        score_top = [] if row["limited"] else sorted(comparable_items, key=lambda x: -float(x.get("score") or 0))[:5]
        table_rows = []
        for index, item in enumerate(score_top, 1):
            deal_text = "大幅値下げ" if item.get("dealLevel") == "strong" else ("特価候補" if item.get("isDeal") else "—")
            table_rows.append(
                f'''<tr><td class="rank-cell">{index}</td><td class="compare-product"><a href="{esc(item.get('url'))}" rel="sponsored nofollow noopener" target="_blank"{affiliate_attrs(item, "table")}>{esc(item.get('name'))}</a></td><td>{yen(item.get('price'))}</td><td>{float(item.get('score') or 0):.1f}</td><td>{int(item.get('reviewCount') or 0):,}件</td><td>{esc(deal_text)}</td></tr>'''
            )
        compare_table = f'''<section class="compare-box"><div class="section-head"><h2>比較スコア上位5件</h2><span>条件に一致した商品の中で比較</span></div><div class="compare-table-wrap"><table class="compare-table"><thead><tr><th>#</th><th>商品</th><th>価格</th><th>スコア</th><th>レビュー</th><th>価格状況</th></tr></thead><tbody>{''.join(table_rows)}</tbody></table></div></section>''' if table_rows else ""

        guide_points = spec.get("guidePoints") or []
        guide_html = '<ul class="watchouts">' + ''.join(f'<li>{esc(point)}</li>' for point in guide_points[:4]) + '</ul>' if guide_points else '<p>価格、レビュー、送料、ポイント、価格履歴を合わせて比較してください。</p>'
        cards = ''.join(product_card(item, "", index, False, "comparison-card") for index, item in enumerate(comparable_items))
        cards += ''.join(product_card(item, "", len(comparable_items) + index, True, "comparison-uncertain") for index, item in enumerate(variant_items))
        if not items:
            cards = '<div class="empty">現在、この条件に一致する掲載商品を確認中です。次回のデータ更新後に再確認してください。</div>'
        limited_notice = ""
        if row["limited"]:
            limited_notice = '<div class="variant-alert"><strong>比較できる商品が少ないため、上位ランキングを休止しています。</strong><p>確認できた候補と選び方は引き続き掲載します。商品が増えた場合は自動的にランキングを再開します。</p></div>'
        variant_alert = ""
        if variant_items:
            variant_alert = f'''<div class="variant-alert"><strong>仕様価格・掲載期間が未確認の商品が {len(variant_items)}件あります</strong><p>複数仕様や掲載期間が不確かな商品は比較スコア上位・値下がり順の比較対象外として末尾に表示します。実際の対象価格は購入先でご確認ください。</p></div>'''
        sort_toolbar = '''<div class="sort-toolbar"><span>並べ替え</span><div class="sort-buttons"><button type="button" class="active" data-sort="default">おすすめ順</button><button type="button" data-sort="score">比較スコア順</button><button type="button" data-sort="price">価格が安い順</button><button type="button" data-sort="reviews">レビュー件数順</button><button type="button" data-sort="drop">値下がり順</button></div></div>'''
        breadcrumb = f'''<nav class="breadcrumb" aria-label="パンくず"><a href="index.html">ホーム</a><span>›</span><a href="comparisons.html">条件別比較</a><span>›</span><span>{esc(spec.get('name'))}</span></nav>'''
        body = f'''{breadcrumb}<section class="hero compact category-hero"><p class="eyebrow">条件別比較</p><h1>{esc(spec.get('name'))}を比較</h1><p>{esc(spec.get('summary'))}</p><div class="stats"><span>価格比較 {len(comparable_items)}件</span>{f'<span>価格比較対象外 {len(variant_items)}件</span>' if variant_items else ''}<span>親カテゴリ <a href="{esc(category_filename(str(parent.get('id') or '')))}">{esc(parent.get('name'))}</a></span><span>最終更新 {esc(updated)}</span></div></section><section class="guide-box"><h2>選ぶときのチェックポイント</h2>{guide_html}</section>{limited_notice}{compare_table}{variant_alert}<section><div class="section-head"><h2>条件に一致した商品</h2><span>{len(items)}件</span></div>{sort_toolbar}<div class="grid" id="category-products">{cards}</div></section><p class="updated">最終データ更新: {esc(updated)}</p>'''
        body = body.replace("</section>", "</section>" + decision_block(
            comparison=spec.get("id"), links=site["_comparison_parents"]), 1)
        (DOCS / comparison_url).write_text(
            layout(site, f"{spec.get('name')}比較", body, str(spec.get("summary") or ""), active_page="comparisons", canonical_file=comparison_url),
            encoding="utf-8",
        )

    for stale_path in DOCS.glob("comparison-*.html"):
        if stale_path.name not in active_comparison_files:
            stale_path.unlink()

    comparisons_body = f'''<section class="hero compact"><p class="eyebrow">条件を絞って比較</p><h1>条件別比較</h1><p>用途や容量、充電規格などで対象を絞り、毎日の商品データから自動的に比較ページを生成しています。</p><div class="stats"><span>公開中 {len(comparison_pages)}ページ</span><span>商品数が少ない日も比較ページを維持</span></div></section>'''
    if comparison_index_cards:
        comparisons_body += '<div class="category-nav-grid">' + ''.join(comparison_index_cards) + '</div>'
    else:
        comparisons_body += '<div class="empty">比較ページの公開条件を満たす商品を確認中です。</div>'
    (DOCS / "comparisons.html").write_text(
        layout(site, "条件別比較", comparisons_body, "用途や容量、規格などで絞ったガジェット比較ページの一覧です。", active_page="comparisons", canonical_file="comparisons.html"),
        encoding="utf-8",
    )

    category_links = []
    category_cards = []
    for cat in products.get("categories", []):
        category_url = category_filename(str(cat.get("id") or ""))
        note = notes.get(cat.get("id"), {})
        summary_text = str(note.get("summary") or f"{cat.get('keyword')} の検索結果を、価格・レビュー・送料・ポイント・保存した価格履歴で比較しています。")
        item_count = len([item for item in cat.get("items", []) if displayable(item)])
        category_links.append(f'<a class="category-chip" href="{esc(category_url)}">{esc(cat.get("name"))}</a>')
        category_cards.append(f'''<article class="category-nav-card">
          <p class="eyebrow">比較カテゴリ</p>
          <h2><a href="{esc(category_url)}">{esc(cat.get("name"))}</a></h2>
          <p>{esc(summary_text)}</p>
          <div class="meta">{esc(cat.get("keyword"))} ・ 掲載 {item_count}件</div>
          <a class="cta" href="{esc(category_url)}">このカテゴリを見る</a>
        </article>''')

    categories_body = f'''<section class="hero compact"><p class="eyebrow">カテゴリ目次</p><h1>カテゴリ一覧</h1><p>比較したいジャンルへすぐ移動できます。</p><div class="category-chip-row">{''.join(category_links)}</div></section><div class="category-nav-grid">{''.join(category_cards)}</div>'''
    (DOCS / "categories.html").write_text(
        layout(site, "カテゴリ一覧", categories_body, "ガジェット比較カテゴリの一覧。充電器、ストレージ、車載ガジェット、モバイル通信機器などを比較できます。", canonical_file="categories.html"),
        encoding="utf-8",
    )

    for cat in products.get("categories", []):
        category_id = str(cat.get("id") or "")
        note = notes.get(cat.get("id"), {})
        summary_text = str(note.get("summary") or f"{cat.get('keyword')} の検索結果を、価格・レビュー・送料・ポイント・保存した価格履歴で比較しています。")
        watchouts = note.get("watchouts") or []
        watch_html = '<ul class="watchouts">' + ''.join(f'<li>{esc(x)}</li>' for x in watchouts[:4]) + '</ul>' if watchouts else ""
        top_code = note.get("topPickCode") or ""
        ordered = [item for item in cat.get("items", []) if displayable(item)]
        ordered.sort(key=lambda x: (not quality_ok(x),
                                   not (quality_ok(x) and x.get("code") == top_code),
                                   -float(x.get("score") or 0)))
        records = buying_cost.observations(category_id, ordered, cost_history,
                                           products.get("updatedAt"), display_clock)
        cards = []
        for index, item in enumerate(ordered):
            reason = "比較ピック" if quality_ok(item) and item.get("code") == top_code else ""
            cards.append(product_card(item, reason, index, placement="category-card",
                                      cost_record=records.get(index, "")))

        score_top = sorted((item for item in ordered if quality_ok(item)),
                           key=lambda x: -float(x.get("score") or 0))[:5]
        table_rows = []
        for index, item in enumerate(score_top, 1):
            deal_text = "大幅値下げ" if item.get("dealLevel") == "strong" else ("特価候補" if item.get("isDeal") else "—")
            table_rows.append(
                f'''<tr><td class="rank-cell">{index}</td><td class="compare-product"><a href="{esc(item.get('url'))}" rel="sponsored nofollow noopener" target="_blank"{affiliate_attrs(item, "table")}>{esc(item.get('name'))}</a></td><td>{yen(item.get('price'))}</td><td>{float(item.get('score') or 0):.1f}</td><td>{int(item.get('reviewCount') or 0):,}件</td><td>{esc(deal_text)}</td></tr>'''
            )
        compare_table = ""
        if table_rows:
            compare_table = f'''<section class="compare-box"><div class="section-head"><h2>比較スコア上位5件</h2><span>価格・レビュー・送料・ポイント・価格履歴をもとに比較</span></div><div class="compare-table-wrap"><table class="compare-table"><thead><tr><th>#</th><th>商品</th><th>価格</th><th>スコア</th><th>レビュー</th><th>価格状況</th></tr></thead><tbody>{''.join(table_rows)}</tbody></table></div></section>'''

        sort_toolbar = '''<div class="sort-toolbar"><span>並べ替え</span><div class="sort-buttons"><button type="button" class="active" data-sort="default">おすすめ順</button><button type="button" data-sort="score">比較スコア順</button><button type="button" data-sort="price">価格が安い順</button><button type="button" data-sort="reviews">レビュー件数順</button><button type="button" data-sort="drop">値下がり順</button></div></div>'''
        breadcrumb = f'''<nav class="breadcrumb" aria-label="パンくず"><a href="index.html">ホーム</a><span>›</span><span>{esc(cat.get('name'))}</span></nav>'''
        category_body = f'''{breadcrumb}<section class="hero compact category-hero"><p class="eyebrow">毎日自動更新</p><h1>{esc(cat.get('name'))}の価格比較</h1><p>{esc(summary_text)}</p><div class="stats"><span>掲載商品 {len(ordered)}</span><span>検索条件 {esc(cat.get('keyword'))}</span><span>最終更新 {esc(updated)}</span></div></section><section class="guide-box"><h2>選ぶときのチェックポイント</h2>{watch_html if watch_html else '<p>価格だけでなく、レビュー、送料、ポイント、価格履歴も合わせて比較してください。</p>'}</section>{compare_table}<section><div class="section-head"><h2>商品一覧</h2><span>{len(ordered)}件</span></div>{sort_toolbar}<div class="grid" id="category-products">{''.join(cards)}</div></section><p class="updated">最終データ更新: {esc(updated)}</p>'''
        cost_panel = buying_cost.panel(category_id) if len(records) >= 2 else ""
        category_body = category_body.replace("</section>", "</section>" + decision_block(category_id) + cost_panel, 1)
        description = f"{cat.get('name')}の価格、レビュー、送料、ポイント、価格履歴を比較。毎日更新。"
        if category_id in DECISIONS:
            question, advice, _ = DECISIONS[category_id]
            description = f"{cat.get('name')}の価格比較。{question} {advice} レビュー件数・送料・価格履歴も確認できます。"
        (DOCS / category_filename(category_id)).write_text(
            layout(site, f"{cat.get('name')}の価格比較", category_body, description, category_id,
                   canonical_file=category_filename(category_id), page_css=buying_cost.STYLE if records else ""),
            encoding="utf-8",
        )

    ranking_rows = []
    for rank, item in enumerate(price_drop_items[:40], 1):
        drop_text = f'{float(item.get("dropPct") or 0):.1f}%安'
        level_text = "大幅値下げ" if item.get("dealLevel") == "strong" else ("特価候補" if item.get("isDeal") else "値下がり")
        ranking_rows.append(
            f'''<tr><td class="rank-cell">{rank}</td><td class="compare-product"><a href="{esc(item.get('url'))}" rel="sponsored nofollow noopener" target="_blank"{affiliate_attrs(item, "table")}>{esc(item.get('name'))}</a><div class="meta">{esc(item.get('category'))}</div></td><td>{yen(item.get('price'))}</td><td>{yen(item.get('baselinePrice'))}</td><td class="drop-rate">{esc(drop_text)}</td><td>{int(item.get('historySamples') or 0)}回</td><td>{esc(level_text)}</td></tr>'''
        )

    if ranking_rows:
        ranking_html = f'''<section class="compare-box"><div class="section-head"><h2>値下がり率ランキング</h2><span>履歴{min_samples}回以上・履歴中央値より安い商品</span></div><div class="compare-table-wrap"><table class="compare-table drop-table"><thead><tr><th>#</th><th>商品</th><th>現在価格</th><th>履歴中央値</th><th>値下がり</th><th>履歴</th><th>判定</th></tr></thead><tbody>{''.join(ranking_rows)}</tbody></table></div></section>'''
    else:
        ranking_html = f'''<div class="empty"><strong>まだランキング対象の商品はありません。</strong><p>最低{min_samples}回の価格記録がたまり、履歴中央値より安い商品が出ると自動的にここへ表示されます。</p></div>'''

    watching_rows = []
    for item in watching_items[:20]:
        samples = int(item.get("historySamples") or 0)
        remaining = max(min_samples - samples, 0)
        watching_rows.append(
            f'''<tr><td class="compare-product"><a href="{esc(item.get('url'))}" rel="sponsored nofollow noopener" target="_blank"{affiliate_attrs(item, "table")}>{esc(item.get('name'))}</a><div class="meta">{esc(item.get('category'))}</div></td><td>{yen(item.get('price'))}</td><td><span class="history-count">{samples}/{min_samples}</span></td><td>あと{remaining}回</td></tr>'''
        )
    watching_html = ""
    if watching_rows:
        watching_html = f'''<section class="compare-box"><div class="section-head"><h2>価格ウォッチ中</h2><span>{len(watching_items)}商品が判定待ち</span></div><p class="category-summary">価格履歴が{min_samples}回に達するまで特価判定を行いません。履歴がたまった商品から自動的にランキング対象になります。</p><div class="compare-table-wrap"><table class="compare-table watch-table"><thead><tr><th>商品</th><th>現在価格</th><th>履歴</th><th>判定まで</th></tr></thead><tbody>{''.join(watching_rows)}</tbody></table></div></section>'''

    drops_body = f'''<nav class="breadcrumb" aria-label="パンくず"><a href="index.html">ホーム</a><span>›</span><span>値下がりランキング</span></nav><section class="hero compact category-hero"><p class="eyebrow">毎日自動更新</p><h1>値下がりランキング</h1><p>このサイトが保存した価格履歴の中央値と現在価格を比較し、値下がり率の大きい順に表示します。市場全体の最安値を示すものではありません。</p><div class="stats"><span>ランキング対象 {len(price_drop_items)}</span><span>価格ウォッチ中 {len(watching_items)}</span><span>判定開始 {min_samples}回から</span><span>最終更新 {esc(updated)}</span></div></section>{ranking_html}{watching_html}'''
    (DOCS / "price-drops.html").write_text(
        layout(site, "値下がりランキング", drops_body, "保存した価格履歴から値下がり率の大きい商品を毎日ランキング。特価候補と価格ウォッチ中の商品も確認できます。", active_page="price-drops", canonical_file="price-drops.html"),
        encoding="utf-8",
    )

    deals = safe_deals
    deal_body = '<section class="hero compact"><p class="eyebrow">価格履歴ベース</p><h1>今日の特価候補</h1><p>このサイト自身が保存した価格履歴との比較です。市場全体の最安値を意味しません。</p></section>'
    if deals:
        deal_body += '<div class="grid">' + ''.join(product_card(x, featured_reasons.get(x.get("code"), ""), placement="deals-page") for x in deals) + '</div>'
    else:
        deal_body += '<div class="empty">価格履歴が十分にたまるまで、特価候補は表示しません。</div>'
    (DOCS / "deals.html").write_text(layout(site, "今日の特価候補", deal_body,
        "楽天市場のガジェットから、保存した価格履歴と比べて安くなった候補を抽出。現在価格、送料、レビュー、値下がり幅を見比べられます。",
        active_page="deals", canonical_file="deals.html"), encoding="utf-8")

    method_body = '''<section class="hero compact"><h1>比較方法</h1><p>価格だけに偏らない比較スコアと、保存した価格履歴を組み合わせています。</p></section>
<section class="prose"><h2>比較スコア</h2><p>レビュー平均、レビュー件数、同一検索カテゴリ内の相対価格、送料無料、ポイント倍率、価格履歴上の値下がりを組み合わせた参考値です。製品性能そのものを表す点数ではありません。</p>
<h2>値下がりランキング</h2><p>最低5回の価格記録がある商品を対象に、保存した価格履歴の中央値と現在価格を比較し、値下がり率の大きい順に表示します。市場全体の最安値を保証するものではありません。</p>
<h2>仕様選択がある商品</h2><p>条件別比較では、商品名に複数の容量や出力が含まれる商品は、表示価格が対象仕様の価格とは限らないため「仕様選択あり」と表示し、比較スコア上位・価格順・値下がり順の価格比較対象から外します。</p>
<h2>特価候補</h2><p>最低5回の価格記録がある商品について、直近価格履歴の中央値から原則10%以上安い場合などを候補にします。仕様や掲載期間が不確かな商品は特価ランキングから除きます。市場全体の最安値を保証するものではありません。</p>
<h2>比較コメント</h2><p>楽天APIから取得した事実と、このサイトの価格履歴を根拠に短い比較コメントを掲載します。APIにない仕様や実測性能は掲載しません。</p></section>'''
    (DOCS / "methodology.html").write_text(layout(site, "比較方法", method_body,
        "ガジェットの比較スコアと値下がり率の読み方を解説。価格履歴の中央値、送料やポイントの扱い、容量や出力を選ぶ商品の注意点を確認できます。",
        canonical_file="methodology.html"), encoding="utf-8")

    privacy_body = '''<section class="hero compact"><h1>運営・プライバシー</h1></section><section class="prose"><h2>運営</h2><p>noranamani が、ガジェット選びの比較材料を提供する目的で運営しています。</p><h2>広告について</h2><p>当サイトは楽天アフィリエイトを利用しています。リンク経由の購入により運営者が紹介料を受け取る場合があります。</p><h2>データについて</h2><p>価格、レビュー、送料等は更新時点の楽天市場APIデータです。店舗の商品名にあるセール文言やクーポン条件は未検証です。正確な最新情報は販売ページをご確認ください。</p><h2>アクセス計測について</h2><p>当サイトはGoogle Analytics 4（GA4）を利用して、ページ閲覧数、楽天アフィリエイトリンクへのクリック、無料ツールが実際に操作されたかを計測しています。無料ツールの利用イベントはページごとに初回操作時だけ送信し、入力した通信量・料金・予算・絞り込み条件などの値は送信しません。GA4により、Cookieや端末・アクセス状況に関する情報がGoogleに送信されることがあります。サイト独自のクリックイベントでは商品コード・カテゴリ・掲載位置を送信しますが、楽天のアフィリエイトURL全文や購入内容を送信しません。GA4だけでは楽天での購入完了や成果報酬を把握できません。</p><p>詳細は<a href="https://policies.google.com/privacy?hl=ja" rel="noopener" target="_blank">Googleのプライバシーポリシー</a>をご確認ください。</p></section>'''
    privacy_body += ('<section class="prose"><h2>充電器の出力計算</h2><p>入力したW数、余裕率と計算結果は'
                     '端末内だけで処理します。計算機能を使ったことだけをページごとに一度集計します。</p></section>')
    privacy_body += ('<section class="prose"><h2>サイト内の移動</h2><p>悩み別の案内や比較ツールのリンクから、'
                     'ツール・カテゴリ・条件別比較のどこへ移動したかをGA4で集計します。'
                     'このイベントにフォームの入力値やリンク先のURLは含めません。'
                     'サイト内の移動や広告のクリックは購入・契約の成立を示しません。</p></section>')
    (DOCS / "privacy.html").write_text(layout(site, "運営・プライバシー", privacy_body,
        "ガジェット比較サイトの運営方針、楽天アフィリエイトの利用、アクセス解析と無料ツールの入力情報の扱いについてご案内します。",
        canonical_file="privacy.html"), encoding="utf-8")

    (DOCS / charger_planner.FILENAME).write_text(
        layout(site, charger_planner.TITLE,
               charger_planner.planner_page(
                   {cat["id"] for cat in products.get("categories", [])},
                   {row["spec"]["id"] for row in comparison_pages},
                   charger_offers='<option value="usb-charger">' in selector),
               charger_planner.DESCRIPTION, active_page="charger-planner",
               canonical_file=charger_planner.FILENAME, page_css=charger_planner.STYLE),
        encoding="utf-8")
    (DOCS / "sim-optimizer.html").write_text(
        layout(site, "家族の通信費・格安SIM見直し診断",
               sim_page(show_router=bool(category_by_id.get("mobile-router"))), "料金・通信量を入力して、現在の回線契約と候補A・Bの初年度費用を比較する無料ツール。入力内容は端末内だけで処理します。",
               active_page="sim-optimizer", canonical_file="sim-optimizer.html", page_css=SIM_STYLE),
        encoding="utf-8")

    (DOCS / "product-selector.html").write_text(
        layout(site, "ガジェット選定・価格比較ツール",
               selector,
               "楽天API取得商品のうち価格と仕様選択に不確かな点が少ない候補を、予算・レビュー件数・比較スコアで絞り込む無料ツール。",
               active_page="product-selector", canonical_file="product-selector.html",
               page_css=SELECTOR_STYLE),
        encoding="utf-8")

    reviewed_guides.write_guides(DOCS, site, layout)
    # Include the same file in the Windows artifact and the independent Pages build.
    (DOCS / missing_page.NAME).write_bytes(missing_page.CONTENT)
    (DOCS / "feed.json").write_text(json.dumps({"updatedAt": products.get("updatedAt"), "deals": deals[:20], "priceDrops": price_drop_items[:20]}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    site_url = str(site.get("site_url") or "").rstrip("/")
    robots = "User-agent: *\nAllow: /\n"
    if site_url:
        robots += f"Sitemap: {site_url}/sitemap.xml\n"
    (DOCS / "robots.txt").write_text(robots, encoding="utf-8")

    if site_url:
        pages = ["index.html", "categories.html", "comparisons.html", "price-drops.html", "deals.html", "methodology.html", "privacy.html", "sim-optimizer.html", "product-selector.html", charger_planner.FILENAME]
        pages += [category_filename(str(cat.get("id") or "")) for cat in products.get("categories", [])]
        pages += [comparison_filename(str(row["spec"].get("id") or "")) for row in comparison_pages]
        pages += [guide.filename for guide in site["_guides"]]
        urls = "".join(f"<url><loc>{esc(site_url + '/' + p)}</loc></url>" for p in pages)
        sitemap = f'<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{urls}</urlset>'
        (DOCS / "sitemap.xml").write_text(sitemap, encoding="utf-8")

    print("built docs/")


if __name__ == "__main__":
    main()
