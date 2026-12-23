"""Private measurements. No GA write, OAuth, ad request, private URL or conversion model."""
import csv
from datetime import date, timedelta
import re

from .signals import integer
from .topics import SITE, TOPICS

METRICS = {
    "セッション": "sessions", "アクティブユーザー": "activeUsers", "ページ閲覧": "views",
    "note参照元セッション": "noteSessions", "検索クリック": "searchClicks", "検索表示": "impressions",
    "商品リンククリック": "affiliate_click", "楽天バナークリック": "rakuten_banner_click",
    "楽天モバイル広告クリック": "sim_service_click", "通信費診断利用": "sim_tool_used",
    "商品選定ツール利用": "product_selector_used", "充電器の出力計算": "charger_planner_used",
}
NAVIGATION = {"navigationToTool", "navigationToComparison", "navigationToCategory"}
PATH_METRICS = set(METRICS.values()) | {"landingSessions", "gadget_navigation", "organicSessions"} | NAVIGATION
PROPERTY_METRICS = set(METRICS.values()) | {
    "gadget_navigation", "organicSessions", "directSessions", "legacyReferralSessions", "engagedSessions",
} | NAVIGATION
LEGACY_ROOT = "/noranamani-gadget-deals"
# Optional, separated by official attribution dimension. Not allocated from GA clicks.
RAKUTEN = {"rakutenClicks", "orders", "pending", "cancelled", "confirmedYen"}
# Only released copies have a first eligible measurement date. A review is not a release.
RELEASED = {"family-data": date(2026, 12, 21), "hub-display": date(2026, 12, 21)}


def weekly(stream, today):
    rows = csv.reader(stream, strict=True)
    if next(rows, [])[:9] != ["サイト", "対象開始", "対象終了", "比較開始", "比較終了",
                              "指標", "単位", "今回", "前回"]:
        raise ValueError("weekly-header")
    by_period = {}
    for r in rows:
        if not r or r[0] != "ガジェット":
            continue
        if len(r) < 9:
            raise ValueError("weekly-row")
        if r[5] not in METRICS:
            continue
        a, b, c, d = map(date.fromisoformat, r[1:5])
        if not (a == b - timedelta(days=6) and c == a - timedelta(days=7)
                and d == a - timedelta(days=1) and b < today):
            raise ValueError("weekly-range")
        for start, end, value in ((a, b, r[7]), (c, d, r[8])):
            key = METRICS[r[5]]
            v = integer(value) if value else None
            group = by_period.setdefault((start, end), {})
            if key in group and group[key] != v:
                raise ValueError("different numbers for one period")
            group[key] = v
    if not by_period:
        raise ValueError("no gadget data")
    # Pick a contiguous chain ending on the latest available date. Do not add rolling windows.
    chain = []
    end = max(by_period)[1]
    while len(chain) < 8:
        start = end - timedelta(days=6)
        if (start, end) not in by_period:
            break
        counts = by_period[start, end]
        views, clicks = counts.get("impressions"), counts.get("searchClicks")
        chain.append({"from": str(start), "to": str(end), "values": counts,
                      "ctr": clicks / views if views and clicks is not None else None})
        end = start - timedelta(days=1)
    return {"weeks": chain, "otherWindowsNotSummed": len(by_period) - len(chain),
            "ownerFilter": "unknown", "attribution": "site-totals-only"}


def observed_page(value, titles):
    """Retain GA's path dimension. A path alone does not prove which host served a view."""
    path = value.removeprefix(SITE)
    if path == LEGACY_ROOT or path.startswith(LEGACY_ROOT + "/"):
        relative = path[len(LEGACY_ROOT):] or "/"
        family = "legacy-path"
    else:
        relative = path
        family = "root-path"
    if relative != "/" and not re.fullmatch(r"/[a-z0-9-]+(?:\.html)?", relative):
        raise ValueError("bad path")
    page = relative[1:].removesuffix(".html") or "index"
    if page not in titles:
        raise ValueError("unknown page")
    return page, path, family


