"""A single, fail-closed wake-up for a real Windows daily editorial push.

This is a *trigger*, never a second publisher. The existing publication
workflow owns all deployment, freshness, and once-per-day checks. No Rakuten
API, note.com, or Git writes are performed here.
"""
from __future__ import annotations

import argparse
import base64
import re
import json
import os
import time as clock_time
import urllib.parse
from datetime import datetime, time, timedelta, timezone
from pathlib import Path

from cloudflare_receipt import official
from pipeline_common import JST, PipelineError, timestamp
from publication_gate import github_reader, publication_receipt
from publication_pipeline import validate_site_publication

REPOSITORY = "noranamani/noranamani-gadget-deals"
WORKFLOW = "windows-daily-publish.yml"
CF_WORKFLOW = "cloudflare-preview-release.yml"
EARLIEST = time(6, 20)
TARGET = time(6, 50)
LATEST = time(9, 5)
# The existing publishing job has a 15-minute execution limit.
CF_LATEST = time(23, 45)
MAX_EVENT_AGE = timedelta(hours=3)
ACTIVE = {"queued", "in_progress", "waiting", "pending", "requested"}


def slot_delay(now: datetime, pushed: datetime, *, cloudflare=False) -> float | None:
    """Seconds until 06:50, zero inside the permitted window, None to skip."""
    now_local, pushed_local = now.astimezone(JST), pushed.astimezone(JST)
    if now_local.date() != pushed_local.date():
        return None  # A next-day delayed push may not wake a new day's site.
    if (now_local.time() < EARLIEST or now_local.time() > (CF_LATEST if cloudflare else LATEST)
            or pushed_local.time() < EARLIEST):
        return None
    if pushed > now + timedelta(minutes=2) or now - pushed > MAX_EVENT_AGE:
        return None
    target = datetime.combine(now_local.date(), TARGET, JST)
    return max(0.0, (target - now_local).total_seconds())


def failed_before_write(get, row, pushed):
    """A prior schedule that could not publish the new editorial generation.
    Any unknown outcome, re-run or attempted release retains the original veto.
    """
    if (row.get("conclusion") != "failure" or row.get("run_attempt") != 1
            or row.get("path") != ".github/workflows/" + CF_WORKFLOW
            or timestamp(row["created_at"]) >= pushed):
        return False
    response = get(f'actions/runs/{row["id"]}/jobs?filter=latest&per_page=100')
    jobs = response.get("jobs") if isinstance(response, dict) else None
    if not isinstance(jobs, list) or len(jobs) != 1 or response.get("total_count") != 1:
        return False
    job = jobs[0]
    if (not isinstance(job, dict) or job.get("name") != "release"
            or job.get("run_id") != row["id"] or job.get("conclusion") != "failure"
            or job.get("status") != "completed" or not isinstance(job.get("steps"), list)):
        return False
    audit = "Check delayed production schedule (read-only audit for an expired same-day snapshot)"
    publish = "Prepare and publish current verified snapshot to release branch"
    steps = job["steps"]
    if any(not isinstance(s, dict) or not isinstance(s.get("name"), str) for s in steps):
        return False
    gate = [i for i, s in enumerate(steps) if s["name"] == audit]
    writes = [i for i, s in enumerate(steps) if s["name"] == publish]
    return (len(gate) == len(writes) == 1 and gate[0] < writes[0]
            and steps[gate[0]].get("conclusion") == "failure"
            and steps[writes[0]].get("conclusion") == "skipped"
            and all(s.get("conclusion") == "skipped" for s in steps
                    if s["name"].startswith(("Apply approved", "Cloudflare bundle", "Cloudflare live"))))


def dispatch_allowed(rows: list, now: datetime, *, cloudflare=False, get=None, pushed=None) -> bool:
    """A Windows dispatch or any active publication owns this day already."""
    if len(rows) >= 100:
        raise PipelineError("WAKEUP_RUNS_PAGINATION_LIMIT")
    today = now.astimezone(JST).date()
    for row in rows:
        if not isinstance(row, dict) or type(row.get("id")) is not int:
            raise PipelineError("WAKEUP_RUNS_INVALID")
        created = timestamp(row.get("created_at")).astimezone(JST).date()
        if created != today:
            continue
        if row.get("head_branch") != "main":
            raise PipelineError("WAKEUP_RUNS_INVALID")
        if cloudflare and row.get("event") not in {"schedule", "workflow_dispatch", "push"}:
            raise PipelineError("WAKEUP_RUNS_INVALID")
        if cloudflare and row.get("status") not in ACTIVE | {"completed"}:
            raise PipelineError("WAKEUP_RUNS_INVALID")
        if row.get("event") == "workflow_dispatch" or row.get("status") in ACTIVE:
            return False
        if cloudflare and row.get("event") == "schedule":
            if get is None or pushed is None or not failed_before_write(get, row, pushed):
                return False
    return True


def require_push_event() -> datetime:
    if (os.getenv("GITHUB_REPOSITORY") != REPOSITORY
            or os.getenv("GITHUB_REF") != "refs/heads/main"
            or os.getenv("GITHUB_EVENT_NAME") != "push"):
        raise PipelineError("WAKEUP_EVENT_INVALID")
    path = os.getenv("GITHUB_EVENT_PATH")
    if not path:
        raise PipelineError("WAKEUP_EVENT_MISSING")
    try:
        event = json.loads(Path(path).read_text(encoding="utf-8"))
        if event.get("ref") != "refs/heads/main":
            raise ValueError()
        pushed = timestamp(event["head_commit"]["timestamp"])
    except (OSError, ValueError, KeyError, TypeError, PipelineError):
        raise PipelineError("WAKEUP_PUSH_TIMESTAMP_INVALID") from None
    return pushed


