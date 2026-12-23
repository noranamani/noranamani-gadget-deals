"""Prepare a separate Cloudflare release from a validated site bundle.

No Rakuten API, note, Cloudflare credentials or legacy Pages writes. A release
branch contains only reviewed static output, not the working repository.
"""
from __future__ import annotations

import argparse
import html as html_lib
import json
import re
import shutil
import ssl
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit
from xml.etree import ElementTree as ET

from affiliate_site_audit import audit_affiliate_links
import missing_page
from git_pipeline import valid_sha
from pipeline_common import JST, PipelineError, digest, load_json, timestamp, write_json
from publication_pipeline import validate_site_publication, verify_bundle
from rakuten_campaign_banner import apply as apply_campaign_banner
from sim_service_affiliate import apply as apply_sim_service_affiliate

SITE = "https://noranamani-gadget-deals.pages.dev"
LEGACY = "https://noranamani.github.io/noranamani-gadget-deals"
STATIC = {"assets/style.css", "feed.json", "robots.txt", "sitemap.xml"}
REQUIRED = STATIC | {"index.html", "sim-optimizer.html", "product-selector.html", "charger-planner.html", "comparisons.html", "privacy.html", "methodology.html", "categories.html", "deals.html", "price-drops.html"}
HEADERS = "/*\n  X-Robots-Tag: noindex\n"
PRODUCTION_HEADERS = "/release-status.json\n  X-Robots-Tag: noindex\n"
MAX_BYTES = 8_000_000


def config(root):
    cfg = load_json(root / "config/cloudflare-publication.json")
    if (not isinstance(cfg, dict) or set(cfg) != {"enabled", "affiliateSiteRegistered", "siteUrl", "mode"}
            or type(cfg["enabled"]) is not bool or type(cfg["affiliateSiteRegistered"]) is not bool
            or cfg["siteUrl"] != SITE or cfg["mode"] not in {"preview", "production"}
            or (cfg["enabled"] and not cfg["affiliateSiteRegistered"])):
        raise PipelineError("CF_CONFIG_INVALID_OR_SITE_NOT_REGISTERED")
    return cfg


def paths_in(directory):
    if directory.is_symlink() or not directory.is_dir():
        raise PipelineError("CF_OUTPUT_PATH_INVALID")
    result = set()
    for path in directory.rglob("*"):
        if path.is_symlink():
            raise PipelineError("CF_OUTPUT_PATH_INVALID")
        if path.is_file():
            result.add(path.relative_to(directory).as_posix())
    return result


def check_previous(previous, collected, product_hash, mode="preview"):
    if previous == {"schemaVersion": 1, "mode": "setup"}:
        if mode == "production":
            raise PipelineError("CF_VERIFIED_PREVIEW_REQUIRED")
        return True
    if (not isinstance(previous, dict) or set(previous) != {"schemaVersion", "mode", "sourceCommit", "collectedAt", "productsSha256"}
            or previous["schemaVersion"] != 1 or previous["mode"] not in {"preview", "production"}
            or not valid_sha(previous["sourceCommit"])
            or not re.fullmatch(r"[0-9a-f]{64}", str(previous["productsSha256"]))):
        raise PipelineError("CF_PREVIOUS_RELEASE_INVALID")
    old = timestamp(previous["collectedAt"])
    if old > collected:
        raise PipelineError("CF_OLDER_GENERATION_REFUSED")
    if old.astimezone(JST).date() == collected.astimezone(JST).date():
        if old != collected or previous["productsSha256"] != product_hash:
            raise PipelineError("CF_SAME_DAY_GENERATION_CONFLICT")
        if previous["mode"] != mode:
            raise PipelineError("CF_MODE_CHANGE_REQUIRES_NEW_GENERATION")
        return False  # exact generation already copied; verify, never rewrite.
    return True


def canonical_url(name):
    if not re.fullmatch(r"[a-z0-9-]+\.html", name):
        raise PipelineError("CF_CANONICAL_PATH_INVALID")
    return SITE + "/" + ("" if name == "index.html" else name[:-5])


