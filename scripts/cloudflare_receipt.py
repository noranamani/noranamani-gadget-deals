"""Bind a validated Actions release tree to a live Cloudflare production receipt."""
import argparse
import os
import re
import ssl
import time
import urllib.request
from datetime import datetime, time as day_time, timezone
from pathlib import Path
from urllib.parse import urlencode

import cloudflare_preview as cf
import missing_page
from check_live_tools import Response, inspect_current_snapshot, inspect_site, public_url
from git_pipeline import GitRepository, valid_sha
from pipeline_common import JST, PipelineError, digest, load_json, parse_json, timestamp, write_json
from publication_gate import NoRedirect
from publication_pipeline import validate_site_publication, verify_bundle

RELEASE_REF = "refs/heads/cloudflare-release"
PROVENANCE = "windows-release-receipt.json"


def official(root):
    config = cf.config(root)
    if config["mode"] == "production" and not config["enabled"]:
        raise PipelineError("CF_PRODUCTION_DISABLED")
    return config["mode"] == "production"


def write_provenance(directory, source, run_id, output):
    # Executed only on the freshly prepared directory, before the non-force push.
    status = load_json(directory / "release-status.json")
    if status.get("mode") != "production":
        return
    if (not valid_sha(source) or source != status.get("sourceCommit")
            or not re.fullmatch(r"[1-9][0-9]{0,18}", run_id)):
        raise PipelineError("CF_RELEASE_PROVENANCE_INVALID")
    write_json(output, {"schemaVersion": 1, "runId": int(run_id),
                        "files": {name: digest(directory / name) for name in sorted(cf.paths_in(directory))}})


def require_same_site(repo, released, expected):
    if not valid_sha(released) or not valid_sha(expected):
        raise PipelineError("CF_SOURCE_MISMATCH")
    if released == expected:
        return
    # Sunday note persistence may advance main while Actions or Windows is observing.
    # Compare both directions, but accept only a single ancestry and note-only changes.
    common = repo.run("merge-base", released, expected).decode("ascii").strip()
    if common not in (released, expected) or repo.run("diff", "--name-only", "-z", released, expected,
            "--", ".", ":(exclude)note/latest/**", ":(exclude)note/archive/**", ":(exclude)data/note-weekly.json"):
        raise PipelineError("CF_SOURCE_MISMATCH")


def live_fetcher(deadline=None):
    ctx = ssl.create_default_context()
    opener = urllib.request.build_opener(NoRedirect(),
                                        urllib.request.HTTPSHandler(context=ctx))
    if deadline is None:
        deadline = time.monotonic() + 180
    def fetch(name):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise PipelineError("CF_LIVE_TIMEOUT")
        url = public_url(cf.SITE, name)
        request = urllib.request.Request(url, headers={"Cache-Control": "no-cache", "User-Agent": "gadget-release-receipt/1"})
        try:
            if name == missing_page.NAME:
                return cf.fetch_missing(opener, min(15, remaining))
            with opener.open(request, timeout=min(15, remaining)) as response:
                raw = response.read(cf.MAX_BYTES + 1)
                if response.status != 200 or len(raw) > cf.MAX_BYTES:
                    raise PipelineError("CF_LIVE_RESPONSE_INVALID")
                return raw, response.headers.get("X-Robots-Tag", ""), response.headers.get_content_type()
        except OSError:
            raise PipelineError("CF_LIVE_UNAVAILABLE") from None
    return fetch


def validate_release(root, bundle, checkout, base, repo):
    names = cf.paths_in(bundle / "docs") | {"release-status.json", "_headers"}
    return validate_tree(root, names, checkout, base, repo)


def validate_tree(root, names, checkout, base, repo):
    site = checkout / "site"
    status = load_json(site / "release-status.json")
    collected = load_json(root / "data/collection-status.json")
    if (not isinstance(status, dict) or status != {"schemaVersion": 1, "mode": "production",
            "sourceCommit": status.get("sourceCommit"), "productsSha256": collected["productsSha256"],
            "collectedAt": collected["collectedAt"]} or type(status["schemaVersion"]) is not int):
        raise PipelineError("CF_GENERATION_UNCONFIRMED")
    require_same_site(repo, status["sourceCommit"], base)
    receipt = load_json(checkout / PROVENANCE)
    if (not isinstance(receipt, dict) or set(receipt) != {"schemaVersion", "runId", "files"}
            or type(receipt["schemaVersion"]) is not int or receipt["schemaVersion"] != 1
            or type(receipt["runId"]) is not int or receipt["runId"] <= 0
            or cf.paths_in(site) != names or not cf.REQUIRED <= names
            or not any(re.fullmatch(r"comparison-[a-z0-9-]+\.html", name) for name in names)
            or receipt["files"] != {name: digest(site / name) for name in names}):
        raise PipelineError("CF_RELEASE_PROVENANCE_INVALID")
    return digest(checkout / PROVENANCE)