def output(eligible: bool, reason: str) -> None:
    # Never emit tokens, source content, or request/response bodies.
    print("EDITORIAL_WAKEUP: " + reason)
    path = os.getenv("GITHUB_OUTPUT")
    if path:
        with open(path, "a", encoding="utf-8") as file:
            file.write("eligible=" + ("true" if eligible else "false") + "\n")
            file.write("reason=" + reason + "\n")


def run_slot(now: datetime, pushed: datetime, pause=clock_time.sleep, *, cloudflare=False) -> bool:
    delay = slot_delay(now, pushed, cloudflare=cloudflare)
    if delay is None:
        output(False, "PUSH_OUTSIDE_FRESH_DAY_WINDOW")
        return False
    if delay:
        pause(delay)
    after = datetime.now(timezone.utc)
    if slot_delay(after, pushed, cloudflare=cloudflare) != 0:
        output(False, "PUSH_DELAY_EXPIRED")
        return False
    output(True, "READY_FOR_READONLY_GATE")
    return True


def cloudflare_release_is_prior_day(get, now: datetime) -> bool:
    """Read the existing release marker, never write or infer live success."""
    try:
        payload = get("contents/site/release-status.json?ref=cloudflare-release")
        if (payload.get("type") != "file" or payload.get("path") != "site/release-status.json"
                or payload.get("encoding") != "base64" or type(payload.get("size")) is not int
                or not 0 < payload["size"] <= 8192):
            raise ValueError()
        raw = base64.b64decode("".join(payload["content"].split()), validate=True)
        if len(raw) != payload["size"]:
            raise ValueError()
        status = json.loads(raw)
        if (type(status.get("schemaVersion")) is not int or status["schemaVersion"] != 1
                or status.get("mode") != "production"
                or not re.fullmatch(r"[0-9a-f]{40}", status.get("sourceCommit", ""))
                or not re.fullmatch(r"[0-9a-f]{64}", status.get("productsSha256", ""))):
            raise ValueError()
        collected = timestamp(status["collectedAt"])
        if collected > now:
            raise ValueError()
        return collected.astimezone(JST).date() < now.astimezone(JST).date()
    except (ValueError, KeyError, TypeError, AttributeError, PipelineError):
        raise PipelineError("WAKEUP_CF_RELEASE_UNCONFIRMED") from None


def run_plan(now: datetime, pushed: datetime, root: Path, get, *, cloudflare=False) -> bool:
    if slot_delay(now, pushed, cloudflare=cloudflare) != 0:
        output(False, "PUSH_DELAY_EXPIRED")
        return False
    try:
        validate_site_publication(root, now)
        if cloudflare:
            if not cloudflare_release_is_prior_day(get, now):
                output(False, "CLOUDFLARE_RELEASE_ALREADY_WRITTEN")
                return False
        elif publication_receipt(get, now) is not None:
            output(False, "SITE_ALREADY_PUBLISHED")
            return False
        start = datetime.combine(now.astimezone(JST).date(), time.min, JST).astimezone(timezone.utc)
        query = urllib.parse.urlencode({"branch": "main", "created": ">=" + start.isoformat()})
        workflow = CF_WORKFLOW if cloudflare else WORKFLOW
        result = get(f"actions/workflows/{workflow}/runs?{query}&per_page=100")
        rows = result.get("workflow_runs")
        if not isinstance(rows, list):
            raise PipelineError("WAKEUP_RUNS_INVALID")
        if result.get("total_count", len(rows)) != len(rows):
            raise PipelineError("WAKEUP_RUNS_PAGINATION_LIMIT")
        if not dispatch_allowed(rows, now, cloudflare=cloudflare, get=get, pushed=pushed):
            output(False, "EXISTING_DISPATCH_OR_ACTIVE_RUN")
            return False
    except PipelineError as exc:
        # The main workflow's independent scheduled alert owns stale-data notices.
        print("EDITORIAL_WAKEUP_BLOCKED: " + str(exc))
        output(False, "SOURCE_OR_PUBLICATION_GATE_BLOCKED")
        return False
    output(True, "DISPATCH_ONCE")
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("slot", "plan"))
    parser.add_argument("--root", type=Path, default=Path("."))
    args = parser.parse_args()
    try:
        pushed = require_push_event()
        cloudflare = official(args.root)
        if args.mode == "slot":
            run_slot(datetime.now(timezone.utc), pushed, cloudflare=cloudflare)
        else:
            reader = github_reader(os.getenv("GITHUB_REPOSITORY", ""),
                                   os.getenv("GH_TOKEN", ""))
            if run_plan(datetime.now(timezone.utc), pushed, args.root, reader, cloudflare=cloudflare):
                path = os.getenv("GITHUB_OUTPUT")
                if path:
                    with open(path, "a", encoding="utf-8") as file:
                        file.write("workflow=" + (CF_WORKFLOW if cloudflare else WORKFLOW) + "\n")
        return 0
    except PipelineError as exc:
        print("EDITORIAL_WAKEUP_BLOCKED: " + str(exc))
        output(False, "UNSAFE_CONTEXT")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