def navigation_metadata(name, markup):
    """Describe only the visible site name and the two supported navigation patterns."""
    brand = re.findall(r'<a class="brand" href="index\.html">([^<>]+)</a>', markup)
    if len(brand) != 1 or not (label := html_lib.unescape(brand[0]).strip()):
        return ""
    tags = f'<meta property="og:site_name" content="{html_lib.escape(label)}">'
    if name == "index.html":
        data = {"@context": "https://schema.org", "@type": "WebSite",
                "name": label, "url": canonical_url(name)}
    else:
        crumbs = re.findall(
            r'<nav class="breadcrumb" aria-label="パンくず"><a href="index\.html">ホーム</a><span>›</span>'
            r'(<a href="comparisons\.html">条件別比較</a><span>›</span>)?<span>([^<>]+)</span></nav>',
            markup)
        if len(crumbs) != 1 or not (current := html_lib.unescape(crumbs[0][1]).strip()):
            return tags
        path = [("ホーム", "index.html")]
        if crumbs[0][0]:
            path.append(("条件別比較", "comparisons.html"))
        path.append((current, name))
        data = {"@context": "https://schema.org", "@type": "BreadcrumbList",
                "itemListElement": [{"@type": "ListItem", "position": i,
                                     "name": title, "item": canonical_url(route)}
                                    for i, (title, route) in enumerate(path, 1)]}
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
    return tags + '<script type="application/ld+json">' + payload + '</script>'


def direct_navigation(name, markup, names):
    """Use the sitemap path on Pages, leaving the original offline bundle intact."""
    # The note preflight and the independent uptime monitor also run from
    # older checkouts. Keep their exact homepage link contracts intact.
    pinned = {"comparisons.html", "sim-optimizer.html", "product-selector.html",
              "charger-planner.html"} if name == "index.html" else set()
    starts = [0] + [m.end() for m in re.finditer("\n", markup)]
    changes = []

    class Links(HTMLParser):
        def handle_starttag(self, tag, attrs):
            if tag != "a":
                return
            # Only plain links in our fixed markup. In particular, the GA4
            # data-guide events require the original href, including fragments.
            raw = self.get_starttag_text()
            match = re.fullmatch(
                r'<a(?: class="(?:brand|category-chip|active|cta)")? href="([a-z0-9-]+\.html)">', raw)
            if not match or (target := match[1]) not in names or target in pinned:
                return
            line, col = self.getpos()
            offset = starts[line-1] + col
            changes.append((offset + match.start(1), offset + match.end(1),
                            urlsplit(canonical_url(target)).path))

    parser = Links(convert_charrefs=False)
    parser.feed(markup)
    parser.close()
    # Splice just the href values. Do not serialize or re-escape the HTML.
    parts, cursor = [], 0
    for start, end, path in changes:
        parts.extend((markup[cursor:start], path))
        cursor = end
    return "".join(parts) + markup[cursor:]


def apply_production_seo(output, names):
    """Change only the isolated copy, never site config, products or the bundle."""
    for name in sorted(n for n in names if n.endswith(".html")):
        page = output / name
        old = LEGACY + "/" + name
        new = canonical_url(name)
        html = page.read_text(encoding="utf-8")
        if html.count(f'<link rel="canonical" href="{old}">') != 1:
            raise PipelineError("CF_LEGACY_CANONICAL_MISMATCH")
        # Exact page URL used by canonical, Open Graph, and WebApplication JSON-LD.
        html = html.replace(old + '"', new + '"').replace(old + '#webapp"', new + '#webapp"')
        html = html.replace("</head>", navigation_metadata(name, html) + "</head>", 1)
        html = direct_navigation(name, html, names)
        page.write_text(html, encoding="utf-8")
    sitemap = output / "sitemap.xml"
    tree = ET.parse(sitemap)
    for node in tree.getroot().iter():
        if node.tag.rsplit("}", 1)[-1] == "loc":
            if not node.text or not node.text.startswith(LEGACY + "/"):
                raise PipelineError("CF_SITEMAP_PAGE_SET_MISMATCH")
            node.text = canonical_url(node.text.removeprefix(LEGACY + "/"))
    # Keep the sitemap namespace canonical rather than emitting ns0 prefixes.
    ET.register_namespace("", "http://www.sitemaps.org/schemas/sitemap/0.9")
    tree.write(sitemap, encoding="utf-8", xml_declaration=True)
    robots = output / "robots.txt"
    text = robots.read_text(encoding="utf-8")
    old = "Sitemap: " + LEGACY + "/sitemap.xml"
    if text.count(old) != 1:
        raise PipelineError("CF_LEGACY_ROBOTS_MISMATCH")
    robots.write_text(text.replace(old, "Sitemap: " + SITE + "/sitemap.xml"), encoding="utf-8")


