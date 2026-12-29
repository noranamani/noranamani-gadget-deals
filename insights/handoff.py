"""Frozen owner-only weekly handoff. The unattended path accepts JSON, never code or spreadsheets."""
import csv
from datetime import date, datetime, timedelta
from hashlib import sha256
from io import BytesIO, StringIO
import json
import os
from pathlib import Path
import re
from tempfile import mkdtemp
from unicodedata import normalize
from zipfile import ZipFile

HISTORY, WEEKLY, QUERIES, ROUTES = "実行履歴", "週次比較", "検索上位", "導線比較"
HEAD = {
    HISTORY: "実行ID,開始時刻(JST),対象期間開始,対象期間終了,正常,行なし,失敗,状態".split(","),
    WEEKLY: "実行ID,サイト,対象開始,対象終了,比較開始,比較終了,指標,単位,今回,前回,差,増減率,状態".split(","),
    QUERIES: "実行ID,サイト,開始日,終了日,種類,順位,検索語句 / ページ,クリック,表示,CTR,平均順位".split(","),
    ROUTES: "実行ID,サイト,対象開始,対象終了,比較開始,比較終了,対象,指標,今回,前回,差,今回の状態,前回の状態,対象キー,指標キー".split(","),
}
OUTPUT = {"weekly": HEAD[WEEKLY][1:], "search": HEAD[QUERIES],
          "pages": "start,end,page,audience,metric,value".split(",")}
LIMIT = 8 * 1024 * 1024
GADGET = "ガジェット"


class Stop(ValueError):
    pass


def need(ok, code):
    if not ok:
        raise Stop(code)


def cell(value):
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.isoformat(sep=" ") if value.time() != datetime.min.time() else str(value.date())
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    need(type(value) in (date, str, int, float), "invalid-cell")
    return str(value)


def xlsx(data):
    # Only the unedited download of the owner's own sheet. Never follow workbook links.
    from openpyxl import load_workbook
    with ZipFile(BytesIO(data)) as archive:
        items = archive.infolist()
        need(len(items) <= 256 and sum(i.file_size for i in items) <= 4 * LIMIT, "archive-size")
        for item in items:
            name = item.filename.lower()
            need(not name.endswith(".bin") and not name.startswith(("xl/externallinks/", "xl/embeddings/")),
                 "workbook-content")
            xml = archive.read(item).replace(b"\x00", b"").upper()
            need(b"<!DOCTYPE" not in xml and b"<!ENTITY" not in xml, "xml-declaration")
    book = load_workbook(BytesIO(data), read_only=True, keep_links=False, data_only=False)
    tabs = {}
    try:
        for name in HEAD:
            if name not in book.sheetnames:
                continue
            sheet = book[name]
            sheet.reset_dimensions()
            rows = tabs[name] = []
            for row in sheet.iter_rows():
                need(len(rows) < 25000 and len(row) <= 64, "worksheet-size")
                need(all(c.data_type not in ("f", "e") for c in row), "formula-or-error")
                rows.append([c.value for c in row])
    finally:
        book.close()
    return tabs


def table(tabs, name):
    rows = tabs.get(name)
    header = HEAD[name]
    need(isinstance(rows, list) and 1 <= len(rows) <= 25000, "missing-sheet")
    width = len(header)
    for n, row in enumerate(rows):
        need(isinstance(row, list) and len(row) <= 64, "invalid-row")
        values = [cell(v) for v in row]
        need(not any(values[width:]), "unexpected-columns")
        values = (values + [""] * width)[:width]
        if not n:
            need(values == header, "unexpected-header")
        elif any(values):
            yield values


def count(value):
    need(re.fullmatch("[0-9]{1,12}", value), "bad-count")
    return str(int(value))


