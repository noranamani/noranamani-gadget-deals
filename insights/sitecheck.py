"""Read an already verified clean-URL release without visiting any link."""
from collections import Counter
from hashlib import sha256
from html.parser import HTMLParser
import json
import re
from urllib.parse import unquote, urljoin, urlsplit
import xml.etree.ElementTree as XML

from .topics import SITE, TOOLS, normalize


def canonical(page):
    return SITE + "/" + ("" if page == "index" else page)


class Page(HTMLParser):
    def __init__(self, raw):
        super().__init__()
        self.ids, self.hrefs, self.canonicals = set(), [], []
        self.metadata, self.schemas, self.headings = {}, [], []
        self.duplicates = set()
        self.buffer = None
        self.title = None
        self.feed(raw)
        self.close()

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if "id" in a:
            if a["id"] in self.ids:
                self.duplicates.add("id")
            self.ids.add(a["id"])
        if tag == "a" and "href" in a:
            self.hrefs.append(a["href"])
        if tag == "link" and a.get("rel") == "canonical":
            self.canonicals.append(a.get("href"))
        if tag == "meta" and a.get("name") in {"robots", "description", "viewport"}:
            if a["name"] in self.metadata:
                self.duplicates.add("meta")
            self.metadata[a["name"]] = a.get("content", "")
        if tag in ("title", "h1") or (tag == "script" and a.get("type") == "application/ld+json"):
            self.buffer = ""

    def handle_data(self, data):
        if self.buffer is not None:
            self.buffer += data

    def handle_endtag(self, tag):
        if self.buffer is None:
            return
        if tag == "title":
            if self.title is not None:
                self.duplicates.add("title")
            self.title = self.buffer.strip()
        elif tag == "h1":
            self.headings.append(self.buffer.strip())
        elif tag == "script":
            self.schemas.append(json.loads(self.buffer))
        else:
            return
        self.buffer = None


def valid_schema(obj, url, urls):
    if not isinstance(obj, dict) or obj.get("@context") != "https://schema.org":
        return False
    kind = obj.get("@type")
    if kind == "BreadcrumbList":
        rows = obj.get("itemListElement", [])
        return (len(rows) >= 2 and rows[-1].get("item", url) == url and
                all(e.get("@type") == "ListItem" and e.get("position") == i and e.get("name")
                    and e.get("item", url if i == len(rows) else None) in urls
                    for i, e in enumerate(rows, 1)))
    if not obj.get("name") or obj.get("url") != url:
        return False
    if kind == "WebApplication":
        offer = obj.get("offers", {})
        return (obj.get("isAccessibleForFree") is True and offer.get("price") == 0
                and offer.get("priceCurrency") == "JPY" and offer.get("@type") == "Offer")
    return kind == "WebSite" and url == SITE + "/"


def audit(directory):
    # The offline reader is deployed independently from the site builder. Permit
    # exactly the reviewed utility document, including on old/new release diffs.
    fallback = directory / "404.html"
    if fallback.is_symlink() or (fallback.exists() and (
            not fallback.is_file() or fallback.stat().st_size > 8192 or
            sha256(fallback.read_bytes()).hexdigest() !=
            "606e4024f44f62372950e0d533d803635987d70053270f0cdfc6d32348264296")):
        raise ValueError("error-document")
    pages = {p.stem: Page(p.read_text(encoding="utf-8")) for p in sorted(directory.glob("*.html"))
             if p.name != "404.html" and re.fullmatch(r"[a-z0-9-]+\.html", p.name)}
    errors = []
    urls = {canonical(name) for name in pages}
    raw = (directory / "sitemap.xml").read_bytes()
    if len(raw) > 1024 * 1024 or b"<!" in raw or b"\0" in raw:
        raise ValueError("unsafe sitemap")
    ns = "{http://www.sitemaps.org/schemas/sitemap/0.9}"
    locations = [e.text for e in XML.fromstring(raw).findall(f"{ns}url/{ns}loc")]
    if len(urls) != len(locations) or set(locations) != urls:
        errors.append("sitemap")
    robots = (directory / "robots.txt").read_text(encoding="utf-8").splitlines()
    if not {"User-agent: *", "Allow: /", f"Sitemap: {SITE}/sitemap.xml"}.issubset(robots) or any(
            re.match(r"^\s*disallow:\s*\S", row, re.I) for row in robots):
        errors.append("robots")
    if not TOOLS.union({"index"}).issubset(pages):
        errors.append("required-pages")
    count = 0
    adjacency = {name: set() for name in pages}
    kinds = Counter()
    titles, descriptions = set(), set()
    for name, p in pages.items():
        url = canonical(name)
        if p.canonicals != [url]:
            errors.append(name + ":canonical")
        if (p.duplicates or len(p.headings) != 1 or not p.headings[0] or
                "width=device-width" not in p.metadata.get("viewport", "") or
                re.search(r"noindex|nofollow|none", p.metadata.get("robots", ""), re.I)):
            errors.append(name + ":head")
        for label, value, seen in (("title", p.title, titles), ("description", p.metadata.get("description"), descriptions)):
            if not value or normalize(value) in seen:
                errors.append(name + ":" + label)
            seen.add(normalize(value or ""))
        for obj in p.schemas:
            if not valid_schema(obj, url, urls):
                errors.append(name + ":schema")
            elif obj["@type"] in {"WebSite", "BreadcrumbList", "WebApplication"}:
                kinds[obj["@type"]] += 1
        if name in TOOLS and not any(o.get("@type") == "WebApplication" for o in p.schemas):
            errors.append(name + ":tool-schema")
        for href in p.hrefs:
            dest = urlsplit(urljoin(url, href))
            if dest.netloc != urlsplit(SITE).netloc:
                continue
            target = unquote(dest.path).removeprefix("/").removesuffix(".html") or "index"
            count += 1
            if target not in pages or dest.scheme != "https" or (
                    dest.fragment and unquote(dest.fragment) not in pages[target].ids):
                errors.append(name + ":link")
            else:
                adjacency[name].add(target)
    reached, pending = set(), ["index"]
    while pending:
        key = pending.pop()
        if key not in reached:
            reached.add(key)
            pending.extend(adjacency.get(key, ()))
    if reached != set(pages):
        errors.append("unreachable")
    if errors:
        # Fixed error types only. Never serialize raw links or HTML.
        raise ValueError("site:" + ",".join(sorted(set(errors))[:24]))
    return {"pages": len(pages), "links": count, "structured": dict(kinds), "sitemap": len(locations),
            "titles": {key: p.title for key, p in pages.items()}}
