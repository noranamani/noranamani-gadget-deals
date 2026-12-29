"""Local editorial rounds. No task creation, submission, publishing, or production state."""
import csv
from datetime import date, datetime, time, timedelta
from io import StringIO
import json
import sys
import xml.etree.ElementTree as XML

from . import measure, prepress, signals, workspace
from .render import digest
from .review import valid_sources
from .sitecheck import audit
from .topics import RSS, TOPICS

ERRORS = (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError, IndexError,
          csv.Error, XML.ParseError)


def period(now):
    year, n, day = now.isocalendar()
    last = now.date() - timedelta(days=day)
    return f"{year}-W{n:02}", last - timedelta(days=6), last


def reporting_period(now):
    """Thursday's 10 JST report feeds the following Tuesday. Never move the draft clock."""
    week, first, last = period(now)
    if now.weekday() < 3 or (now.weekday() == 3 and now.hour < 10):
        first -= timedelta(days=7)
        last -= timedelta(days=7)
    return week, first, last


def check_phase(now, phase, site, limit):
    if now.tzinfo is None or now.utcoffset() != timedelta(hours=9) or time(6) <= now.time() < time(8):
        raise ValueError("price-priority")
    if phase == "daily":
        if site is not None or limit:
            raise ValueError("daily-options")
    elif phase != "weekly" or site is None or limit not in (0, 1, 2):
        raise ValueError("weekly-options")
    if site is not None:
        if sys.platform == "win32" and site.resolve().drive.upper() != "D:":
            raise ValueError("local-release-required")
        workspace.checked(site)


def daily_round(root, now, reader):
    # A lost response or full disk after the request must not cause a second download that day.
    def guarded(previous, *, source="trends"):
        if source not in {"trends", *signals.FEEDS}:
            raise ValueError("feed")
        marker = root / "observations" / f"{now.date()}-{source}.attempt"
        with workspace.checked(marker).open("x", encoding="ascii") as issued:
            issued.write("issued")
        return reader(previous, source=source)

    states = {}
    try:
        trend, _ = workspace.daily(root, now, guarded)
        stamp = datetime.fromisoformat(trend["observed"])
        if (trend["source"] != RSS or trend["status"] not in ("ok", "unchanged", "unavailable")
                or stamp.tzinfo is None or stamp > now or stamp.astimezone(signals.JST).date() != now.date()
                or not isinstance(trend["hits"], list)):
            raise ValueError("trend-cache")
        signals.recent_hits(trend, now)
        states["trends"] = trend["status"]
    except ERRORS:
        states["trends"] = "invalid"
    try:
        workspace.bulletins(root, now, guarded)
        states.update(workspace.bulletin_review(root, now)["feeds"])
    except ERRORS:
        states["bulletins"] = "invalid"
    return states


def checksum(body):
    return digest(json.dumps(body, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":")))


def completed(path, week, stage, producer):
    """Freeze each successful stage separately. Missing or invalid inputs leave it retryable."""
    if workspace.checked(path).exists():
        record = json.loads(workspace.read(path, 16 * 1024 * 1024))
        if (record["week"] != week or record["stage"] != stage
                or record["sha256"] != checksum([week, stage, record["payload"]])):
            raise ValueError("changed-result")
        return record["payload"], "kept"
    result = producer()
    workspace.save(path, {"week": week, "stage": stage, "payload": result,
                          "sha256": checksum([week, stage, result])})
    return result, "done"


def export(root, name):
    path = workspace.checked(root / "inputs" / (name + ".csv"))
    return StringIO(workspace.read(path, 8 * 1024 * 1024)) if path.exists() else None


def queries(root, start, last, today):
    data = export(root, "search")
    if data is None:
        return None, None
    # The scheduled form only accepts dated exports. A raw Queries.csv needs explicit dates in weekly.
    if next(csv.reader(data, strict=True), [])[:5] != ["実行ID", "サイト", "開始日", "終了日", "種類"]:
        raise ValueError("undated-queries")
    data.seek(0)
    current = signals.read_queries(data, start, last, today)
    data.seek(0)
    previous = signals.read_queries(data, start - timedelta(days=7), last - timedelta(days=7), today)
    return current, signals.compare_queries(current, previous)