def extract(tabs, now):
    from insights import measure, routine
    _, first, last = routine.reporting_period(now)
    dates = list(map(str, (first, last, first - timedelta(days=7), last - timedelta(days=7))))
    matches = [r for r in table(tabs, HISTORY) if r[2:4] == dates[:2]]
    need(matches, "week-not-arrived")
    need(len(matches) == 1, "ambiguous-week")
    record = matches[0]
    run = record[0]
    stamp = datetime.fromisoformat(record[1])
    need(re.fullmatch(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}", run)
         and stamp.tzinfo is None and last < stamp.date() and stamp <= now.replace(tzinfo=None), "run-identity")
    need(int(count(record[4])) + int(count(record[5])) == 30 and record[6] == "0"
         and record[7].startswith("取得成功"), "failed-week")

    def selected(name):
        return [r for r in table(tabs, name) if r[:2] == [run, GADGET]]

    result = {key: [] for key in OUTPUT}
    totals = selected(WEEKLY)
    expected = set(measure.METRICS) | {"検索CTR", "平均掲載順位"}
    need(len(totals) == len(expected) and {r[6] for r in totals} == expected, "weekly-metrics")
    for r in totals:
        need(r[2:6] == dates, "wrong-week")
        if r[6] not in measure.METRICS:  # CTR and rank stay in the source sheet.
            continue
        need(r[7] == "件", "wrong-unit")
        a, b = (count(v) if v else "" for v in r[8:10])
        if a and b:
            status = "比較可能" if b != "0" else "前回0・増減率なし"
        else:
            status = "今回:" + ("正常" if a else "行なし") + " / 前回:" + ("正常" if b else "行なし")
        need(r[12] == status, "weekly-status")
        diff = str(int(a) - int(b)) if a and b else ""
        result["weekly"].append([GADGET, *dates, r[6], "件", a, b, diff, "", status])

    query_count = 0
    for r in selected(QUERIES):
        need(r[4] in ("search_queries", "search_pages"), "unknown-dimension")
        if r[4] == "search_pages":
            continue
        label = r[6].removeprefix("'")
        safe = normalize("NFKC", label).strip()
        need(r[2:4] == dates[:2] and 0 < len(safe) <= 1000 and safe[0] not in "=+-@"
             and not re.search(r"[\x00-\x1f\x7f]", label), "query-input")
        rank, clicks, views = map(count, (r[5], r[7], r[8]))
        query_count += 1
        need(int(rank) == query_count <= 10 and int(clicks) <= int(views), "query-order")
        result["search"].append([run, GADGET, *dates[:2], "query", rank, label, clicks, views, "", ""])


    # Precisely match #97. No all-site click totals, guessed ownership or inferred sales.
    guides = {"/guide-" + key for key in measure.RELEASED}
    other = {"/sim-optimizer", "/comparison-mobile-router-simfree", "/category-usb-c-hub",
             "/product-selector", "/charger-planner"}
    pairs = {(p, "views") for p in guides | other} | {("property", "organicSessions")}
    pairs.update((p, key) for p in guides | {"property"} for key in measure.NAVIGATION)
    pairs.update((p, key) for p in guides for key in ("impressions", "searchClicks"))
    pairs.update(("campaign/guide_" + k.replace("-", "_"), "noteSessions") for k in measure.RELEASED)
    for r in selected(ROUTES):
        page, metric = pair = tuple(r[13:15])
        need(r[2:6] == dates and pair in pairs, "route-key")
        pairs.remove(pair)
        state = r[11]
        if page in guides or page.startswith("campaign/"):
            if first < min(measure.RELEASED.values()):
                need(state == "公開前" and not r[8], "before-publication")
                continue
        if page == "property" and metric in measure.NAVIGATION and first < date(2026, 12, 18):
            need(state in ("定義週・実測", "定義週・行なし", "定義前"), "partial-period")
            continue
        if state == "実測":
            result["pages"].append([*dates[:2], page, "unknown", metric, count(r[8])])
        else:
            need(state == "行なし" and not r[8], "route-unavailable")
    need(not pairs, "incomplete-routes")
    return result


def append(original, key, rows):
    records = list(csv.reader(StringIO(original.decode("utf-8-sig")), strict=True))
    need(records and records[0] == OUTPUT[key], "input-header")
    index = {}
    for row in records[1:]:
        need(len(row) == len(records[0]), "input-width")
        if key == "search" and row[1] != GADGET:
            continue
        where = tuple(row[1:6] if key == "search" else row[:6] if key == "weekly" else row[:5])
        need(where not in index, "duplicate-key")
        index[where] = row
    stream = StringIO(newline="")
    writer = csv.writer(stream, quoting=csv.QUOTE_ALL)
    for row in rows:
        where = tuple(row[1:6] if key == "search" else row[:6] if key == "weekly" else row[:5])
        if where in index:
            old = index[where]
            need((old[:9] == row[:9] if key == "weekly" else old == row), "changed-value")
        else:
            writer.writerow(row)
            index[where] = row
    extra = stream.getvalue().encode("utf-8")
    return original + (b"\r\n" if extra and not original.endswith(b"\n") else b"") + extra


