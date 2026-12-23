"""Private, read-only decision support. No article, ad or network writes."""
from datetime import date, timedelta
import math

from . import feedback, measure

WEEK = timedelta(days=7)
TOOLS = {"product-selector": "product_selector_used", "sim-optimizer": "sim_tool_used",
         "charger-planner": "charger_planner_used"}
EVIDENCE = {"search": ("impressions", "searchClicks", feedback.EXPOSURE),
            "shop": ("views", "affiliate_click", feedback.VIEWS),
            "orders": ("rakutenClicks", "orders", feedback.RAKUTEN_CLICKS)}
NEXT = {
    "missing": "欠測・対象外。取得状態と母数を先に照合",
    "cooldown": "移行週を除き、完全な2週分を待つ",
    "small": "母数不足。導線を固定して観測を続ける",
    "mixed": "変化が一貫しないため内容を維持",
    "expand_review": "別の1ページで試す候補。費用・根拠・承認を再確認",
    "rollback_review": "悪化の疑い。流入構成と在庫を確認し、該当変更だけの取消しを審査",
    "overlap": "同じページの別の変更が評価期間に重なるため判定を保留",
    "new_page": "公開前の比較週があるため、変更前後の判定は行わない",
    "archived": "直近8週の判定対象外。保存済みの当時の判定を参照",
}


def interval(clicks, impressions):
    # Descriptive screening only. Repeated users and changes in ranking may bias it.
    z = 1.96
    rate = clicks / impressions
    mid = rate + z*z / (2*impressions)
    margin = z * math.sqrt((rate*(1-rate)+z*z/(4*impressions))/impressions)
    return ((mid-margin)/(1+z*z/impressions), (mid+margin)/(1+z*z/impressions))


def observations(last, titles, rows, search):
    """A page, a week and one source per row. Keep click events distinct from people."""
    result = {}
    for (end, slug), (views, clicks, _) in search.items():
        if slug in titles:
            result[(end, slug, "search")] = (views, clicks)
    for row in rows:
        d = date.fromisoformat(row["end"])
        if (d.weekday() != 6 or d > last or row["start"] != str(d - timedelta(days=6))):
            continue
        page, m = row["page"], row["metrics"]
        if row["audience"] == "rakuten" and page.startswith("id-mapped/"):
            page, kind = page[10:], "orders"
        elif row["pathFamily"] == "root-path" and row["observedPath"] == ("/" if page == "index" else "/" + page):
            kind = {"owner-excluded": "shop", "unknown": "search"}.get(row["audience"])
        else:
            continue
        if page not in titles or not kind:
            continue
        a, b, _ = EVIDENCE[kind]
        values = m.get(a), m.get(b)
        if None in values:
            continue
        key = row["end"], page, kind
        if (kind == "search" and values[1] > values[0]) or result.get(key, values) != values:
            raise ValueError("metric-disagreement")
        result[key] = values
    return result


def evaluate(last, changes, titles, samples, today):
    """Use two complete weeks on either side. Exclude the entire rollout week."""
    if (type(changes) is not list or len(changes) > 80 or last.weekday() != 6 or last >= today):
        raise ValueError("change-list")
    events = []
    for item in changes:
        if (type(item) is not dict or set(item) != {"date", "page", "metric"} or
                not all(type(v) is str for v in item.values()) or
                item["page"] not in titles or item["metric"] not in EVIDENCE):
            raise ValueError("change-row")
        start = date.fromisoformat(item["date"])
        if str(start) != item["date"] or start > today:
            raise ValueError("change-date")
        events.append((start, item["page"], item["metric"]))
    if len(events) != len(set(events)):
        raise ValueError("duplicate-change")

    decisions = []
    for start, slug, kind in sorted(events, reverse=True):
        sunday = start + timedelta(days=6-start.weekday())
        ends = [sunday + k*WEEK for k in (-2, -1, 1, 2)]
        values = [samples.get((str(end), slug, kind)) for end in ends]
        data = {"date": str(start), "page": slug, "metric": kind,
                "ends": [str(v) for v in ends], "checkOn": str(ends[-1] + timedelta(days=4)),
                "weeklyPairs": values, "state": "missing"}
        first = ends[0] - timedelta(days=6)
        released = measure.RELEASED.get(slug.removeprefix("guide-")) if slug.startswith("guide-") else None
        if ends[0] < last - 7*WEEK:
            data["state"] = "archived"
        elif released and first < released:
            data["state"] = "new_page"
        elif any(page == slug and day != start and first <= day <= ends[-1] for day, page, _ in events):
            data["state"] = "overlap"
        elif last < ends[-1]:
            data["state"] = "cooldown"
        elif None not in values:
            data["state"] = screen(values, kind)
        data["next"] = NEXT[data["state"]]
        decisions.append(data)
    return decisions