def verify_live(root, bundle, checkout, base, repo, fetch, clock):
    # Actions checks the public copy on the authorized origin, on the same runner
    # as the validated Linux build. The receipt step stays red on any mismatch.
    def current():
        validate_site_publication(root, clock())
        manifest = verify_bundle(bundle, clock())
        if manifest.get("purpose") != "site" or manifest["sourceCommit"] != base:
            raise PipelineError("CF_SOURCE_MISMATCH")
        require_same_site(repo, base, repo.fetch_main())
    current()
    validate_release(root, bundle, checkout, base, repo)
    # A push does not mean the new generation is already served. Probe the
    # small marker before fetching the site. Never use this as a receipt:
    # inspect_release still reads and verifies every file and the final marker.
    marker = "release-status.json"
    if fetch(marker)[0] != (checkout / "site" / marker).read_bytes():
        print("CF_LIVE_WAIT stage=marker", flush=True)
        raise PipelineError("CF_LIVE_BYTES_MISMATCH")
    inspect_release(root, checkout / "site", fetch)
    current()


def verify_after_push(root, bundle, checkout, base, repo, clock):
    """Retry only the read side. No dispatch, new commit, or mixed snapshots."""
    deadline = time.monotonic() + 180
    fetch = live_fetcher(deadline)
    delays = (5, 10, 15, 20, 25, 30, 30)
    for attempt in range(len(delays) + 1):
        if time.monotonic() >= deadline:
            raise PipelineError("CF_LIVE_TIMEOUT")
        try:
            verify_live(root, bundle, checkout, base, repo, fetch, clock)
        except PipelineError as error:
            if (str(error) not in {"CF_LIVE_UNAVAILABLE", "CF_LIVE_BYTES_MISMATCH"}
                    or attempt == len(delays) or time.monotonic() + delays[attempt] >= deadline):
                raise
            print(f"CF_LIVE_RETRY attempt={attempt + 1} code={error} wait={delays[attempt]}", flush=True)
            time.sleep(delays[attempt])
        else:
            if time.monotonic() >= deadline:
                raise PipelineError("CF_LIVE_TIMEOUT")
            print(f"CF_LIVE_VERIFIED attempt={attempt + 1}", flush=True)
            return


def inspect_release(root, site, fetch):
    collected = load_json(root / "data/collection-status.json")
    observed = {}
    def payload(name):
        raw, robots, mime = fetch(name)
        # Cache the actual HTTP bytes of the verified tree. Discovery can request
        # additional pages. Never refetch or substitute local bytes on a miss.
        observed[name] = (mime, raw)
        return raw, robots

    def response(name):
        if name not in observed:
            raise PipelineError("CF_SITE_RESPONSE_MISSING")
        mime, raw = observed[name]
        return Response(200, mime, raw.decode("utf-8"))

    count = cf.verify_public(site, payload)
    analytics = load_json(root / "config/analytics.json")
    checks = inspect_site(response, analytics["ga4_measurement_id"], site_url=cf.SITE)
    checks.update(inspect_current_snapshot(response, collected["collectedAt"], site_url=cf.SITE))
    if any(value != "READY" for value in checks.values()):
        raise PipelineError("CF_SITE_CHECK_FAILED")
    if payload("release-status.json")[0] != (site / "release-status.json").read_bytes():
        raise PipelineError("CF_GENERATION_UNCONFIRMED")
    return count


def audit_existing(root, checkout, repo, fetch):
    """Read-only post-publication evidence. Never a fresh publication receipt."""
    site = checkout / "site"
    source = load_json(site / "release-status.json").get("sourceCommit")
    if not valid_sha(source) or repo.run("merge-base", source, "HEAD").decode().strip() != source:
        raise PipelineError("CF_SOURCE_MISMATCH")
    data = load_json(root / "data/collection-status.json")
    if (digest(root / "data/products.json") != data["productsSha256"]
            or repo.run("diff", "--name-only", source, "HEAD", "--", "data/products.json",
                        "data/collection-status.json", "data/editorial.json", "config/analytics.json")):
        raise PipelineError("CF_SOURCE_MISMATCH")
    # Validate the shipped file set and its original writer's hashes in lieu
    # of creating a new publication bundle. Retain the original source SHA.
    fingerprint = validate_tree(root, cf.paths_in(site), checkout, source, repo)
    count = inspect_release(root, site, fetch)
    if fingerprint != digest(checkout / PROVENANCE):
        raise PipelineError("CF_RELEASE_PROVENANCE_INVALID")
    print(f"CF_AUDIT_ONLY count={count} source={source} digest={fingerprint}")