def prepare(inputs, tabs, now, titles):
    from insights import measure, routine, signals
    incoming = extract(tabs, now)
    _, start, end = routine.reporting_period(now)
    query_count = len(incoming["search"])
    incoming["search"].extend(page_positions(tabs, start, end, titles))
    proposed = {key: append(inputs[key], key, incoming[key]) for key in OUTPUT}
    need(all(len(v) <= LIMIT for v in proposed.values()), "capacity")

    def stream(key):
        return StringIO(proposed[key].decode("utf-8-sig"))

    today = now.date()
    latest = measure.weekly(stream("weekly"), today)["weeks"][0]
    need(latest["to"] == str(end), "wrong-week")
    observed = measure.page_rows(stream("pages"), titles, today)
    articles = measure.article_week(observed, titles, start, end)["guides"]
    queries = signals.read_queries(stream("search"), start, end, today)
    need(queries["rows"] == query_count, "inconsistent-search")
    return proposed, {"through": str(end), "search": queries["rows"], "observations": len(incoming["pages"]),
                      "guides": sum(v["status"] == "observed" for v in articles.values())}


PENDING = ".pending-week-v1.json"


def reconcile_inputs(root):
    """Under the kernel lock, verify all files before rolling back a partial replacement."""
    from . import workspace
    marker = workspace.checked(root / PENDING)
    if not marker.exists():
        return
    record = json.loads(local_bytes(marker, 4096))
    need(set(record) == {"backup", "hashes"} and re.fullmatch(r"before-week-[a-zA-Z0-9_-]{6,40}",
         record["backup"]), "pending-source")
    folder = workspace.checked(root / record["backup"])
    need(folder.resolve() == folder and folder.is_dir(), "pending-folder")
    pairs = record["hashes"]
    need(type(pairs) is dict and set(pairs) == set(OUTPUT), "pending-scope")
    changed = []
    for key in OUTPUT:
        before, after = pairs[key]
        current = root / "inputs" / (key + ".csv")
        digest = sha256(local_bytes(current, LIMIT)).hexdigest()
        need(digest in (before, after), "external-edit")
        if before != after:
            old = local_bytes(folder / (key + ".csv"), LIMIT)
            need(sha256(old).hexdigest() == before, "invalid-backup")
            changed.append((current, old, digest, after))
    if not all(actual == after for _, _, actual, after in changed):
        # No new round can use a mixture of two weeks. Only undo exact,
        # previously recorded replacements. The next intake can then re-apply.
        for path, old, actual, after in changed:
            if actual == after:
                from tempfile import NamedTemporaryFile
                with NamedTemporaryFile("wb", dir=folder, delete=False) as fp:
                    fp.write(old)
                    fp.flush()
                    os.fsync(fp.fileno())
                need(sha256(local_bytes(path, LIMIT)).hexdigest() == after, "external-edit")
                os.replace(fp.name, path)
                need(local_bytes(path, LIMIT) == old, "restore")
    marker.unlink()


def replace_inputs(root, original, proposed):
    # Caller holds the private workspace lock. Keep a separate backup for each change.
    targets = [key for key in OUTPUT if original[key] != proposed[key]]
    if not targets:
        return
    backup = Path(mkdtemp(prefix="before-week-", dir=root))
    changed = []
    try:
        for key in targets:
            (backup / (key + ".csv")).write_bytes(original[key])
            (backup / (key + ".new")).write_bytes(proposed[key])
            need((backup / (key + ".csv")).read_bytes() == original[key]
                 and (backup / (key + ".new")).read_bytes() == proposed[key], "stage-io")
        from . import workspace
        marker = workspace.checked(root / PENDING)
        need(not marker.exists(), "pending-transfer")
        workspace.save(marker, {"backup": backup.name,
                                "hashes": {k: [sha256(original[k]).hexdigest(), sha256(proposed[k]).hexdigest()]
                                           for k in OUTPUT}})
        for key in targets:
            path = root / "inputs" / (key + ".csv")
            need(path.read_bytes() == original[key], "concurrent-change")
            os.replace(backup / (key + ".new"), path)
            changed.append(key)
            need(path.read_bytes() == proposed[key], "verification")
        marker.unlink()
    except Exception:
        try:
            for key in reversed(changed):
                path = root / "inputs" / (key + ".csv")
                need(path.read_bytes() == proposed[key], "external-edit")
                restore = backup / (key + ".restore")
                restore.write_bytes(original[key])
                os.replace(restore, path)
                need(path.read_bytes() == original[key], "restore")
        except Exception:
            # The pending journal remains for the next consistency check.
            raise
        if changed:
            reconcile_inputs(root)
        raise