def check_saved(root, saved, site, titles, today, *, archive=False):
    """Post-release audit only. Never change the draft validator or admit a second article."""
    blocked, matched = [], []
    cards = workspace.inputs(root)
    for key, directory in saved.items():
        slug = "guide-" + key
        try:
            compare = (workspace._audit_expired if archive and not valid_sources(TOPICS[key], today)
                       else workspace.verified_copy)
            copy = compare(directory, key, cards[key], {k: v for k, v in titles.items() if k != slug}, today)
            if slug not in titles:
                continue
            title = cards[key]["title"]
            reader, _ = prepress.proposal(key, copy, title)
            layout = prepress.layout_inputs(key, reader)
            body = prepress.once(layout["body"], "<h1>", '<h1 id="page-heading" tabindex="-1">')
            page = workspace.read(workspace.checked(site / (slug + ".html")))
            # The public renderer now directs the sole breadcrumb home to "/".
            # Allow that exact serialization only. No changes to supplied text,
            # tool paths, destination host, advertising, or the draft validator.
            crumb = '<nav class="breadcrumb" aria-label="パンくず"><a href="index.html">ホーム</a>'
            direct = prepress.once(body, crumb, crumb.replace('href="index.html"', 'href="/"'))
            if (titles[slug] != title + " | noranamani GADGET DEALS"
                    or page.count("<main") != 1 or page.count("</main>") != 1
                    or not any('<main class="main-content">' + allowed + '</main>' in page
                               for allowed in (body, direct))):
                raise ValueError("released-body")
            matched.append(key)
        except ERRORS:
            blocked.append(key)
    return sorted(matched), sorted(blocked)


def weekly_round(root, now, site, limit, run):
    week, start, last = reporting_period(now)
    today = now.date()
    state = {"measurementEnd": str(last)}
    prefix = root / "reports" / f"cycle-{week}"

    def process(stage, producer):
        if not run:
            return producer(), "ready"
        return completed(prefix.with_name(prefix.name + "-" + stage + ".json"), week, stage, producer)

    def site_totals():
        stream = export(root, "weekly")
        if stream is None:
            raise FileNotFoundError()
        result = measure.weekly(stream, today)
        if result["weeks"][0]["to"] != str(last):
            state["weeklyReason"] = "different-week"
            raise ValueError("wrong-week")
        if not measure.measured(result["weeks"][0]["values"]):
            state["weeklyReason"] = "no-observations"
            raise ValueError("empty-week")
        return result

    # A site audit, source or drafting problem must not discard a valid aggregate export.
    try:
        saved_week, state["weekly"] = process("weekly", site_totals)
        if saved_week["weeks"][0]["to"] != str(last):
            state.update(weekly="invalid", weeklyReason="different-week")
        elif not measure.measured(saved_week["weeks"][0]["values"]):
            state.update(weekly="no-rows", weeklyReason="no-observations")
    except FileNotFoundError:
        state["weekly"] = "missing"
    except ERRORS:
        state["weekly"] = "no-rows" if state.get("weeklyReason") == "no-observations" else "invalid"
    try:
        titles = audit(site)["titles"]
        state["site"] = "ok"
    except ERRORS:
        return {**state, "site": "invalid", "pages": "blocked", "topics": "blocked", "proof": "blocked"}

    pending = []

    def page_totals():
        stream = export(root, "pages")
        if stream is None:
            raise FileNotFoundError()
        rows = measure.page_rows(stream, titles, today)
        scope = measure.coverage(rows, start, last)
        if not scope["rows"]:
            pending.extend(rows)
            state["pagesReason"] = "no-page-observations" if scope["groups"] else "no-current-period"
            raise ValueError("old-measurement")
        return rows

    try:
        rows, state["pages"] = process("pages", page_totals)
        if not measure.coverage(rows, start, last)["rows"]:
            # Never rewrite an old sealed receipt or report its other scopes as this week's paths.
            state.update(pages="no-rows", pagesReason="no-page-observations")
    except FileNotFoundError:
        state["pages"] = "missing"
    except ERRORS:
        # The first journey export is 14–20 Dec. Earlier multi-week totals do not fill that gap.
        if not state.get("pagesReason"):
            state["pages"] = "invalid"
        elif start < date(2026, 12, 14):
            state["pages"] = "baseline"
        elif state["weekly"] in ("ready", "done", "kept"):
            state["pages"] = "no-rows"
        else:
            state["pages"] = "invalid"
    if any("guide-" + k in titles for k in measure.RELEASED):
        try:
            articles = measure.article_week(rows if state["pages"] in ("ready", "done", "kept") else pending,
                                            titles, start, last)
            state["articleWeeksObserved"] = sum(g["status"] == "observed" for g in articles["guides"].values())
            if run:
                workspace.save(prefix.with_name(prefix.name + "-articles.json"), articles)
            state["articles"] = ("baseline" if all(v["status"] == "before-first-week"
                                                   for v in articles["guides"].values()) else
                                 "review" if state["articleWeeksObserved"] < len(articles["guides"]) else "observed")
        except ERRORS:
            state["articles"] = "invalid"
    try:
        saved = workspace.inventory(root)
        matched, blocked = check_saved(root, saved, site, titles, today)
        # A stale source still blocks editorial use. Compare its original files,
        # review manifest and released HTML separately, without backdating today.
        archived, invalid = check_saved(root, {k: saved[k] for k in blocked}, site, titles, today,
                                        archive=True) if blocked else ([], [])
        state["archiveMatches"] = len(archived)
        state["invalidArchives"] = len(invalid)
        state["releasedMatches"] = len(matched) + len(archived)
        state["proof"] = "review" if blocked else "ok"
        state["reviewsDue"] = len(blocked)
        state["referencesDue"] = sum(not valid_sources(TOPICS[key], today)
                                     for key in workspace.inputs(root))
    except ERRORS:
        state["proof"] = "invalid"
    if state["proof"] == "invalid":
        return {**state, "topics": "blocked"}

    def candidates():
        current, delta = queries(root, start, last, today)
        # A crash after an atomic draft rename but before the weekly receipt must not
        # turn a one-topic budget into two. Count manual and interrupted drafts too.
        used = sum(folder.parent.name == week + "-review" for folder in saved.values())
        remaining = max(0, limit - used) if run else 0
        report, made = workspace.plan(root, now, titles, current, delta, remaining, persist=False)
        return {"limit": limit, "report": report, "made": made}

    try:
        payload, state["topics"] = process("topics", candidates)
        report = payload["report"]
        if report["week"] != week or report["publishable"] is not False:
            raise ValueError("weekly-result")
        state["made"] = len(payload["made"]) if state["topics"] == "done" else 0
        state["reviews"] = len(report["reviews"])
        state["search"] = ("not-supplied" if report["search"] is None else
                           "ok" if report["search"]["rows"] else "no-rows")
        state["trendDays"] = len(report["pastSevenDays"]["observedDays"])
        state["officialFeeds"] = sum(v in ("ok", "unchanged") for v in report["bulletins"]["feeds"].values())
        if state["topics"] == "kept" and (payload["limit"] != limit
                                         or not set(report["reviews"]) <= saved.keys()):
            state["topics"] = "review"
    except ERRORS:
        state["topics"] = "invalid"
    return state


