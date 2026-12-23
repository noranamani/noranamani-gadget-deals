"""Offline owner view. Never render raw queries, account identifiers, external links or feed text."""
from datetime import date, timedelta
from html import escape
from pathlib import Path
from tempfile import NamedTemporaryFile

from . import decisions, measure, workspace

HEADER = '<!doctype html>\n<!-- private-gadget-week-v1 -->\n'
MISSING = "未取得"
NAMES = {
    "site": "サイト全体", "index": "トップ", "product-selector": "商品選定",
    "guide-family-data": "通信費の解説", "guide-hub-display": "ハブの映像出力",
    "sim-optimizer": "通信費診断", "charger-planner": "充電器の出力計算",
    "category-usb-c-hub": "USB-Cハブ", "category-usb-charger": "充電器",
    "category-usb-c-cable": "USB-Cケーブル", "comparison-mobile-router-simfree": "通信の比較",
}
METRIC = {"search": "検索", "shop": "商品遷移", "orders": "発生注文"}
LABEL = {"matched": "対象週に実測あり", "missing": "未着", "invalid": "形式を確認",
         "different_week": "別の週", "no_matching_rows": "該当する実測なし"}
MEASURES = [("sessions", "セッション"), ("activeUsers", "アクティブユーザー"), ("views", "閲覧"),
            ("noteSessions", "note参照セッション"), ("impressions", "検索表示"), ("searchClicks", "検索クリック"),
            ("affiliate_click", "商品リンク"), ("rakuten_banner_click", "バナー"), ("sim_service_click", "回線広告")]
CSS = """
*{box-sizing:border-box}body{margin:0;background:#f3f6f5;color:#142d38;
font:16px/1.75 system-ui,'Yu Gothic UI',sans-serif;font-variant-numeric:tabular-nums;overflow-wrap:anywhere}
main{max-width:980px;margin:auto;padding:24px 18px 48px}h1,h2,h3,p{margin:.35em 0}
h1{font-size:clamp(1.5rem,4vw,2.1rem);line-height:1.4}h2{font-size:1.22rem}h3{font-size:1.07rem}
header{padding:8px 0}section,aside{padding:18px 22px;border-radius:14px;background:#fff;
margin:14px 0;border:1px solid #d9e5e1}aside{background:#103e43;color:#fff}aside strong{color:#a0f3d5}
small,.meta{color:#49606d;font-size:.91rem}strong,b{color:#036351}
table{border-collapse:collapse;width:100%;font-size:.96rem;margin:10px 0}th,td{text-align:right;
padding:.46rem .35rem;border-bottom:1px solid #dee7e5}th:first-child,td:first-child{text-align:left}
thead{background:#ecf5f1}tbody th{font-weight:500}li+li{margin-top:6px}ul{padding-left:1.15rem}
.half{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:14px}.half section{margin:0}.half section+section{margin-top:14px}
@media(max-width:740px){.half{display:block}.half section{margin:14px 0}main{padding:10px}
section,aside{padding:14px}th,td{padding:.45rem .18rem}table{font-size:.9rem}}
@media print{body{background:white}main{padding:0}section,aside{break-inside:avoid}aside,aside strong{color:#123}}
"""


def number(value):
    if value is None:
        return MISSING
    if type(value) is not int or value < 0:
        raise ValueError("expected-count")
    return f"{value:,}"


def name(key):
    return NAMES.get(key, key)


def table(head, rows):
    columns = "".join(f'<th scope="col">{escape(c)}</th>' for c in head)
    records = "".join('<tr><th scope="row">' + escape(r[0]) + '</th>'
                      + "".join("<td>" + escape(c) + "</td>" for c in r[1:]) + "</tr>" for r in rows)
    return f"<table><thead><tr>{columns}</tr></thead><tbody>{records}</tbody></table>"


def recommendation(decision):
    if decision["publishable"] is not False:
        raise ValueError("private-only")
    if decision.get("state") == "invalid":
        return "判定を停止", "入力または記録に不整合があります。比較結果の採用を保留してください。"
    item = decision["nextReview"]
    if item is None:
        return "現在の導線を維持", "新しい変更は保留。次の対象週で実測と欠測を確認します。"
    signal = {"expand_review": "別のページで試す候補", "rollback_review": "変更を戻すか要確認"}
    return (name(item["page"]) + " ｜ " + signal.get(item["signal"], item["signal"]), item["next"])


