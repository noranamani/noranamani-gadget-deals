"""Single official feed, no scraping. Search data enters as a local Search Console export."""
from __future__ import annotations

import csv
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import http.client
import re
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, Request, build_opener
import xml.etree.ElementTree as XML

from .topics import RSS, SEARCH, TOPICS, classify, normalize, symptoms

JST = timezone(timedelta(hours=9))
LIMIT = 512 * 1024
FEEDS = {name: f"https://www.docomo.ne.jp/info/rss/{name}.rdf"
         for name in ("product", "support", "network", "news_release")}


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def fetch(previous, *, source="trends"):
    url = RSS if source == "trends" else FEEDS[source]
    limit = LIMIT if source == "trends" else LIMIT // 4
    headers = {"User-Agent": "GadgetTopicReview/1.0 (RSS reader)",
               "Accept": "application/rss+xml,application/xml,text/xml"}
    for key, field in (("etag", "If-None-Match"), ("modified", "If-Modified-Since")):
        if previous and previous.get(key) and re.fullmatch(r"[\x20-\x7e]{1,180}", previous[key]):
            headers[field] = previous[key]
    try:
        with build_opener(NoRedirect()).open(Request(url, headers=headers), timeout=12) as reply:
            if reply.status != 200 or reply.geturl() != url or reply.headers.get_content_type() not in {
                    "application/xml", "application/rss+xml", "application/rdf+xml", "text/xml"}:
                raise ValueError("feed-response")
            return reply.read(limit + 1), reply.headers.get("ETag"), reply.headers.get("Last-Modified")
    except HTTPError as exc:
        exc.close()
        if exc.code == 304 and any(k.startswith("If-") for k in headers):
            return None
        raise


def parse_xml(raw, limit):
    if not 0 < len(raw) <= limit or b"\0" in raw or re.search(br"<!\s*(DOCTYPE|ENTITY)", raw, re.I):
        raise ValueError("feed-shape")
    return XML.fromstring(raw.decode("utf-8-sig"))


def parse_rss(raw, now):
    tree = parse_xml(raw, LIMIT)
    items = tree.findall("./channel/item")
    if tree.tag != "rss" or not 1 <= len(items) <= 100:
        raise ValueError("feed-items")
    seen, hits = set(), {}
    for item in items:
        title = normalize(item.findtext("title", ""))
        published = parsedate_to_datetime(item.findtext("pubDate", ""))
        if not title or len(title) > 500 or not published.tzinfo or published > now + timedelta(minutes=5):
            raise ValueError("feed-item")
        if title in seen:
            continue
        seen.add(title)
        topic, problem, risk, models = classify(title)
        signs = symptoms(title)
        if not (topic or models or "通信障害" in signs):
            continue
        # No RSS titles, excerpts, user names, images, search terms or news links on disk.
        key = topic, problem, risk, tuple(models), tuple(signs)
        observed = published.astimezone(JST).isoformat()
        if key not in hits or observed > hits[key]["published"]:
            hits[key] = {"topic": topic, "problem": problem, "risk": risk, "models": models, "symptoms": signs,
                         "published": observed}
    return {"items": len(seen), "hits": list(hits.values())}


def recent_hits(result, now):
    if not result or result["status"] not in ("ok", "unchanged"):
        return []
    if not timedelta(0) <= now - datetime.fromisoformat(result["observed"]) < timedelta(days=1):
        return []
    return [h for h in result["hits"] if timedelta(minutes=-5) <=
            now - datetime.fromisoformat(h["published"]) < timedelta(days=2)]


def observe(now, previous=None, reader=fetch):
    """The caller keeps immutable day snapshots, including errors. No retries inside a run."""
    stamp = now.astimezone(JST).isoformat(timespec="seconds")
    base = {"source": RSS, "credit": "Google Trends 日本", "observed": stamp}
    try:
        response = reader(previous)
        if response is None:
            if not previous or previous["status"] not in ("ok", "unchanged"):
                raise ValueError("no-cache")
            return {**previous, **base, "status": "unchanged"}
        raw, etag, modified = response
        result = parse_rss(raw, now)
        return {**base, **result, "status": "ok", "etag": etag, "modified": modified}
    except (OSError, ValueError, OverflowError, IndexError, TypeError, XML.ParseError, http.client.HTTPException):
        # Never include network errors or source text in a public log. A stale hit is not current.
        return {**base, "status": "unavailable", "items": None, "hits": []}