def classify(stage):
    """Keep a genuine partial result visible even if there is also a review hold."""
    hold = (stage.get("referencesDue", 0) > 0 or stage.get("proof") == "review"
            or stage.get("articles") == "review" or stage.get("topics") == "review")
    if (stage.get("invalidArchives", 0) or stage.get("topics") == "review"
            or any(v in ("invalid", "blocked") for v in stage.values())):
        technical = "invalid"
    elif (any(v in ("missing", "unavailable", "not-run") for v in stage.values())
          or stage.get("weekly") == "no-rows" or stage.get("trendDays") == 0
          or stage.get("officialFeeds", len(signals.FEEDS)) < len(signals.FEEDS)):
        technical = "partial"
    else:
        technical = "complete"
    return technical, "held" if hold else "clear"


def cycle(root, now, phase, site=None, limit=0, run=False, reader=signals.fetch):
    check_phase(now, phase, site, limit)
    if phase == "daily":
        stage = daily_round(root, now, reader) if run else {"feedsPlanned": len(signals.FEEDS) + 1}
        period_id = str(now.date())
    else:
        stage = weekly_round(root, now, site, limit, run)
        period_id = period(now)[0]
    technical, editorial = classify(stage)
    summary = {"period": period_id, "phase": phase, "mode": "run" if run else "check",
               "technical": technical, "editorial": editorial,
               "status": "ok" if technical == "complete" else "review", "stages": stage, "published": 0}
    if run:
        workspace.save(root / "reports" / f"cycle-{period_id}-{phase}-status.json", summary)
    return summary