def site_panel(weeks, last, state):
    if state != "matched":
        return "<h2>サイト全体</h2><p>" + LABEL[state] + "。別の週で補いません。</p>"
    current, previous = [last - timedelta(weeks=i) for i in (0, 1)]
    by_end = {w["to"]: w for w in weeks}
    pair = [by_end.get(str(d), {}) for d in (current, previous)]
    rows = [[label, *(number(w.get("values", {}).get(k)) for w in pair)] for k, label in MEASURES]
    rows.append(["検索CTR", *("算出不可" if w.get("ctr") is None else f'{w["ctr"]:.2%}' for w in pair)])
    return ("<h2>サイト全体</h2>" + table(["終了日", *(d.strftime("%m/%d") for d in (current, previous))], rows)
            + "<small>検索表示が0件の週はCTRを計算しません。閲覧や操作には本人や監視を含む可能性があります。</small>")


def merchant_panel(rows, today):
    eligible = [r for r in rows if measure.week_scope(r) == "merchant-account"
                and date.fromisoformat(r["end"]).weekday() == 6
                and date.fromisoformat(r["start"]) + timedelta(days=6) == date.fromisoformat(r["end"])]
    head = "<h2>楽天口座全体</h2><p>サイトや商品に配分しません。注文と確定報酬は別の数字です。</p>"
    if not eligible:
        return head + "<p>週単位の実測がありません。</p>"
    recent = sorted(eligible, key=lambda r: r["end"], reverse=True)[:2]
    warning = ("<p><strong>口座記録が2週間以上前のため、最新の成果は未確認です。</strong></p>"
               if (today - date.fromisoformat(recent[0]["end"])).days >= 14 else "")
    metrics = [("rakutenClicks", "クリック"), ("orders", "発生注文"), ("confirmedYen", "確定額（円）")]
    return (head + warning + table(["週末", *(r["end"] for r in recent)],
                                   [[label, *(number(r["metrics"].get(key)) for r in recent)] for key, label in metrics])
            + "<small>実測のある直近の週を最大2件掲載。記録日はサイト集計と異なる場合があります。口座は自動取得の対象外です。</small>")


def delivery(view, rankings, end):
    pages = view["pages"]
    groups = pages.get("groups", {})
    out = ("<h2>対象週の受取状況</h2><p>ページ別の正規パス　" + LABEL[pages["state"]]
           + "　／　検索上位の語句　" + LABEL[view["search"]["state"]] + "</p>")
    if "groups" in pages:
        overview = [("本人除外の確認なし", "unknown"), ("本人を除外済み", "owner-excluded"),
                    ("旧パス", "legacy"), ("別表記", "alias"), ("公開前", "unreleased"),
                    ("note経由", "campaign"), ("本人の操作", "owner"), ("サイト集計", "property"),
                    ("口座全体", "merchant-account"), ("楽天の媒体", "merchant-site"),
                    ("楽天のnote", "merchant-note"), ("楽天の対応ID", "mapped"), ("全項目が空欄", "blank")]
        lines = [f"{text} {number(groups[key])}組" for text, key in overview if groups.get(key)]
        out += ("<p>正規パスの実測 " + number(pages["rows"]) + "組。うち閲覧などの解析項目 "
                + number(pages["analyticsGroups"]) + "組、検索項目 " + number(pages["searchGroups"])
                + "組。両方を含む場合は重複します。</p>" + ("<p>" + " ／ ".join(lines) + "</p>" if lines else ""))
    if view["feedback"].get("state") != "invalid" and view["search"]["state"] not in ("invalid", "missing"):
        out += "<p>検索上位のURL別に受け取った行　" + number(sum(key[0] == str(end) for key in rankings)) + "行</p>"
    return (out + "<small>組は期間・パス・対象者などが一致する集計の単位です。実測なしは訪問ゼロを意味しません。"
            "検索上位の行数から検索全体の回数は推定しません。</small>")


