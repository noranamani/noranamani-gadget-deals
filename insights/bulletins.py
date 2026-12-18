"""Private pointers from an official RSS 1.0 reader. No page fetch, copy, inference of demand or diagnosis."""
from datetime import datetime, timedelta
import http.client
import re
from urllib.parse import urlsplit
import xml.etree.ElementTree as XML

from .signals import FEEDS, JST, LIMIT, fetch, parse_xml
from .topics import MODELS, RISK, normalize, symptoms

NS = {"rdf": "http://www.w3.org/1999/02/22-rdf-syntax-ns#",
      "rss": "http://purl.org/rss/1.0/", "dc": "http://purl.org/dc/elements/1.1/"}
LABELS = {"product": "製品の新着", "support": "サポート", "network": "重要な告知",
          "news_release": "報道発表"}
WINDOW = 30
REVIEW_MODELS = {
    "/support/product_update/hr02/index.html": "hr02",
    "/product/xrealaura/index.html": "xreal aura",
    "/info/news_release/2026/12/14_00.html": "xreal aura",
}
MANUAL_EVENTS = {"提供内容の変更", "通信状況の確認", "不具合の確認", "契約条件の確認"}


def pointer(raw):
    # Do not retain query strings or follow URLs, even on an official feed.
    if not raw.startswith("https://www.docomo.ne.jp/") or not raw.isascii() or len(raw) > 235:
        return None
    link = urlsplit(raw)
    if not re.fullmatch(r"/(?:info|support|product|service|area|charge|campaign)/"
                        r"(?:[a-zA-Z0-9_-]{1,55}/)*(?:[a-zA-Z0-9_-]{1,65}\.html?)?", link.path):
        return None
    return "https://www.docomo.ne.jp" + link.path


def parse(raw, now):
    tree = parse_xml(raw, LIMIT // 4)
    if tree.tag != "{" + NS["rdf"] + "}RDF" or tree.find("rss:channel", NS) is None:
        raise ValueError("rdf-format")
    items = tree.findall("rss:item", NS)
    if not 1 <= len(items) <= 100:
        raise ValueError("rdf-items")
    seen, skipped = {}, 0
    for item in items:
        title = normalize(item.findtext("rss:title", "", NS))
        url = pointer(item.findtext("rss:link", "", NS).strip())
        try:
            timestamp = datetime.fromisoformat(item.findtext("dc:date", "", NS).strip())
        except ValueError:
            skipped += 1
            continue
        if (not url or not timestamp.tzinfo or timestamp > now + timedelta(minutes=5)
                or not 1 <= len(title) <= 500):
            skipped += 1
            continue
        if not timedelta(minutes=-5) <= now - timestamp < timedelta(days=WINDOW):
            continue
        models = set(MODELS.findall(title))
        models.update(re.findall(r"(?<![a-z0-9])(?:(?:sc|so|sh|f|l|ky|ar|mo|hw|d)-[0-9]{2}[a-z]|"
                                 r"hr0[1-9]|xreal aura)(?![a-z0-9])", title))
        event = "お知らせ"
        for pattern, name in ((r"障害|不通|規制|復旧", "通信状況の確認"),
                              (r"不具合|不良|不調|修理|リコール", "不具合の確認"),
                              (r"更新|アップデート|バージョンアップ|提供開始", "提供内容の変更"),
                              (r"発売|予約開始|販売開始", "新製品"),
                              (r"料金|プラン|割引", "契約条件の確認")):
            if re.search(pattern, title):
                event = name
                break
        stamp = timestamp.astimezone(JST).isoformat()
        fact = {"url": url, "published": stamp, "event": event, "models": sorted(models),
                "symptoms": symptoms(title), "manual": bool(RISK.search(title))}
        if url in seen:
            manual = seen[url]["manual"] or fact["manual"]
            seen[url]["manual"] = fact["manual"] = manual
        if url not in seen or seen[url]["published"] < stamp:
            seen[url] = fact
    if skipped == len(items):
        raise ValueError("no-useable-records")
    return {"items": len(items), "skipped": skipped, "facts": list(seen.values())}


def read_feed(source, now, previous=None, reader=fetch):
    info = {"source": FEEDS[source], "label": LABELS[source],
            "observed": now.astimezone(JST).isoformat(timespec="seconds")}
    if (not isinstance(previous, dict) or previous.get("source") != info["source"]
            or previous.get("status") not in {"ok", "unchanged"}):
        previous = None
    try:
        response = reader(previous, source=source)
        if response is None:
            if previous is None:
                raise ValueError("304-without-records")
            facts = [item for item in previous["facts"]
                     if timedelta(minutes=-5) <= now - datetime.fromisoformat(item["published"]) < timedelta(days=WINDOW)]
            return {**previous, **info, "status": "unchanged", "facts": facts}
        raw, etag, modified = response
        return {**info, **parse(raw, now), "status": "ok", "etag": etag, "modified": modified}
    except (KeyError, OSError, ValueError, TypeError, AttributeError, OverflowError, XML.ParseError, http.client.HTTPException):
        return {**info, "status": "unavailable", "items": None, "facts": []}


def consolidate(feeds):
    """URLs can differ between a product feed and its press release. Never count copies as issues."""
    rows = {}
    for name, snapshot in feeds.items():
        if snapshot["status"] not in ("ok", "unchanged") or snapshot["source"] != FEEDS[name]:
            continue
        for item in snapshot["facts"]:
            url = item["url"]
            if pointer(url) != url:
                raise ValueError("invalid-reference")
            model = REVIEW_MODELS.get(urlsplit(url).path)
            models = sorted(set(item["models"]) | ({model} if model else set()))
            row = rows.setdefault(url, {**item, "models": models, "channels": []})
            manual = row["manual"] or item["manual"] or name == "network" or item["event"] in MANUAL_EVENTS
            if row["published"] < item["published"]:
                row.update(item, models=models)
            row["channels"].append(name)
            row["manual"] = manual
    groups = {}
    for url, row in sorted(rows.items()):
        if row["models"] and row["event"] == "新製品":
            key = (row["published"][:10], tuple(row["models"]))
        else:
            key = url
        if key not in groups:
            groups[key] = {**row, "sources": [url]}
            continue
        result = groups[key]
        result["sources"].append(url)
        result["channels"] = sorted(set(result["channels"] + row["channels"]))
        result["symptoms"] = sorted(set(result["symptoms"] + row["symptoms"]))
        result["manual"] |= row["manual"]
    return sorted(groups.values(), key=lambda x: (x["published"], x["url"]), reverse=True)
