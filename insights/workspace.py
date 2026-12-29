"""Exclusive private state. No access to the price, publication or weekly note ledgers."""
from contextlib import contextmanager
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile, TemporaryDirectory
from time import sleep

from .bulletins import WINDOW, consolidate, read_feed
from .render import render
from .review import rank
from .signals import FEEDS, JST, change, fetch, observe, recent_hits
from .topics import ANNOUNCEMENTS, CHECKED, POINTERS, RSS, SOURCES, TOPICS

MARKER = ".gadget-review-v1"
FOLDERS = ("inputs", "observations", "reviews", "reports")


def checked(path):
    if path.is_symlink() or path.is_junction():
        raise ValueError("linked-path")
    return path


def workspace(path, init=False):
    root = Path(os.path.abspath(path.expanduser()))
    if root.resolve() != root or root == root.parent or (os.name == "nt" and root.drive.casefold() != "d:"):
        raise ValueError("workspace-location")
    if any((p / ".git").exists() or p == Path(__file__).resolve().parents[1]
           for p in (root, *root.parents)):
        raise ValueError("inside-repo")
    marker = checked(root / MARKER)
    if init and not marker.exists():
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        if any(root.iterdir()):
            raise ValueError("nonempty")
        with marker.open("x", encoding="ascii") as f:
            f.write("private-v1")
    if marker.read_text(encoding="ascii") != "private-v1":
        raise ValueError("marker")
    for sub in FOLDERS:
        folder = checked(root / sub)
        if init:
            folder.mkdir(mode=0o700, exist_ok=True)
        if not folder.is_dir():
            raise ValueError("layout")
    return root


@contextmanager
def locked(root, *, recover=False):
    """A process crash releases the lock. Never remove an unrecognized old gate."""
    gate = checked(root / ".busy")
    if gate.exists():
        raise FileExistsError("busy")
    if os.name == "nt":
        try:
            fd = os.open(gate, os.O_CREAT | os.O_EXCL | os.O_RDWR | os.O_TEMPORARY, 0o600)
        except PermissionError:
            raise FileExistsError("busy") from None
    else:
        import fcntl
        fd = os.open(checked(root / ".analysis.lock"), os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            os.close(fd)
            raise FileExistsError("busy") from None
    try:
        from .handoff import PENDING, reconcile_inputs
        if recover:
            reconcile_inputs(root)
        elif checked(root / PENDING).exists():
            raise FileExistsError("pending-transfer")
        yield
    finally:
        os.close(fd)


def read(path, limit=1024 * 1024):
    if checked(path).stat().st_size > limit:
        raise ValueError("oversized")
    return path.read_text(encoding="utf-8-sig")


def finish_folder(stage, target):
    """While locked, tolerate transient Windows sharing violations, never replace a review."""
    for delay in (0, .05, .15, .4):
        if delay:
            sleep(delay)
        if checked(target).exists():
            raise FileExistsError("target exists")
        try:
            stage.rename(target)
            return
        except PermissionError as error:
            if getattr(error, "winerror", None) not in (5, 32, 33) or delay == .4:
                raise


def save(path, obj):
    """Atomic in the private directory. Reports may be refreshed, drafts may not."""
    data = json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False) + "\n"
    if checked(path).exists() and read(path) == data:
        return
    with NamedTemporaryFile(dir=path.parent, mode="w", encoding="utf-8", newline="\n", delete=False) as f:
        f.write(data)
    Path(f.name).replace(path)


def daily(root, now, reader=fetch):
    """A failed attempt is also cached for this JST day. Previous observations stay immutable."""
    base = root / "observations"
    day = now.date()
    path = checked(base / f"{day}.json")
    if path.exists():
        return json.loads(read(path)), True
    previous = None
    for age in range(1, 8):
        past = checked(base / f"{day - timedelta(days=age)}.json")
        if past.exists():
            try:
                sample = json.loads(read(past))
                stamp = datetime.fromisoformat(sample["observed"])
                if (stamp.tzinfo is None or stamp.astimezone(JST).date() != day - timedelta(days=age)
                        or sample["source"] != RSS or sample["status"] not in ("ok", "unchanged")):
                    continue
                # A broken prior cache must not suppress the next day's independent request.
                for hit in recent_hits(sample, stamp):
                    if not isinstance(hit["models"], list) or "topic" not in hit:
                        raise ValueError("invalid-hit")
                previous = sample
                break
            except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError):
                continue
    sample = observe(now, previous, reader)
    sample["change"] = change(sample, previous, now)
    save(path, sample)
    return sample, False