def page_positions(tabs, start, end, titles):
    # Keep canonical top pages only. Query ranks and URL ranks are different dimensions.
    from .topics import SITE
    dates = [str(start), str(end)]
    run, = [r[0] for r in table(tabs, HISTORY) if r[2:4] == dates]
    allowed = {SITE + "/" + ("" if key == "index" else key) for key in titles}
    seen = set()
    for row in table(tabs, QUERIES):
        if row[:2] != [run, GADGET] or row[4] != "search_pages":
            continue
        label = row[6].removeprefix("'")
        if label not in allowed:
            continue
        position = row[10]
        rank, clicks, views = map(count, (row[5], row[7], row[8]))
        need(row[2:4] == dates and label not in seen and 1 <= int(rank) <= 10
             and int(clicks) <= int(views), "invalid-page")
        seen.add(label)
        if int(views):
            need(re.fullmatch(r"[0-9]{1,5}(?:[.][0-9]{1,20})?", position)
                 and float(position) >= 1, "invalid-position")
        else:
            need(not position, "unobserved-position")
        yield [run, GADGET, *dates, "page", rank, label, clicks, views, "", position]


def apply_tables(root, tabs, now, titles, *, apply):
    from . import workspace
    need(isinstance(tabs, dict) and set(tabs) == set(HEAD), "unexpected-sheet")
    with workspace.locked(root, recover=apply):
        inputs = {}
        for key in OUTPUT:
            path = workspace.checked(root / "inputs" / (key + ".csv"))
            need(path.resolve() == path and path.is_file() and path.stat().st_size <= LIMIT
                 and path.stat().st_nlink == 1, "input-path")
            inputs[key] = path.read_bytes()
        proposed, counts = prepare(inputs, tabs, now, titles)
        status = "UNCHANGED" if proposed == inputs else "PREVIEW"
        if apply and proposed != inputs:
            replace_inputs(root, inputs, proposed)
            status = "APPLIED"
        return status, counts


FILENAME = "gadget-report-private-v1.json"
MAX_PACKET = 256 * 1024


def packet(raw):
    def unique(pairs):
        obj = dict(pairs)
        need(len(pairs) == len(obj), "duplicate-key")
        return obj

    need(0 < len(raw) <= MAX_PACKET, "packet-size")
    document = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=unique)
    need(type(document) is dict and set(document) == {"format", "tables"}
         and document["format"] == "gadget-week-v1", "packet-format")
    tabs = document["tables"]
    need(type(tabs) is dict and set(tabs) == set(HEAD), "packet-tables")
    history = list(table(tabs, HISTORY))
    need(len(history) == 1, "packet-history")
    for key in (WEEKLY, QUERIES, ROUTES):
        rows = list(table(tabs, key))
        need(len(rows) <= 32 and all(r[:2] == [history[0][0], GADGET] for r in rows), "packet-scope")
    return tabs


def local_bytes(path, limit):
    from . import workspace
    workspace.checked(path.parent)
    workspace.checked(path)
    need(path.resolve() == path and path.is_file() and path.stat().st_nlink == 1, "source-path")
    before = path.stat()
    need(0 < before.st_size <= limit, "source-size")
    with path.open("rb") as fp:
        data = fp.read(limit + 1)
    after = path.stat()
    need(len(data) == before.st_size == after.st_size and before.st_mtime_ns == after.st_mtime_ns
         and before.st_ino == after.st_ino, "source-changed")
    return data


def receive(root, inbox, drive, now, titles, *, apply, protection=None):
    from . import routine
    routine.check_phase(now, "daily", None, 0)
    need(titles and inbox.is_dir() and inbox.resolve() == inbox, "inbox")
    # No cloud credential and no directory scan. Only an owner flag activates the mirrored copy.
    marker = inbox / "drive-ready.txt"
    if marker.exists():
        need(local_bytes(marker, 64).decode("utf-8-sig").strip() == "gadget-week-v1", "drive-opt-in")
        source = drive / FILENAME
    else:
        source = inbox / FILENAME
    if not source.exists():
        return {"status": "WAITING" if marker.exists() else "LOCAL_ONLY"}
    protected = protection is not None and source == drive / FILENAME
    inode = protection(source, apply) if protected else None
    tabs = packet(local_bytes(source, MAX_PACKET))
    if protected:
        need(source.stat().st_ino == inode, "mirror-replaced")
    try:
        status, counts = apply_tables(root, tabs, now, titles, apply=apply)
    except Stop as error:
        if str(error) == "week-not-arrived":
            return {"status": "WRONG_WEEK"}
        raise
    return {"status": status, **counts}