def verified_run(api, now, fingerprint, writer):
    start = datetime.combine(now.astimezone(JST).date(), day_time.min, JST)
    query = urlencode({"branch": "main", "created": ">=" + start.astimezone(timezone.utc).isoformat()})
    workflow = "cloudflare-preview-release.yml"
    runs = api.get("actions/workflows/" + workflow + "/runs?" + query + "&per_page=100")["workflow_runs"]
    if len(runs) >= 100:
        raise PipelineError("PUBLICATION_STATE_PAGINATION_LIMIT")
    # Most recent matching observation wins. A newer failed/in-flight check
    # supersedes an earlier success. Config pushes and verify-only cannot attest.
    observations = []
    sealed = False
    for run in runs:
        if (run.get("path") != ".github/workflows/" + workflow or run.get("head_branch") != "main"
                or run.get("event") not in {"schedule", "workflow_dispatch"} or type(run.get("id")) is not int
                or timestamp(run["created_at"]).astimezone(JST).date() != start.date()):
            continue
        jobs = api.get(f"actions/runs/{run['id']}/jobs?filter=latest&per_page=100")
        if jobs["total_count"] > 100:
            raise PipelineError("PUBLICATION_STATE_PAGINATION_LIMIT")
        for job in jobs["jobs"]:
            if job.get("name") != "release":
                continue
            for step in job.get("steps", []):
                if (run["id"] == writer and step.get("name") == "Cloudflare bundle " + fingerprint
                        and step.get("conclusion") == "success"):
                    sealed = True
                if step.get("name") == "Cloudflare live " + fingerprint and step.get("started_at"):
                    started = timestamp(step["started_at"])
                    outcome = step.get("conclusion")
                    if outcome == "success":
                        finished = timestamp(step.get("completed_at"))
                        if not (start <= started <= finished <= now):
                            raise PipelineError("CF_RELEASE_PROVENANCE_INVALID")
                    observations.append((started, run["id"], outcome))
    if sealed and observations:
        _, run_id, outcome = max(observations, key=lambda row: row[:2])
        if outcome == "success":
            return run_id
    return None


def observe(root, bundle, destination, base, repo, api, clock, pause):
    generation = load_json(root / "data/collection-status.json")
    # The normal 06:50 check precedes the 06:55 Actions writer. Only reads
    # are repeated. Later recovery triggers can reconcile without a dispatch.
    deadline = time.monotonic() + 720
    fingerprint = checked_tip = writer = None
    for attempt in range(13):
        repo.run("fetch", "--no-tags", "origin", RELEASE_REF)
        tip = repo.run("rev-parse", "FETCH_HEAD").decode("ascii").strip()
        if not valid_sha(tip):
            raise PipelineError("CF_RELEASE_PROVENANCE_INVALID")
        if checked_tip is not None and tip != checked_tip:
            raise PipelineError("CF_SOURCE_MISMATCH")
        if fingerprint is None:
            status = parse_json(repo.run("show", tip + ":site/release-status.json"))
            if isinstance(status, dict) and status.get("collectedAt") == generation["collectedAt"]:
                repo.archive(tip, destination)
                require_same_site(repo, base, repo.fetch_main())
                fingerprint = validate_release(root, bundle, destination, base, repo)
                writer = load_json(destination / PROVENANCE)["runId"]
                checked_tip = tip
        if fingerprint is not None:
            run_id = verified_run(api, clock(), fingerprint, writer)
            if run_id is not None:
                remote = repo.run("ls-remote", "origin", RELEASE_REF).decode("ascii").split()
                if remote != [tip, RELEASE_REF]:
                    raise PipelineError("CF_SOURCE_MISMATCH")
                return run_id
        if attempt == 12 or time.monotonic() + 60 > deadline:
            break
        pause(60)
    raise PipelineError("CF_GENERATION_UNCONFIRMED")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["target", "provenance", "verify", "fingerprint", "audit-existing"])
    parser.add_argument("--directory", type=Path)
    parser.add_argument("--source")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--bundle", type=Path)
    args = parser.parse_args()
    if args.command == "target":
        print("cloudflare" if official(Path.cwd()) else "github")
    elif args.command == "fingerprint":
        print(digest(args.directory / PROVENANCE))
    elif args.command == "audit-existing":
        root = Path.cwd()
        if not official(root):
            raise PipelineError("CF_PRODUCTION_DISABLED")
        audit_existing(root, args.directory, GitRepository(root), live_fetcher())
    elif args.command == "verify":
        root = Path.cwd()
        if not official(root):
            raise PipelineError("CF_PRODUCTION_DISABLED")
        verify_after_push(root, args.bundle, args.directory, args.source, GitRepository(root),
                          lambda: datetime.now(timezone.utc))
    else:
        write_provenance(args.directory, args.source, os.environ["GITHUB_RUN_ID"], args.output)


if __name__ == "__main__":
    main()