def bulletins(root, now, reader=fetch):
    """Optional official feeds have separate day caches, never used as solution evidence."""
    day = now.date()
    results, cached = {}, 0
    for source in FEEDS:
        base = root / "observations"
        path = checked(base / f"{day}-{source}.json")
        if path.exists():
            cached += 1
            try:
                sample = json.loads(read(path))
                if (sample["source"] != FEEDS[source] or sample["status"] not in {"ok", "unchanged", "unavailable"}
                        or not isinstance(sample["facts"], list) or "items" not in sample):
                    raise ValueError("invalid-bulletin-cache")
                consolidate({source: sample})
                results[source] = sample
            except (ValueError, OSError, KeyError, TypeError, AttributeError):
                # Preserve the original file for review and avoid another request on the same day.
                results[source] = {"status": "unavailable", "items": None, "facts": []}
            continue
        yesterday = checked(base / f"{day - timedelta(days=1)}-{source}.json")
        previous = None
        if yesterday.exists():
            try:
                previous = json.loads(read(yesterday))
            except (OSError, ValueError):
                pass
        result = read_feed(source, now, previous, reader)
        save(path, result)
        results[source] = result
    return results, cached


def weekly_signals(root, now):
    """Historical leads, missing days and active issues stay separate from today's score."""
    topics, devices, known, missing = {}, {}, [], []
    manual, outages = set(), set()
    today = None
    for age in range(6, -1, -1):
        day = now.date() - timedelta(days=age)
        path = checked(root / "observations" / f"{day}.json")
        sample = json.loads(read(path)) if path.exists() else None
        if age == 0:
            today = sample
        if sample is None or sample["status"] == "unavailable":
            missing.append(str(day))
            continue
        stamp = datetime.fromisoformat(sample["observed"])
        if (sample["source"] != RSS or sample["status"] not in ("ok", "unchanged")
                or stamp.astimezone(JST).date() != day or stamp > now):
            raise ValueError("observation-date-or-source")
        known.append(str(day))
        for hit in recent_hits(sample, stamp):
            if "通信障害" in hit["symptoms"]:
                outages.add(str(day))
            for model in hit["models"]:
                devices.setdefault(model, set()).add(str(day))
            key = hit["topic"]
            if key is None:
                continue
            if hit["risk"]:
                manual.add(key)
            item = topics.setdefault(key, {"days": set(), "symptoms": set(), "problemDays": set()})
            item["days"].add(str(day))
            item["symptoms"].update(hit["symptoms"])
            if hit["problem"] and not hit["risk"]:
                item["problemDays"].add(str(day))
    week = {"source": RSS, "observedDays": known, "missingDays": missing, "manual": sorted(manual),
            "networkAlertsForReview": sorted(outages),
            "models": {k: sorted(days) for k, days in devices.items()},
            "topics": {k: {field: sorted(values) for field, values in item.items()}
                       for k, item in topics.items()}}
    return today, week


def bulletin_review(root, now):
    """Only today's official feed observations. Absence, corruption and an empty result differ."""
    feeds, states = {}, {}
    for key in FEEDS:
        path = checked(root / "observations" / f"{now.date()}-{key}.json")
        states[key] = "not-run"
        if not path.exists():
            continue
        try:
            sample = json.loads(read(path))
            stamp = datetime.fromisoformat(sample["observed"])
            if (stamp.astimezone(JST).date() != now.date() or stamp > now or sample["source"] != FEEDS[key]
                    or sample["status"] not in {"ok", "unchanged", "unavailable"}):
                raise ValueError("source-or-time")
            sample["facts"] = [row for row in sample["facts"] if
                               timedelta(minutes=-5) <= now - datetime.fromisoformat(row["published"]) < timedelta(days=WINDOW)]
            consolidate({key: sample})
            states[key] = sample["status"]
            feeds[key] = sample
        except (KeyError, ValueError, TypeError, OSError, AttributeError):
            states[key] = "invalid"
    return {"feeds": states, "items": consolidate(feeds), "evidenceForDrafts": False}