def prepare(root, bundle, output, previous, source_commit, now):
    cfg = config(root)
    mode = cfg["mode"]
    if not cfg["enabled"]:
        raise PipelineError("CF_PREVIEW_DISABLED")
    local = now.astimezone(JST)
    if (local.hour, local.minute) < (6, 50):
        raise PipelineError("CF_BEFORE_PUBLICATION")
    validate_site_publication(root, now)
    manifest = verify_bundle(bundle, now)
    if manifest.get("purpose") != "site" or manifest.get("sourceCommit") != source_commit:
        raise PipelineError("CF_SOURCE_MISMATCH")
    status = load_json(root / "data/collection-status.json")
    collected = timestamp(status["collectedAt"])
    product_hash = status["productsSha256"]
    if not check_previous(previous, collected, product_hash, mode):
        return False
    source = bundle / "docs"
    names = paths_in(source)
    if not REQUIRED <= names or any(
        name not in STATIC and not re.fullmatch(r"[a-z0-9-]+\.html", name) for name in names
    ):
        raise PipelineError("CF_UNEXPECTED_PUBLIC_FILE")
    if output.exists() or output.is_relative_to(root) or root.is_relative_to(output):
        raise PipelineError("CF_OUTPUT_PATH_INVALID")
    # Validate the exact source pages and product URLs before adding the
    # independently checked Cloudflare-only campaign section and disclosure.
    # Preview canonical and sitemap intentionally still point to legacy Pages.
    # A current production bundle must contain the reviewed 404, not a new
    # article. Existing sealed trees remain auditable without inventing a file.
    if mode == "production" and missing_page.NAME not in names:
        raise PipelineError("CF_ERROR_DOCUMENT_MISSING")
    if missing_page.NAME in names and (source / missing_page.NAME).read_bytes() != missing_page.CONTENT:
        raise PipelineError("CF_ERROR_DOCUMENT_INVALID")
    content = names - {missing_page.NAME}
    pages = sorted(source / n for n in content if n.endswith(".html"))
    for page in pages:
        html = page.read_text(encoding="utf-8")
        if f'<link rel="canonical" href="{LEGACY}/{page.name}">' not in html:
            raise PipelineError("CF_LEGACY_CANONICAL_MISMATCH")
        if "adsbygoogle" in html or "googlesyndication" in html:
            raise PipelineError("CF_UNAPPROVED_AD_SCRIPT")
    audit_affiliate_links(load_json(root / "data/products.json"), pages)
    locs = {node.text for node in ET.parse(source / "sitemap.xml").getroot().iter()
            if node.tag.rsplit("}", 1)[-1] == "loc"}
    if locs != {LEGACY + "/" + page.name for page in pages}:
        raise PipelineError("CF_SITEMAP_PAGE_SET_MISMATCH")
    shutil.copytree(source, output)
    if mode == "production":
        apply_production_seo(output, content)
        audit_affiliate_links(load_json(root / "data/products.json"), sorted(output / n for n in content if n.endswith(".html")))
    # The official campaign uses /hsc/ links, not product /hgc/ links.
    # Keep the independent product audit strict, then validate and insert the
    # exact owner-supplied campaign HTML without changing the audited links.
    apply_campaign_banner(root, output)
    if mode == "production":
        apply_sim_service_affiliate(root, output)
    (output / "_headers").write_text(PRODUCTION_HEADERS if mode == "production" else HEADERS, encoding="utf-8", newline="\n")
    write_json(output / "release-status.json", {
        "schemaVersion": 1, "mode": mode, "sourceCommit": source_commit,
        "collectedAt": status["collectedAt"], "productsSha256": product_hash,
    })
    return True


class SameOriginRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urlsplit(newurl)
        if (target.scheme != "https" or target.netloc != urlsplit(SITE).netloc
                or target.query or target.fragment):
            raise PipelineError("CF_UNEXPECTED_REDIRECT")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch_missing(opener, timeout):
    """Only the reserved missing path must return 404. A SPA 200 can be a stale edge."""
    request = urllib.request.Request(SITE + missing_page.PROBE, headers={
        "User-Agent": "gadget-cloudflare-release-check/1.0", "Cache-Control": "no-cache"})
    try:
        response = opener.open(request, timeout=timeout)
    except urllib.error.HTTPError as exc:
        if exc.code != 404:
            raise
        response = exc
    with response:
        if response.geturl() != request.full_url or response.status != 404:
            raise PipelineError("CF_LIVE_BYTES_MISMATCH")
        if response.headers.get_content_type() != "text/html":
            raise PipelineError("CF_LIVE_RESPONSE_INVALID")
        raw = response.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            raise PipelineError("CF_LIVE_RESPONSE_INVALID")
        return raw, response.headers.get("X-Robots-Tag", ""), "text/html"


