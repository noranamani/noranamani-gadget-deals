"""Explicit owner import. Load all data parsers only from the verified edition."""
import argparse
from datetime import datetime
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
import json
import os
from pathlib import Path
import sys

HOME = Path(__file__).resolve().parent
WORKER = "323ffa9b653d9d991b17d4bb0d03ab2aa7a9368d86365af538a2222fe19902f0"


def need(ok, message):
    if not ok:
        raise ValueError(message)


def checked_runtime():
    need(os.name == "nt" and HOME == Path("D:/NoranamaniMedia/media-review")
         and sys.flags.safe_path and sys.flags.ignore_environment and sys.dont_write_bytecode, "location")
    worker = HOME.parent / "gadget-insights" / "owner-f2311a0" / "review_clock.py"
    need(worker.resolve() == worker and sha256(worker.read_bytes()).hexdigest() == WORKER, "worker")
    spec = spec_from_file_location("review_clock", worker)
    clock = module_from_spec(spec)
    spec.loader.exec_module(clock)
    os.chdir(clock.KIT)
    clock.preflight()
    sys.path.insert(0, str(clock.KIT))
    return clock


def main(args):
    from insights import handoff, routine, workspace
    from insights.sitecheck import audit
    now = datetime.now(clock.JST)
    routine.check_phase(now, "weekly", clock.SITE, 0)
    root = workspace.workspace(clock.REVIEW)
    titles = audit(clock.SITE)["titles"]
    if args.receive:
        print(json.dumps(handoff.receive(root, HOME, clock.DRIVE, now, titles, apply=args.apply,
                                         protection=clock.protect_packet),
                         sort_keys=True))
        return
    if args.stdin:
        raw = sys.stdin.buffer.read(handoff.LIMIT + 1)
        handoff.need(len(raw) <= handoff.LIMIT, "size")
        tabs = json.loads(raw.decode("utf-8-sig"))
    else:
        tabs = handoff.xlsx(handoff.local_bytes(HOME / "weekly.xlsx", handoff.LIMIT))
    status, counts = handoff.apply_tables(root, tabs, now, titles, apply=args.apply)
    print(status, json.dumps(counts, sort_keys=True))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("--apply", action="store_true")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--stdin", action="store_true", help="receive only the four private arrays as UTF-8 JSON")
    group.add_argument("--receive", action="store_true", help="inspect the same fixed inbox as the owner task")
    try:
        args = parser.parse_args()
        clock = checked_runtime()
        from insights import handoff
        try:
            main(args)
        except handoff.Stop as err:
            print("STOP", str(err), file=sys.stderr)
            sys.exit(2)
    except Exception:
        print("STOP check runtime, input, lock and backup", file=sys.stderr)
        sys.exit(1)