def screen(values, kind):
    if any(min(n, c) < 0 or (kind == "search" and c > n) for n, c in values):
        raise ValueError("counts")
    if any(n < EVIDENCE[kind][2] for n, _ in values):
        return "small"
    pre, post = [[c/n for n, c in block] for block in (values[:2], values[2:])]
    direction = "expand_review" if min(post) > max(pre) else (
        "rollback_review" if max(post) < min(pre) else "mixed")
    if direction == "mixed":
        return direction
    if kind == "search":
        left, right = [interval(sum(c for _, c in block), sum(n for n, _ in block))
                       for block in (values[:2], values[2:])]
        return direction if left[1] < right[0] or right[1] < left[0] else "mixed"
    # Events per view / orders per click are intensities, not binomial trials.
    # No revenue or confidence interval is inferred. Demand sustained separation.
    high, low = (post, pre) if direction == "expand_review" else (pre, post)
    return direction if min(high) >= 2*max(low) and min(high)-max(low) >= .02 else "mixed"


def plan(last, titles, rows, weeks, search, checks, changes, today):
    if checks.get("through") != str(last):
        raise ValueError("different-report")
    samples = observations(last, titles, rows, search)
    effects = evaluate(last, changes, titles, samples, today)
    recent = {w["to"]: w["values"] for w in weeks}
    if len(recent) != len(weeks):
        raise ValueError("duplicate-week")
    current = recent.get(str(last), {})
    if (current.get("impressions") is not None and current.get("searchClicks") is not None
            and current["impressions"] < current["searchClicks"]):
        raise ValueError("search-total")
    queue = []
    def flag(rank, page, why, next_step):
        queue.append({"priority": rank, "page": page, "signal": why, "next": next_step})
    for item in checks["priorities"]:
        flag(item["priority"] * 10, item["target"], item["reason"], item["expected"])
    for e in effects:
        if e["state"] in ("rollback_review", "expand_review"):
            flag(15 if e["state"] == "rollback_review" else 40, e["page"], e["state"], e["next"])
    if current.get("impressions") == 0:
        flag(18, "site", "Google検索表示0", "検索登録・重点URLの検出とクロール状況を確認。タイトル変更は保留")
    if current.get("impressions") is None:
        flag(17, "site", "検索実績未着", "実行履歴と対象週を確認。欠測を0にしない")
    month = [str(last-i*WEEK) for i in range(4)]
    tools = {}
    for slug, metric in TOOLS.items():
        counts = [recent.get(end, {}).get(metric) for end in month]
        weeks_with_data = sum(v is not None for v in counts)
        tools[slug] = {"weeksObserved": weeks_with_data, "events": sum(counts) if weeks_with_data == 4 else None}
        if tools[slug]["events"] == 0:
            flag(35, slug, "4週とも利用イベント実測0", "入口の閲覧と計測を先に確認。削除はしない")
    for (end, slug, kind), (n, c) in samples.items():
        if end != str(last):
            continue
        if kind == "orders" and c > 0:
            flag(25, slug, "対応済み楽天成果あり", "確定・取消を確認してから同用途での比較を検討")
        if kind == "search" and n >= feedback.EXPOSURE:
            prior = search.get((str(last-WEEK), slug))
            current_search = search.get((end, slug))
            if (prior and current_search and prior[0] >= feedback.EXPOSURE and prior[2] is not None
                    and current_search[2] is not None and prior[2]-current_search[2] >= 3):
                flag(38, slug, "平均順位が3位以上上昇", "検索語の構成と遷移先を観察。上昇中の見出しは維持")
    queue.sort(key=lambda a: (a["priority"], a["page"], a["signal"]))
    # Do not initiate a second change during the observation window.
    held = {e["page"] for e in effects if e["ends"][-1] > str(last)}
    eligible = [a for a in queue if a["priority"] <= 18 or a["page"] not in held]
    return {"through": str(last), "publishable": False, "effects": effects,
            "tools": tools, "nextReview": eligible[0] if eligible else None,
            "backlog": queue, "hold": sorted(held), "nextReport": str(last+timedelta(days=11)),
            "scope": "実測した期間・経路別の要確認候補。ツール計測は本人を含み得る。因果関係や売上は推定しない。自動公開・取消なし。"}