def fetch(name):
    if name == missing_page.NAME:
        from publication_gate import NoRedirect
        return fetch_missing(urllib.request.build_opener(NoRedirect()), 15)[:2]
    opener = urllib.request.build_opener(SameOriginRedirect(),
        urllib.request.HTTPSHandler(context=ssl.create_default_context()))
    url = SITE + ("/" if name == "index.html" else "/" + name)
    request = urllib.request.Request(url, headers={
        "User-Agent": "gadget-cloudflare-release-check/1.0", "Cache-Control": "no-cache"})
    with opener.open(request, timeout=15) as response:
        if response.status != 200:
            raise PipelineError("CF_HTTP_NOT_200")
        raw = response.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            raise PipelineError("CF_RESPONSE_TOO_LARGE")
        return raw, response.headers.get("X-Robots-Tag", "")


def verify_public(directory, fetcher=fetch):
    """Every expected page and asset, not merely the home and two free tools."""
    names = paths_in(directory)
    if not {"index.html", "_headers", "release-status.json"} <= names:
        raise PipelineError("CF_RELEASE_FILES_MISSING")
    status = load_json(directory / "release-status.json")
    mode = status.get("mode")
    if mode not in {"setup", "preview", "production"}:
        raise PipelineError("CF_RELEASE_MODE_INVALID")
    expected = PRODUCTION_HEADERS if mode == "production" else HEADERS
    if (directory / "_headers").read_bytes() != expected.encode("utf-8"):
        raise PipelineError("CF_RELEASE_HEADERS_MISMATCH")
    for name in sorted(names - {"_headers"}):
        raw, robots = fetcher(name)
        if raw != (directory / name).read_bytes():
            # Only locally validated public names. Never print response bodies or URLs.
            label = name if (name in STATIC | {"release-status.json"}
                             or re.fullmatch(r"[a-z0-9-]{1,80}\.html", name)) else "other"
            print(f"CF_LIVE_DIFFERENCE file={label}", flush=True)
            raise PipelineError("CF_LIVE_BYTES_MISMATCH")
        if name.endswith(".html"):
            if mode != "production" and "noindex" not in robots.lower():
                raise PipelineError("CF_PREVIEW_NOINDEX_MISSING")
            if name == missing_page.NAME:
                if raw != missing_page.CONTENT:
                    raise PipelineError("CF_ERROR_DOCUMENT_INVALID")
                continue
            if mode == "production":
                if "noindex" in robots.lower():
                    raise PipelineError("CF_PRODUCTION_NOINDEX_PRESENT")
                html = raw.decode("utf-8")
                if f'<link rel="canonical" href="{canonical_url(name)}">' not in html or re.search(r'<meta[^>]+(?:name=["\']robots["\'][^>]*noindex|http-equiv=["\']refresh)', html, re.I):
                    raise PipelineError("CF_PRODUCTION_CANONICAL_OR_ROBOTS_INVALID")
    return len(names) - 1


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode", choices=["check-config", "prepare", "verify"])
    p.add_argument("--root", type=Path, default=Path.cwd())
    p.add_argument("--bundle", type=Path)
    p.add_argument("--output", type=Path)
    p.add_argument("--previous", type=Path)
    p.add_argument("--source-commit")
    args = p.parse_args()
    try:
        if args.mode == "check-config":
            print("enabled" if config(args.root)["enabled"] else "disabled")
        elif args.mode == "prepare":
            changed = prepare(args.root.resolve(), args.bundle.resolve(), args.output.resolve(),
                              load_json(args.previous), args.source_commit, datetime.now(timezone.utc))
            print("READY" if changed else "ALREADY_RELEASED")
        else:
            for attempt in range(5):
                try:
                    count = verify_public(args.output)
                    print(f"CF_PUBLIC_VERIFIED: {count} files")
                    break
                except (PipelineError, OSError, urllib.error.URLError, TimeoutError):
                    if attempt == 4:
                        raise PipelineError("CF_PUBLIC_NOT_VERIFIED") from None
                    time.sleep(20)
    except (PipelineError, OSError, ValueError, ET.ParseError, AttributeError, TypeError):
        # No response payload, source URL, product identifiers or secrets.
        print("CF_PREVIEW_FAILED", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