def inputs(root):
    cards = {}
    for key in TOPICS:
        p = checked(root / "inputs" / (key + ".json"))
        if p.exists():
            try:
                cards[key] = json.loads(read(p, 65536))
            except (ValueError, OSError):
                cards[key] = None
    return cards


def inventory(root):
    result = {}
    for week in checked(root / "reviews").iterdir():
        if not checked(week).is_dir() or not re.fullmatch(r"\d{4}-W(?:0[1-9]|[1-4]\d|5[0-3])-review", week.name):
            raise ValueError("unknown-review-folder")
        for entry in week.iterdir():
            if entry.name in result or entry.name not in TOPICS or not checked(entry).is_dir():
                raise ValueError("duplicate-or-unknown")
            result[entry.name] = entry
    return result


def verified_copy(directory, key, card, titles, today):
    """Return only regenerated bytes matching the entire saved review, including its manifest."""
    expected = render(key, card, titles, today)
    return _compare_saved(directory, expected)


def _audit_expired(directory, key, card, titles, today):
    """Byte comparison for past material, never a source for drafts or publishing."""
    from .review import _check_record, valid_sources
    from .render import _format_record
    if valid_sources(TOPICS[key], today):
        raise ValueError("current-source")
    _check_record(key, card, titles, today)
    return _compare_saved(directory, _format_record(key, card))


def _compare_saved(directory, expected):
    if set(expected) != {p.name for p in directory.iterdir()}:
        raise ValueError("unexpected file")
    for name, content in expected.items():
        path = checked(directory / name)
        if path.stat().st_size != len(content.encode()) or path.read_bytes() != content.encode():
            raise ValueError("modified draft")
    return expected


def verify(root, titles, today):
    current = inputs(root)
    saved = inventory(root)
    if not saved:
        raise ValueError("no drafts")
    failures = []
    for key, directory in saved.items():
        try:
            verified_copy(directory, key, current[key], titles, today)
        except (KeyError, OSError, ValueError, TypeError):
            failures.append(key)
    return len(saved), failures


def plan(root, now, titles, queries=None, delta=None, limit=0, *, persist=True):
    if limit not in (0, 1, 2):
        raise ValueError("weekly limit")
    day = now.date()
    year, number, _ = day.isocalendar()
    week = f"{year}-W{number:02}"
    folder = checked(root / "reviews" / f"{week}-review")
    feed, history = weekly_signals(root, now)
    saved, cards = inventory(root), inputs(root)
    room = min(limit, 2 - sum(p.parent == folder for p in saved.values()))
    if room < 0:
        raise ValueError("overspent")
    scores = rank(now, feed, queries, cards, titles, saved, history["manual"])
    made = []
    for item in scores:
        if not item["eligible"] or len(made) >= room:
            continue
        key = item["topic"]
        files = render(key, cards[key], titles, day)
        folder.mkdir(exist_ok=True)
        # A crash cannot leave a half-written article in the review directory.
        with TemporaryDirectory(dir=root) as scratch:
            stage = Path(scratch) / key
            stage.mkdir()
            for name, value in files.items():
                (stage / name).write_bytes(value.encode("utf-8"))
            finish_folder(stage, folder / key)
        made.append(key)
    refs = {k: {"url": r.url, "role": r.role, "checked": str(r.reviewed),
                "scope": POINTERS[k][0], "issue": POINTERS[k][1],
                "reviewPrompt": POINTERS[k][2] if r.valid(day) else None,
                "reviewBefore": str(r.until), "valid": r.valid(day)} for k, r in SOURCES.items()}
    report = {"dateJST": str(day), "week": week, "order": ["需要の手掛かり", "根拠", "接点", "独自性"],
              "trends": feed, "pastSevenDays": history, "bulletins": bulletin_review(root, now),
              "search": queries, "problemImpressionChange": delta, "candidates": scores,
              "references": refs, "news": [{"category": cat, "model": m, "announced": d,
                  "reason": why, "source": url, "checked": str(CHECKED)}
                  for cat, m, d, why, url in ANNOUNCEMENTS if day >= CHECKED],
              "reviews": sorted(set(saved) | set(made)), "publishable": False}
    if persist:
        save(root / "reports" / f"{day}-topics.json", report)
    return report, made
