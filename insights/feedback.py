"""Rank private checks from observed, comparable weeks. No publish or purchase predictions."""
import csv
from datetime import date, timedelta
from math import isfinite

from . import measure
from .topics import SITE

EXPOSURE = 100
VIEWS = 50
RAKUTEN_CLICKS = 30


def positions(stream, titles, last, *, weeks=2):
    if stream is None:
        return {}
    allowed = {SITE + "/" + ("" if k == "index" else k): k for k in titles}
    if type(weeks) is not int or not 1 <= weeks <= 8:
        raise ValueError("report-window")
    periods = {str(d): str(d - timedelta(days=6))
               for d in (last - timedelta(weeks=i) for i in range(weeks))}
    seen = {}
    reader = csv.reader(stream, strict=True)
    if next(reader, [])[:5] != ["実行ID", "サイト", "開始日", "終了日", "種類"]:
        raise ValueError("report-schema")
    for row in reader:
        if len(row) < 5 or row[1] != "ガジェット" or row[4] != "page" or row[3] not in periods:
            continue
        if len(row) != 11 or row[2] != periods[row[3]] or row[6] not in allowed:
            raise ValueError("report-path")
        key = (row[3], allowed[row[6]])
        clicks, views = int(row[7]), int(row[8])
        rank = float(row[10]) if row[10] else None
        if (key in seen or not 0 <= clicks <= views or bool(views) != (rank is not None)
                or rank is not None and (not isfinite(rank) or rank < 1)):
            raise ValueError("report-positions")
        seen[key] = (views, clicks, rank)
    return seen


def review(last, titles, pages, observed, actions):
    """Fixed triage thresholds, not benchmarks. No sums over GA aliases or across merchants."""
    prior = last - timedelta(days=7)
    items, evidence, notes = [], {}, []
    active = {slug for slug in titles if slug not in {"privacy", "about", "contact"}}
    first = last - timedelta(days=6)
    for topic, released in measure.RELEASED.items():
        if first < released:
            active.discard("guide-" + topic)

    def flag(priority, key, name, why, goal, **stats):
        items.append(dict(priority=priority, target=key, check=name, reason=why, expected=goal, values=stats))

    for a in actions:
        key = a["target"] or a["topic"]
        if a["action"] == "safety_or_source_review":
            flag(1, key, "source", "資料期限または安全上の確認事項あり", "誤案内を避けて根拠を再確認",
                 due=len(a["due"]))
        elif (a["problemImpressions"] or 0) >= 10 and (a["impressionDelta"] or 0) >= 5:
            flag(3, key, "refresh" if a["target"] else "unmet",
                 "同じ悩みを含む検索の表示が前週から増加", "重複を避けて既存の回答や不足テーマを確認",
                 impressions=a["problemImpressions"], delta=a["impressionDelta"])
        elif a["problemDays"] >= 2 and not a["target"]:
            flag(4, key, "lead", "異なる日に関連語を観測。需要は未確定", "公開前に検索意図・資料を照合",
                 days=a["problemDays"])

    # Prefer exact Search Console URL rows. Never infer page/query pairs from separate top lists.
    by_page = {}
    for r in pages:
        if (r["start"], r["end"]) != (str(first), str(last)):
            continue
        if r["audience"] == "rakuten":
            if not r["page"].startswith("id-mapped/"):
                continue
            page, m = r["page"][10:], r["metrics"]
            if page in active and (m.get("rakutenClicks") or 0) >= RAKUTEN_CLICKS and m.get("orders") == 0:
                flag(2, page, "merchant", "楽天で対応を確認したIDのクリックに対し発生注文なし",
                     "集計遅延を確かめ、在庫・用途と商品選定を見直す", clicks=m["rakutenClicks"], orders=0)
            continue
        page = r["page"]
        canonical = "/" if page == "index" else "/" + page
        if (page not in active or r["pathFamily"] != "root-path" or r["observedPath"] != canonical
                or r["audience"] not in {"unknown", "owner-excluded"}):
            continue
        m = r["metrics"]
        if r["audience"] == "unknown" and None not in (m.get("impressions"), m.get("searchClicks")):
            by_page[page] = m["impressions"], m["searchClicks"], None
        if (m.get("views") or 0) >= VIEWS:
            if r["audience"] != "owner-excluded":
                notes.append("本人除外を確認できない閲覧は遷移評価を保留")
            elif m.get("affiliate_click") == 0:
                flag(3, page, "purchase", "本人除外の閲覧に対して商品クリック実測0",
                     "商品との関連性と計測を確認", views=m["views"])
            elif (m.get("gadget_navigation") == 0 or all(m.get(n) == 0 for n in measure.NAVIGATION)):
                flag(3, page, "route", "本人除外の閲覧に対してページ内遷移実測0",
                     "関連記事・比較への移動を確認", views=m["views"])

    for page in sorted(active):
        current = observed.get((str(last), page), by_page.get(page))
        previous = observed.get((str(prior), page))
        if not current:
            continue
        impressions, clicks, rank = current
        if not 0 <= clicks <= impressions:
            raise ValueError("search-counts")
        evidence[page] = "sample" if impressions >= EXPOSURE else "insufficient"
        if impressions < EXPOSURE:
            continue
        if clicks * 100 < impressions:
            flag(3, page, "ctr", "検索表示100回以上でCTRが1%未満", "順位を考慮し検索意図・見出しを確認",
                 impressions=impressions, clicks=clicks, position=rank)
        if previous and rank is not None and previous[0] >= EXPOSURE and rank - previous[2] >= 3:
            flag(2, page, "position", "同一URLの平均掲載順位が前週比3位以上低下",
                 "検索語の構成と内容の鮮度を確認", previous=previous[2], current=rank)
    if not any(v == "sample" for v in evidence.values()):
        notes.append("検索データ不足。掲載可否、サイトマップの読込、実登録を分けて確認")
    items.sort(key=lambda r: (r["priority"], r["target"], r["check"]))
    return {"through": str(last), "nextEvaluation": str(last + timedelta(days=11)),
            "publishable": False, "priorities": items, "searchEvidence": evidence,
            "limitations": sorted(set(notes)) + ["イベント未検出は0と異なる。成果は楽天の対応IDと確定額で別に確認"]}


def compare(previous, current):
    """Track a persistent issue without assuming the operator edited that page."""
    if not previous or date.fromisoformat(previous["through"]) + timedelta(days=7) != date.fromisoformat(current["through"]):
        return
    index = {(r["target"], r["check"]) for r in previous["priorities"]}
    for item in current["priorities"]:
        if (item["target"], item["check"]) in index:
            item["alsoLastWeek"] = True
