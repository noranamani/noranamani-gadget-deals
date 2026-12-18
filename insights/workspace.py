"""Exclusive private state. No access to the price, publication or weekly note ledgers."""
from contextlib import contextmanager
from datetime import timedelta
import json
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile, TemporaryDirectory

from .render import render
from .review import rank
from .signals import change, fetch, observe
from .topics import ANNOUNCEMENTS, CHECKED, POINTERS, SOURCES, TOPICS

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
def locked(root):
    gate = root / ".busy"
    gate.mkdir()
    try:
        yield
    finally:
        gate.rmdir()


def read(path, limit=1024 * 1024):
    if checked(path).stat().st_size > limit:
        raise ValueError("oversized")
    return path.read_text(encoding="utf-8-sig")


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
            sample = json.loads(read(past))
            if sample["status"] in ("ok", "unchanged"):
                previous = sample
                break
    sample = observe(now, previous, reader)
    sample["change"] = change(sample, previous, now)
    save(path, sample)
    return sample, False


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


def verify(root, titles, today):
    current = inputs(root)
    saved = inventory(root)
    if not saved:
        raise ValueError("no drafts")
    failures = []
    for key, directory in saved.items():
        try:
            expected = render(key, current[key], titles, today)
            if set(expected) != {p.name for p in directory.iterdir()}:
                raise ValueError("unexpected file")
            for name, content in expected.items():
                path = checked(directory / name)
                if path.stat().st_size != len(content.encode()) or path.read_bytes() != content.encode():
                    raise ValueError("modified draft")
        except (KeyError, OSError, ValueError, TypeError):
            failures.append(key)
    return len(saved), failures


def plan(root, now, titles, queries=None, delta=None, limit=0):
    if limit not in (0, 1, 2):
        raise ValueError("weekly limit")
    day = now.date()
    year, number, _ = day.isocalendar()
    week = f"{year}-W{number:02}"
    folder = checked(root / "reviews" / f"{week}-review")
    source = checked(root / "observations" / f"{day}.json")
    feed = json.loads(read(source)) if source.exists() else None
    saved, cards = inventory(root), inputs(root)
    room = min(limit, 2 - sum(p.parent == folder for p in saved.values()))
    if room < 0:
        raise ValueError("overspent")
    scores = rank(now, feed, queries, cards, titles, saved)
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
            stage.rename(folder / key)
        made.append(key)
    refs = {k: {"url": r.url, "role": r.role, "checked": str(r.reviewed),
                "scope": POINTERS[k][0], "issue": POINTERS[k][1],
                "reviewPrompt": POINTERS[k][2] if r.valid(day) else None,
                "reviewBefore": str(r.until), "valid": r.valid(day)} for k, r in SOURCES.items()}
    report = {"dateJST": str(day), "week": week, "order": ["需要の手掛かり", "根拠", "接点", "独自性"],
              "trends": feed, "search": queries, "problemImpressionChange": delta, "candidates": scores,
              "references": refs, "news": [{"category": cat, "model": m, "announced": d,
                  "reason": why, "source": url, "checked": str(CHECKED)}
                  for cat, m, d, why, url in ANNOUNCEMENTS if day >= CHECKED],
              "reviews": sorted(set(saved) | set(made)), "publishable": False}
    save(root / "reports" / f"{day}-topics.json", report)
    return report, made
