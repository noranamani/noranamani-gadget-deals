"""python -m insights --help. Only daily and bulletins use the network. No release or task registration."""
import argparse
import csv
from datetime import date, datetime, time, timedelta
from io import StringIO
import json
from pathlib import Path
import sys
import xml.etree.ElementTree as XML

from .measure import page_rows, weekly
from .signals import compare_queries, JST, read_queries
from .sitecheck import audit
from .workspace import bulletins, daily, locked, plan, read, save, verify, workspace


def parse():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("init", "daily", "bulletins", "audit", "weekly", "verify", "measure"):
        cmd = sub.add_parser(name, allow_abbrev=False)
        if name != "audit":
            cmd.add_argument("--workspace", type=Path, required=True)
        if name not in ("daily", "bulletins", "init"):
            cmd.add_argument("--site", type=Path, required=True, help="verified, unpacked, read-only release")
        if name == "weekly":
            cmd.add_argument("--limit", type=int, choices=(0, 1, 2), default=0, help="0 scores only")
            cmd.add_argument("--queries", type=Path)
            cmd.add_argument("--previous", type=Path)
            cmd.add_argument("--start", type=date.fromisoformat)
            cmd.add_argument("--end", type=date.fromisoformat)
        if name == "measure":
            cmd.add_argument("--weekly", type=Path, help="週次比較 CSV")
            cmd.add_argument("--pages", type=Path, help="Private aggregate CSV")
    return parser.parse_args()


def load_csv(path):
    if path.suffix.lower() != ".csv" or (sys.platform == "win32" and path.resolve().drive.upper() != "D:"):
        raise ValueError("local export required")
    return StringIO(read(path, 8 * 1024 * 1024))


def run(args):
    now = datetime.now(JST)
    if args.command in ("daily", "bulletins", "weekly", "measure") and time(6) <= now.time() < time(8):
        raise ValueError("price-priority")
    if args.command not in ("init", "daily", "bulletins"):
        if sys.platform == "win32" and args.site.resolve().drive.upper() != "D:":
            raise ValueError("local release required")
        checks = audit(args.site)
        titles = checks.pop("titles")
        if args.command == "audit":
            print(json.dumps(checks, sort_keys=True))
            return 0
    root = workspace(args.workspace, init=args.command == "init")
    with locked(root):
        if args.command == "daily":
            result, cached = daily(root, now)
            print("trends", result["status"], "cache" if cached else "request",
                  "items", result["items"], "groups", len(result["hits"]))
            if result["status"] == "unavailable":
                return 2
        elif args.command == "bulletins":
            results, cached = bulletins(root, now)
            print("cached", cached)
            for source, result in results.items():
                print(source, result["status"], "items", result["items"],
                      "skipped", result.get("skipped"), "pointers", len(result["facts"]))
            if any(r["status"] == "unavailable" for r in results.values()):
                return 2
        elif args.command == "weekly":
            queries = old = None
            if args.queries and args.start and args.end:
                queries = read_queries(load_csv(args.queries), args.start, args.end, now.date())
                if args.previous:
                    last = args.start - timedelta(days=1)
                    old = read_queries(load_csv(args.previous), last - (args.end - args.start), last, now.date())
            elif any([args.queries, args.start, args.end, args.previous]):
                raise ValueError("incomplete dates")
            report, made = plan(root, now, titles, queries, compare_queries(queries, old), args.limit)
            print(report["week"], "new", len(made), "pending", len(report["reviews"]), "published 0")
            for item in report["candidates"]:
                print(item["topic"], item["score"], " / ".join(item["reasons"]) or "review only")
        elif args.command == "verify":
            total, blocked = verify(root, titles, now.date())
            print("review files", total, "blocked", len(blocked), *blocked, "published 0")
            if blocked:
                return 3
        elif args.command == "measure":
            if not args.weekly and not args.pages:
                raise ValueError("no data")
            if args.weekly:
                data = weekly(load_csv(args.weekly), now.date())
                save(root / "reports" / f"{now.date()}-weekly.json", data)
                print("contiguous weeks", len(data["weeks"]))
            if args.pages:
                data = page_rows(load_csv(args.pages), titles, now.date())
                save(root / "reports" / f"{now.date()}-pages.json", data)
                print("page groups", len(data))
        else:
            print("private workspace ready")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(run(parse()))
    except (OSError, ValueError, KeyError, TypeError, AttributeError, XML.ParseError, csv.Error) as failure:
        # Never emit query text, HTML, secrets or private file locations.
        print("REVIEW_STOPPED", type(failure).__name__, file=sys.stderr)
        sys.exit(1)
