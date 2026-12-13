"""Safe Sunday note recovery: current-week recovery with immutable prior issues and actual-time checks."""
from __future__ import annotations
import argparse
import json
import os
from datetime import datetime, timezone, time
from pathlib import Path
from pipeline_common import JST, PipelineError, load_json
from publication_pipeline import week_label
from windows_editorial import weekly

ROOT = Path(__file__).resolve().parents[1]

def plan(root: Path, now: datetime, *, existing_only: bool = False) -> dict:
    jst = now.astimezone(JST)
    start = time(6, 40) if existing_only else time(7, 0)
    if jst.weekday() != 6 or not (start <= jst.time() <= time(18, 0)):
        return {"status": "outside_window"}
    expected = week_label(jst.date())
    current = load_json(root / "data/note-weekly.json")
    if not isinstance(current, dict):
        raise PipelineError("NOTE_EDITORIAL_SCHEMA_INVALID")
    if current.get("weekLabel") == expected:
        return {"status": "already_current"}
    if str(current.get("weekLabel", "")) >= expected:
        raise PipelineError("NOTE_EDITORIAL_WEEK_CONFLICT")
    if existing_only:
        # A Windows editorial push can wake material preparation, but cannot
        # authorize generation of an editorial absent from that source.
        return {"status": "current_week_editorial_not_ready"}
    # An 8-hour delayed cron may run long after 06:40 JST. It still uses
    # the real collection timestamp, matching source hash and same-day data.
    proposal = weekly(root, now, max_collection_age_hours=11)
    if proposal.get("weekLabel") != expected:
        raise PipelineError("NOTE_RECOVERY_GENERATION_MISMATCH")
    return {"status": "ready", "issue": expected, "editorial": proposal}

def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    try:
        event = os.environ.get("GITHUB_EVENT_NAME")
        if args.apply and (event not in ("schedule", "push") or os.environ.get("GADGET_SUNDAY_RECOVERY") != "APPROVED"):
            raise PipelineError("GADGET_RECOVERY_NOT_APPROVED")
        result = plan(args.root, datetime.now(timezone.utc), existing_only=(event == "push"))
        if args.apply:
            if result["status"] == "ready":
                target = args.root / "data/note-weekly.json"
                temp = target.with_name("note-weekly.json.recovery-tmp")
                with temp.open("x", encoding="utf-8") as stream:
                    json.dump(result["editorial"], stream, ensure_ascii=False, indent=2)
                    stream.write("\n")
                temp.replace(target)
                result["status"] = "written_current_week_from_verified_source"
        result.pop("editorial", None)
        if os.environ.get("GITHUB_OUTPUT"):
            eligible = args.apply and result["status"] in ("already_current", "written_current_week_from_verified_source")
            with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
                output.write("eligible=" + ("true" if eligible else "false") + "\n")
        print("GADGET_NOTE_RECOVERY: " + str(result))
        return 0
    except PipelineError as exc:
        print("GADGET_NOTE_RECOVERY_STOPPED: " + str(exc))
        return 1

if __name__ == "__main__":
    raise SystemExit(main())
