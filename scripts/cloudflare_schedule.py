"""Choose a production schedule's next step. No publish or receipt writer here."""
import argparse
import os
from datetime import datetime, timedelta
from pathlib import Path

import cloudflare_receipt as receipt
from git_pipeline import GitRepository, valid_sha
from pipeline_common import JST, PipelineError, load_json, timestamp
from publication_pipeline import validate_site_publication


def expired_today(root, now):
    # Run the existing validator at the real time, including continuity and expiry.
    # Only an old (never future) collection from today's usual window can be audited.
    try:
        validate_site_publication(root, now)
    except PipelineError as error:
        if str(error) != "PRODUCTS_STALE_OR_FUTURE":
            raise
        collected = timestamp(load_json(root / "data/collection-status.json")["collectedAt"]).astimezone(JST)
        if (collected.date() != now.astimezone(JST).date()
                or (collected.hour, collected.minute) < (6, 10)
                or now - collected <= timedelta(hours=3)):
            raise
        return True
    return False


def pinned_refs(repo, branch):
    main = repo.run("rev-parse", "HEAD").decode("ascii").strip()
    tip = branch.run("rev-parse", "HEAD").decode("ascii").strip()
    remote = repo.run("ls-remote", "origin", receipt.RELEASE_REF).decode("ascii").split()
    if (not valid_sha(main) or not valid_sha(tip) or repo.remote_tip() != main
            or remote != [tip, receipt.RELEASE_REF]
            or repo.run("status", "--porcelain") or branch.run("status", "--porcelain")):
        raise PipelineError("CF_SCHEDULE_SOURCE_CHANGED")
    return main, tip


# These files have no role in rendering a page. Never use an allowlist
# to authorize a new deployment or attest a newer source as the writer.
RECOVERY_ONLY = {
    b"scripts/run_windows_daily.py", b"scripts/run_windows_update.py",
    b"scripts/test_late_recovery.py", b"scripts/test_recovery_state.py",
    b"scripts/cloudflare_schedule.py", b"scripts/test_cloudflare_schedule.py",
    b"operations/windows-recovery-design.md",
}


def maintenance_only(root, checkout, repo):
    marker = checkout / "site/release-status.json"
    if not marker.is_file():
        return False
    published = load_json(marker)
    current = load_json(root / "data/collection-status.json")
    if (not isinstance(published, dict) or published.get("mode") != "production"
            or not valid_sha(published.get("sourceCommit"))
            or published.get("collectedAt") != current["collectedAt"]
            or published.get("productsSha256") != current["productsSha256"]):
        return False
    source = published["sourceCommit"]
    head = repo.run("rev-parse", "HEAD").decode("ascii").strip()
    if not valid_sha(head) or source == head:
        return False
    paths = repo.run("diff", "--no-renames", "--name-only", "-z", source, head, "--")
    return bool(paths) and paths.endswith(b"\0") and set(paths[:-1].split(b"\0")) <= RECOVERY_ONLY


def decide(root, checkout, env, repo, branch, clock, live):
    if (env.get("GITHUB_EVENT_NAME") != "schedule"
            or env.get("GITHUB_REF") != "refs/heads/main"
            or env.get("GITHUB_REPOSITORY") != "noranamani/noranamani-gadget-deals"
            or not receipt.official(root)):
        raise PipelineError("CF_SCHEDULE_INVALID")
    expired = expired_today(root, clock())
    if not expired and not maintenance_only(root, checkout, repo):
        # The regular prepare, verify-current and live gates still run independently.
        return "prepare"

    before = pinned_refs(repo, branch)
    # Requires the same product generation, unchanged inputs, the original manifest
    # and a byte-for-byte match on the deployed origin. No daily success inference.
    receipt.audit_existing(root, checkout, repo, live())
    if (before != pinned_refs(repo, branch)
            or (not expired_today(root, clock()) and
                (expired or not maintenance_only(root, checkout, repo)))):
        raise PipelineError("CF_SCHEDULE_SOURCE_CHANGED")
    return "audit_only"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--directory", required=True, type=Path)
    args = parser.parse_args()
    root = Path.cwd()
    mode = decide(root, args.directory, os.environ, GitRepository(root), GitRepository(args.directory),
                  lambda: datetime.now(JST), receipt.live_fetcher)
    if mode == "audit_only":
        text = ("CF_SCHEDULE_AUDIT_ONLY: Same-day read-only inspection. "
                "Existing same-day files verified. No deploy, new receipt or daily completion.")
        print(text)
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as summary:
            print(text, file=summary)
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
        print("mode=" + mode, file=output)


if __name__ == "__main__":
    main()