def effect_panel(decision):
    rows = decision.get("effects", [])
    if not rows:
        return ""
    segments = []
    for pair in sorted({(x["date"], x["checkOn"]) for x in rows}):
        items = [x for x in rows if (x["date"], x["checkOn"]) == pair]
        grouped = {}
        for item in items:
            key = (item["metric"], item["state"], sum(v is not None for v in item["weeklyPairs"]))
            grouped.setdefault(key, []).append(name(item["page"]))
        entries = [f'<li>{METRIC[k]} ｜ {escape("・".join(pages))}（実測 {have}/4週）<br>'
                   f'{escape(decisions.NEXT[state])}</li>' for (k, state, have), pages in grouped.items()]
        segments.append(f'<h3>{escape(pair[0])} の変更　判定予定 {escape(pair[1])}</h3><ul>{"".join(entries)}</ul>')
    return ('<section><h2>変更前後の比較</h2>' + "".join(segments)
            + '<small>変更週を除き前後2週ずつ。検索表示は各週100件以上、商品遷移は本人除外済みの閲覧50件以上、'
            '注文は対応IDのクリック30件以上が必要です。審査候補は効果の確定を意味しません。</small></section>')


def references(actions, today):
    # Only the fixed topic and dates. No copied notice text, source URLs or user input.
    due = {}
    for action in actions:
        for item in action["references"]:
            day = date.fromisoformat(item["reviewBefore"])
            if day <= today + timedelta(days=7) or not item["valid"]:
                label = "要再確認" if not item["valid"] else "この日より前に再確認"
                due.setdefault((day, label), set()).add(name(action["target"] or action["topic"]))
    if not due:
        return ""
    lines = [f"<li>{d}　{label} ｜ {escape('・'.join(sorted(due[d, label])))}</li>" for d, label in sorted(due)]
    return ("<section><h2>根拠資料の確認期限</h2><ul>" + "".join(lines)
            + "</ul><small>7日以内の期限と要確認の項目です。広告利用の承認期限とは別です。</small></section>")


def tools(info):
    if not info:
        return ""
    display = [[name(key), number(t["weeksObserved"]) + " / 4", number(t["events"])]
               for key, t in sorted(info.items())]
    return ("<h2>無料ツールの直近4週</h2>" + table(["用途", "実測週", "利用操作"], display)
            + "<small>4週そろった場合にだけ合計します。未取得を未使用と判断しません。</small>")


def render(view, weeks, rows, rankings):
    today = date.fromisoformat(view["dateJST"])
    start, end = (date.fromisoformat(view["search"][k]) for k in ("start", "end"))
    decision = view["decision"]
    target, action = recommendation(decision)
    next_report = end + timedelta(days=11)
    return HEADER + f"""<html lang="ja"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>ガジェットの集客と収益 ｜ 週ごとの判断</title><style>{CSS}</style></head>
<body><main><header><b>ガジェット　／　運営者用</b><h1>集客と収益の確認</h1>
<p class="meta">集計 {start} 〜 {end}　｜　作成 {today}（日本時間）</p></header>
<aside><strong>次に確認する1件</strong><h2>{escape(target)}</h2><p>{escape(action)}</p>
<p>次の対象週への切り替え　{next_report} 木曜 10時</p></aside>
{references(view["actions"], today)}
<div class="half"><section>{site_panel(weeks, end, view["weekly"]["state"])}</section>
<div><section>{merchant_panel(rows, today)}</section>
{("<section>" + tools(decision["tools"]) + "</section>") if decision.get("tools") else ""}</div></div>
{effect_panel(decision)}
<section>{delivery(view, rankings, end)}</section>
<p class="meta">端末内の保存済みデータから作成。未取得は空欄や対象外を含みます。
保存日と対象週を確認してください。この画面から公開や取り消しは行いません。</p></main></body></html>
"""


def save(root, html):
    """Caller holds workspace.locked. Never replace an unrelated file."""
    directory = workspace.checked(root / "reports")
    path = workspace.checked(directory / "weekly-review.html")
    if not html.startswith(HEADER) or directory.resolve() != directory:
        raise ValueError("summary-path")
    data = html.encode("utf-8")
    if len(data) > 1024 * 1024:
        raise ValueError("summary-size")

    def prior():
        if not workspace.checked(path).exists():
            return None
        if not path.is_file() or path.stat().st_nlink != 1 or path.stat().st_size > 1024 * 1024:
            raise ValueError("summary-target")
        original = path.read_bytes()
        if not original.startswith(HEADER.encode("ascii")):
            raise ValueError("summary-target")
        return original

    old = prior()
    if old == data:
        return
    with NamedTemporaryFile(dir=directory, delete=False) as stream:
        temp = Path(stream.name)
        stream.write(data)
    if temp.read_bytes() != data or prior() != old:
        raise ValueError("summary-changed")
    temp.replace(path)
