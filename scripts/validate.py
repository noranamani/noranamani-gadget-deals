#!/usr/bin/env python3
from __future__ import annotations

import json
import re
import reviewed_guides
import missing_page

from affiliate_quality import displayable, recommendable
from affiliate_site_audit import audit_affiliate_links
from build_site import comparison_price_is_uncertain, item_matches_comparison
from pipeline_common import PipelineError
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
DOCS = ROOT / "docs"
CONFIG = ROOT / "config"


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def fail(message):
    raise SystemExit("VALIDATION ERROR: " + message)


def main():
    products = load(DATA / "products.json")
    editorial = load(DATA / "editorial.json")
    if not isinstance(products.get("categories"), list):
        fail("products.categories must be a list")
    if not isinstance(editorial.get("featuredDeals"), list) or not isinstance(editorial.get("categoryNotes"), list):
        fail("editorial schema is invalid")

    known_codes = {item.get("code") for cat in products.get("categories", []) for item in cat.get("items", [])}
    known_categories = {cat.get("id") for cat in products.get("categories", [])}
    for row in editorial.get("featuredDeals", []):
        if row.get("code") not in known_codes:
            fail(f"unknown featured deal code: {row.get('code')}")
    for row in editorial.get("categoryNotes", []):
        if row.get("categoryId") not in known_categories:
            fail(f"unknown categoryId: {row.get('categoryId')}")
        if row.get("topPickCode") and row.get("topPickCode") not in known_codes:
            fail(f"unknown topPickCode: {row.get('topPickCode')}")

    public_editorial = json.dumps(editorial, ensure_ascii=False)
    forbidden_editorial_terms = ["Codex", "OpenAI", "生成AI", "人工知能", "LLM"]
    for term in forbidden_editorial_terms:
        if term in public_editorial:
            fail(f"public editorial must not mention generation method: {term}")
    if re.search(r"(?<![A-Za-z])AI(?![A-Za-z])", public_editorial, flags=re.IGNORECASE):
        fail("public editorial must not mention generation method: AI")

    queries = load(CONFIG / "queries.json")
    category_pages = [DOCS / f"category-{row['id']}.html" for row in queries]

    comparison_config = load(CONFIG / "comparisons.json")
    category_by_id = {str(cat.get("id") or ""): cat for cat in products.get("categories", [])}
    check_clock = datetime.now(timezone.utc)
    today_jst = check_clock.astimezone(timezone(timedelta(hours=9))).date()
    rollout_text = str(comparison_config.get("rolloutStartDate") or today_jst.isoformat())
    try:
        rollout_start = datetime.fromisoformat(rollout_text).date()
    except ValueError:
        rollout_start = today_jst
    comparison_pages = []
    for spec in comparison_config.get("pages", []):
        parent = category_by_id.get(str(spec.get("parentCategory") or ""))
        if not parent:
            continue
        # Activated comparison URLs are persistent. Low counts affect ranking,
        # never whether the page and its navigation/sitemap entry exist.
        activate_date = rollout_start + timedelta(days=int(spec.get("activateAfterDays") or 0))
        if today_jst >= activate_date:
            comparison_pages.append(DOCS / f"comparison-{spec['id']}.html")

    rendered_pages = [DOCS / "index.html", DOCS / "sim-optimizer.html", DOCS / "product-selector.html", DOCS / "categories.html",
                      DOCS / "comparisons.html", DOCS / "price-drops.html",
                      DOCS / "deals.html", DOCS / "methodology.html",
                      DOCS / "privacy.html", DOCS / "charger-planner.html", *category_pages, *comparison_pages]
    guides = reviewed_guides.available({p.name for p in rendered_pages})
    rendered_pages.extend(DOCS / guide.filename for guide in guides)
    site_url = str(load(CONFIG / "site.json").get("site_url") or "").rstrip("/")
    if {p.name for p in DOCS.glob("comparison-*.html")} != {p.name for p in comparison_pages}:
        fail("COMPARISON_PAGE_SET_MISMATCH")
    comparison_index = (DOCS / "comparisons.html").read_text(encoding="utf-8")
    sitemap_text = (DOCS / "sitemap.xml").read_text(encoding="utf-8") if site_url else ""
    missing = DOCS / missing_page.NAME
    if (missing.is_symlink() or not missing.is_file() or missing.read_bytes() != missing_page.CONTENT
            or re.search(r"/404(?:\.html)?</loc>", sitemap_text)):
        fail("MISSING_PAGE_INVALID")
    try:
        reviewed_guides.validate_guides(DOCS, sitemap_text, site_url, guides)
    except (OSError, ValueError) as exc:
        fail(str(exc) if isinstance(exc, ValueError) and str(exc).startswith('GUIDE_') else 'GUIDE_INVALID')
    for path in comparison_pages:
        if f'href="{path.name}"' not in comparison_index:
            fail("COMPARISON_INDEX_LINK_MISSING")
        if site_url and f"<loc>{site_url}/{path.name}</loc>" not in sitemap_text:
            fail("COMPARISON_SITEMAP_LINK_MISSING")
    ga4_id = str(load(CONFIG / "analytics.json").get("ga4_measurement_id") or "").strip()
    if ga4_id and not re.fullmatch(r"G-[A-Z0-9]{6,16}", ga4_id):
        fail("GA4_MEASUREMENT_ID_INVALID")
    for path in rendered_pages:
        if not path.exists() or path.stat().st_size < 300:
            fail("RENDERED_PAGE_MISSING_OR_TOO_SMALL")
        text = path.read_text(encoding="utf-8")
        if "楽天アフィリエイト" not in text:
            fail("AFFILIATE_DISCLOSURE_MISSING")
        if ga4_id:
            # Audit the actual Pages payload, not just a standalone mock layout.
            # Every generated HTML page must carry one tag/config pair and
            # the existing outbound click handler. No analytics request here.
            tag_url = "https://www.googletagmanager.com/gtag/js?id=" + ga4_id
            tag_config = 'gtag("config","' + ga4_id + '")'
            if text.count(tag_url) != 1 or text.count(tag_config) != 1:
                fail("GA4_TAG_MISSING_OR_DUPLICATE")
            if 'window.gtag("event", "affiliate_click"' not in text:
                fail("GA4_AFFILIATE_HANDLER_MISSING")
        # Canonical URLs are self-referential, absolute and match sitemap
        # URLs; this prevents conflicting SEO signals on category pages.
        if site_url:
            expected = site_url + "/" + path.name
            if f'<link rel="canonical" href="{expected}">' not in text:
                fail("CANONICAL_URL_MISMATCH")

    # Factual free WebApplication metadata for the tool URLs.
    # Never introduce fabricated ratings or mark shopping results as reviews.
    if site_url:
        for name, category in (("sim-optimizer.html", "FinanceApplication"),
                               ("product-selector.html", "ShoppingApplication"),
                               ("charger-planner.html", "UtilitiesApplication")):
            html_page = (DOCS / name).read_text(encoding="utf-8")
            matches = re.findall(r'<script type="application/ld\+json">(.*?)</script>',
                                 html_page, flags=re.DOTALL)
            if len(matches) != 1:
                fail("FREE_TOOL_SCHEMA_MISSING_OR_DUPLICATE")
            try:
                schema = json.loads(matches[0])
            except (json.JSONDecodeError, TypeError):
                fail("FREE_TOOL_SCHEMA_INVALID")
            if not isinstance(schema, dict):
                fail("FREE_TOOL_SCHEMA_INVALID")
            expected_url = site_url + "/" + name
            offer = schema.get("offers")
            if (schema.get("@context") != "https://schema.org"
                    or schema.get("@type") != "WebApplication"
                    or schema.get("@id") != expected_url + "#webapp"
                    or schema.get("url") != expected_url
                    or schema.get("applicationCategory") != category
                    or schema.get("isAccessibleForFree") is not True
                    or schema.get("inLanguage") != "ja"
                    or not isinstance(schema.get("name"), str) or not schema["name"]
                    or not isinstance(schema.get("description"), str)
                    or not schema["description"]
                    or not isinstance(offer, dict)
                    or offer.get("@type") != "Offer"
                    or type(offer.get("price")) is not int or offer["price"] != 0
                    or offer.get("priceCurrency") != "JPY"
                    or any(key in schema for key in ("aggregateRating", "review"))):
                fail("FREE_TOOL_SCHEMA_INACCURATE")

    # The calculator is a standalone tool, not an affiliate product listing.
    # Keep its privacy and calculation controls in every production bundle.
    tool_html = (DOCS / "sim-optimizer.html").read_text(encoding="utf-8")
    for marker in ('id="sim-tool"', 'id="sim-count"', 'id="sim-best"',
                   'id="sim-status"', 'id="sim-a-annual"', 'id="sim-b-annual"',
                   '入力内容をサーバーへ送信・保存しません'):
        if marker not in tool_html:
            fail("SIM_OPTIMIZER_MARKUP_MISSING")

    selector_html = (DOCS / "product-selector.html").read_text(encoding="utf-8")
    for marker in ('id="selector-category"', 'id="selector-grid"',
                   'id="selector-count"', 'id="selector-price"',
                   'id="selector-reset"', '楽天アフィリエイト'):
        if marker not in selector_html:
            fail("PRODUCT_SELECTOR_MARKUP_MISSING")

    planner = (DOCS / "charger-planner.html").read_text(encoding="utf-8")
    for marker in ('id="power-go"', 'id="power-output"', 'id="power-error"',
                   'id="power-margin"', 'id="power-clear"', 'id="power-example"',
                   *[f'id="{field}{i}"' for i in range(1, 5) for field in ("need", "port")]):
        if planner.count(marker) != 1:
            fail("CHARGER_PLANNER_MARKUP_INVALID")
    if site_url and f"<loc>{site_url}/charger-planner.html</loc>" not in sitemap_text:
        fail("CHARGER_PLANNER_SITEMAP_MISSING")
    if 'href="product-selector.html#from-planner"' in planner and (
            'id="from-planner"' not in selector_html or '<option value="usb-charger">' not in selector_html):
        fail("CHARGER_PLANNER_FILTER_MISSING")
    for filename in re.findall(r'href="([a-z0-9-]+\.html)(?:#from-planner)?"', planner):
        if DOCS / filename not in rendered_pages:
            fail("CHARGER_PLANNER_LINK_INVALID")

    if ga4_id:
        # Require the exact value-free event name in each real tool page.
        # Form values remain local; these events carry no form parameters.
        for name, event in (("sim-optimizer.html", "sim_tool_used"),
                            ("product-selector.html", "product_selector_used"),
                            ("charger-planner.html", "charger_planner_used")):
            rendered = (DOCS / name).read_text(encoding="utf-8")
            if rendered.count('window.gtag("event", "' + event + '")') != 1:
                fail("GA4_TOOL_USAGE_EVENT_MISSING_OR_DUPLICATE")
        privacy_html = (DOCS / "privacy.html").read_text(encoding="utf-8")
        if ("当サイトはGoogle Analytics 4（GA4）を利用" not in privacy_html
                or "入力した通信量・料金・予算・絞り込み条件などの値は送信しません" not in privacy_html):
            fail("GA4_PRIVACY_DISCLOSURE_MISSING")

    # Verify original API-returned affiliate URLs survived HTML escaping and
    # every outbound link retains sponsored attributes and product mapping.
    try:
        audit = audit_affiliate_links(products, rendered_pages)
    except PipelineError as exc:
        # Give maintainers a fixed reason category, not an affiliate URL or
        # source product identity. Invalid/missing pages remain fail-closed.
        reason = str(exc)
        prefix = "AFFILIATE_RENDERED_LINK_INVALID_"
        if reason.startswith(prefix) and reason[len(prefix):] in {"HOST", "SOURCE", "MARKUP"}:
            fail("AFFILIATE_LINK_AUDIT_FAILED_" + reason[len(prefix):])
        fail("AFFILIATE_LINK_AUDIT_FAILED")

    secret_patterns = [r"RAKUTEN_ACCESS_KEY\s*=", r"GITHUB_WRITE_TOKEN\s*=", r"ghp_[A-Za-z0-9]+", r"github_pat_[A-Za-z0-9_]+"]
    for path in list(DATA.glob("*.json")) + list(DOCS.rglob("*")):
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        for pattern in secret_patterns:
            if re.search(pattern, text):
                fail(f"possible secret leaked into {path}")
    print("validation ok: pages=%d affiliate_links=%d ga4=%s"
          % (audit["pagesChecked"], audit["linksChecked"],
             "verified" if ga4_id else "off"))


if __name__ == "__main__":
    main()