def page_rows(stream, titles, today):
    """Normalized GA4, GSC or official Rakuten aggregates. No raw search terms, IDs, query strings or payments."""
    reader = csv.reader(stream, strict=True)
    if next(reader, None) != ["start", "end", "page", "audience", "metric", "value"]:
        raise ValueError("measurement-header")
    table = {}
    periods = {}
    for row in reader:
        if len(row) != 6:
            raise ValueError("measurement-shape")
        first, last, page, audience, metric, value = row
        start, end = date.fromisoformat(first), date.fromisoformat(last)
        if ((end - start).days not in (6, 27, 89) or end >= today
                or (first, last) != (str(start), str(end))):
            raise ValueError("measurement-period")
        path, family = None, None
        if metric in RAKUTEN:
            if audience != "rakuten" or not (page in {"account", "site", "note"} or
                                              re.fullmatch(r"id-mapped/[a-z0-9-]+", page)):
                raise ValueError("unmapped-sales")
            if page.startswith("id-mapped/") and page[10:] not in titles:
                raise ValueError("unknown mapping")
        elif page.startswith("campaign/"):
            allowed = {"campaign/guide_" + k.replace("-", "_") for k in RELEASED
                       if "guide-" + k in titles and start >= RELEASED[k]}
            if (page not in allowed or audience not in ("unknown", "owner-excluded", "owner")
                    or metric != "noteSessions"):
                raise ValueError("invalid-campaign")
            family = "note-campaign"
        else:
            allowed = PROPERTY_METRICS if page == "property" else PATH_METRICS
            if audience not in ("unknown", "owner-excluded", "owner") or metric not in allowed:
                raise ValueError("scope")
            if page != "property":
                page, path, family = observed_page(page, titles)
        # Never reconstruct uniques by adding aliases, pages, audiences or overlapping periods.
        key = (page, audience, path or "", family)
        group = table.setdefault((first, last, key), {})
        v = integer(value) if value else None
        if metric in group and group[metric] != v:
            raise ValueError("duplicate metric")
        group[metric] = v
        if v is not None:
            periods.setdefault(key, set()).add((start, end))
    results = []
    for (first, last, key), values in sorted(table.items()):
        page, audience, path, family = key
        start, end = date.fromisoformat(first), date.fromisoformat(last)
        stamp = (start, end)
        length = 0
        while stamp in periods.get(key, ()) and (stamp[1] - stamp[0]).days == 6 and length < 8:
            length += 1
            stamp = stamp[0] - timedelta(days=7), stamp[1] - timedelta(days=7)
        total = values.get("gadget_navigation")
        parts = [values[name] for name in NAVIGATION if values.get(name) is not None]
        if total is not None and sum(parts) > total:
            raise ValueError("navigation-total")
        message = "流入内訳を確認"
        if not measured(values):
            message = "すべて空欄。観測週として数えない"
        elif audience == "rakuten":
            message = "注文と確定を別々に確認。クリックから収益は推定しない"
        elif audience == "owner":
            message = "運営確認を施策評価から除外"
        elif family == "note-campaign":
            message = "noteからリンク先への流入。記事の閲覧や広告成果とは別に確認"
        elif family == "legacy-path":
            message = "旧形式のパス。ホスト名と参照元を確認し、現行導線の成果と分ける"
        elif length < 4:
            message = "継続観測。28日・90日の値を週に分解しない"
        elif values.get("impressions") == 0:
            message = "登録・クロール・検索意図を確認"
        elif values.get("impressions") and values.get("searchClicks") == 0:
            message = "実際のクエリと見出しの一致を点検"
        elif audience == "owner-excluded" and values.get("views") and values.get("gadget_navigation") == 0:
            message = "計測実装と読後の移動先を点検"
        results.append({"start": first, "end": last, "page": page, "audience": audience, "metrics": values,
                        "observedPath": path or None, "pathFamily": family,
                        "consecutiveWeeks": length, "review": message})
    return results


def measured(values):
    return any(value is not None for value in values.values())


def week_scope(row):
    """One group belongs to one scope. A path is neither an order nor a unique visitor."""
    page = row["page"]
    if not measured(row["metrics"]):
        return "blank"
    if row["audience"] == "owner":
        return "owner"
    if row["audience"] == "rakuten":
        return "mapped" if page.startswith("id-mapped/") else "merchant-" + page
    if page == "property":
        return "property"
    if row["pathFamily"] == "note-campaign":
        return "campaign"
    if row["pathFamily"] == "legacy-path":
        return "legacy"
    if row["observedPath"] != ("/" if page == "index" else "/" + page):
        return "alias"
    if page.startswith("guide-") and row["start"] < str(RELEASED.get(page[6:], date.min)):
        return "unreleased"
    return row["audience"]


def coverage(rows, start, end):
    if (end - start).days != 6 or end.weekday() != 6:
        raise ValueError("coverage-week")
    groups = {}
    analytics = search = 0
    for row in rows:
        if (row["start"], row["end"]) != (str(start), str(end)):
            continue
        scope = week_scope(row)
        groups[scope] = groups.get(scope, 0) + 1
        if scope in ("unknown", "owner-excluded"):
            real = {key for key, value in row["metrics"].items() if value is not None}
            analytics += bool(real - {"impressions", "searchClicks"})
            search += bool(real & {"impressions", "searchClicks"})
    count = sum(groups.get(scope, 0) for scope in ("unknown", "owner-excluded"))
    return {"state": "matched" if count else "no_matching_rows", "rows": count, "groups": groups,
            "analyticsGroups": analytics, "searchGroups": search}


def article_week(rows, titles, start, end):
    """One exact week, no joins across aliases, audiences, campaign and merchant reports."""
    if (end - start).days != 6 or end.weekday() != 6:
        raise ValueError("article-week")
    week = [r for r in rows if (r["start"], r["end"]) == (str(start), str(end))
            and week_scope(r) in ("unknown", "owner-excluded", "mapped", "campaign")]

    def direct(page):
        return [r for r in week if (r["page"] == page and r["pathFamily"] == "root-path"
                                    and r["audience"] in ("unknown", "owner-excluded")) or
                (r["page"] == "id-mapped/" + page and r["audience"] == "rakuten")]

    guides, routes = {}, set()
    for key, day in RELEASED.items():
        slug = "guide-" + key
        if slug not in titles:
            continue
        campaign = "campaign/guide_" + key.replace("-", "_")
        active = start >= day
        paths = [p for p in TOPICS[key].routes if p in titles]
        observations = [r for r in direct(slug) if r["audience"] != "rakuten"] if active else []
        referrals = [r for r in week if r["page"] == campaign and
                     r["audience"] in ("unknown", "owner-excluded")] if active else []
        guides[slug] = {"firstDay": str(day), "routes": paths, "onPage": observations,
                        "status": ("before-first-week" if not active else
                                   "observed" if observations else "no-rows"),
                        "noteCampaign": referrals,
                        "merchant": [r for r in direct(slug) if r["audience"] == "rakuten"] if active else []}
        if active:
            routes.update(paths)
    return {"start": str(start), "end": str(end), "guides": guides,
            "destinations": {p: direct(p) for p in sorted(routes)},
            "scope": "本人除外の有無と経路を別に表示。遷移先の利用・広告クリックや成果を元記事に配分しない"}
