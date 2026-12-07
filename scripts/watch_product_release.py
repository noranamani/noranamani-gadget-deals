#!/usr/bin/env python3
"""Independent read-only production price freshness watch, not a publisher."""
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import URLError

from check_live_tools import CLOUDFLARE_URL, fetch_public, inspect_current_snapshot
from cloudflare_receipt import official
from pipeline_common import JST, PipelineError, timestamp

ROOT = Path(__file__).resolve().parents[1]

def generation(value, now):
    if not isinstance(value, dict) or type(value.get("schemaVersion")) is not int or value["schemaVersion"] != 1:
        raise ValueError("INVALID_GENERATION")
    stamp = timestamp(value.get("collectedAt"))
    digest = value.get("productsSha256")
    if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest) or stamp > now:
        raise ValueError("INVALID_GENERATION")
    return stamp, digest

def inspect(source, get, now):
    try:
        source_time, source_hash = generation(source, now)
    except (ValueError, TypeError, PipelineError):
        return "SOURCE_INVALID"
    if source_time.astimezone(JST).date() != now.astimezone(JST).date():
        return "SOURCE_NOT_TODAY"
    try:
        response = get("release-status.json")
        if response.status != 200 or response.mime not in ("application/json", "text/plain"):
            return "LIVE_MARKER_UNAVAILABLE"
        marker = json.loads(response.body)
        live_time, live_hash = generation(marker, now)
        if marker.get("mode") != "production":
            return "LIVE_NOT_PRODUCTION"
    except (ValueError, TypeError, OSError, URLError, PipelineError):
        return "LIVE_MARKER_INVALID_OR_UNAVAILABLE"
    if live_time < source_time:
        return "LIVE_RELEASE_BEHIND_SOURCE"
    if live_time != source_time or live_hash != source_hash:
        return "LIVE_GENERATION_MISMATCH"
    checks = inspect_current_snapshot(get, source["collectedAt"], site_url=CLOUDFLARE_URL)
    if not all(v == "READY" for v in checks.values()):
        return "LIVE_FEED_HOME_OR_ROBOTS_MISMATCH"
    return "CURRENT_SOURCE_OBSERVED"

def main():
    try:
        if not official(ROOT):
            result = "NOT_CLOUDFLARE_PRODUCTION"
        else:
            source = json.loads((ROOT / "data/collection-status.json").read_text(encoding="utf-8"))
            result = inspect(source, lambda name: fetch_public(name, site_url=CLOUDFLARE_URL),
                             datetime.now(timezone.utc))
    except (ValueError, TypeError, OSError, PipelineError):
        result = "WATCH_CONFIG_OR_SOURCE_UNAVAILABLE"
    print("PRODUCT_RELEASE_WATCH: " + result)
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as f:
            f.write("result=" + result + "\n")
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as f:
            f.write("## Independent public product generation\n\n" + result +
                    "\n\nPublic release marker, visible home update, feed and robots are checked against the source snapshot. This is not an Actions publication receipt or a sales check.\n")
    return 0 if result == "CURRENT_SOURCE_OBSERVED" else 1

if __name__ == "__main__":
    raise SystemExit(main())