def change(current, previous, now):
    """A change of membership is not a volume, a rank or a count of people."""
    if not previous or any(x["status"] == "unavailable" for x in (current, previous)):
        return None
    before = datetime.fromisoformat(previous["observed"])
    if (now.astimezone(JST).date() - before.astimezone(JST).date()).days != 1:
        return None

    def names(items):
        return {h["topic"] for h in items if h["topic"]} | {m for h in items for m in h["models"]}

    old = names(recent_hits(previous, before))
    latest = names(recent_hits(current, now))
    return {"entered": sorted(latest - old), "retained": sorted(latest & old), "left": sorted(old - latest)}


def integer(value):
    if not re.fullmatch(r"(?:\d{1,3}(?:,\d{3})+|\d{1,12})", value, re.ASCII) or len(value) > 16:
        raise ValueError("invalid metric")
    return int(value.replace(",", ""))


def read_queries(stream, start: date, end: date, today: date):
    """One site, one *non-comparison* Queries.csv or one period from the existing 検索上位 sheet."""
    if start > end or end >= today or (end - start).days >= 90:
        raise ValueError("date-range")
    rows = csv.reader(stream, strict=True)
    header = next(rows, [])
    sheet = header[:9] == ["実行ID", "サイト", "開始日", "終了日", "種類", "順位", "検索語句 / ページ", "クリック", "表示"]
    if not sheet and header[:3] not in (["上位のクエリ", "クリック数", "表示回数"],
            ["上位のクエリ", "クリック", "表示回数"], ["Top queries", "Clicks", "Impressions"]):
        raise ValueError("query-format")
    seen, groups, models = {}, {}, set()
    unsafe, leads = set(), set()
    run = None
    for n, row in enumerate(rows):
        if n >= 25000 or len(row) < (9 if sheet else 3):
            raise ValueError("query-rows")
        if sheet:
            if row[1:4] != ["ガジェット", start.isoformat(), end.isoformat()] or row[4] not in (
                    "query", "クエリ", "検索語句"):
                continue
            if run is not None and row[0] != run:
                raise ValueError("multiple exports")
            run = row[0]
            row = row[6:]
        label = normalize(row[0])
        clicks, views = integer(row[1]), integer(row[2])
        if not label or len(label) > 1000:
            raise ValueError("empty query")
        if label in seen:
            if seen[label] != (clicks, views):
                raise ValueError("conflicting duplicate")
            continue
        seen[label] = clicks, views
        topic, problem, risk, devices = classify(label)
        models.update(devices)
        signs = symptoms(label)
        if topic or devices or "通信障害" in signs:
            for sign in signs:
                leads.add((topic or "", sign, risk, tuple(devices)))
        if not topic:
            continue
        if risk:
            unsafe.add(topic)
            continue
        group = groups.setdefault(topic, {"impressions": 0, "clicks": 0, "problemImpressions": 0,
                                          "problemClicks": 0})
        group["impressions"] += views
        group["clicks"] += clicks
        if problem:
            group["problemImpressions"] += views
            group["problemClicks"] += clicks
    # A missing row is not a measured zero. GSC can omit low-volume queries.
    return {"source": SEARCH, "start": start.isoformat(), "end": end.isoformat(),
            "rows": len(seen), "topics": groups, "models": sorted(models), "manual": sorted(unsafe),
            "leads": [{"topic": k or None, "symptom": s, "risk": danger, "models": list(m)}
                      for k, s, danger, m in sorted(leads)]}


def compare_queries(current, previous):
    if not current or not previous:
        return None
    a, b, c, d = (date.fromisoformat(s) for x in (previous, current) for s in (x["start"], x["end"]))
    if b + timedelta(days=1) != c or b - a != d - c:
        raise ValueError("periods not adjacent or unequal")
    return {key: current["topics"][key]["problemImpressions"] - previous["topics"][key]["problemImpressions"]
            for key in TOPICS if key in current["topics"] and key in previous["topics"]}
