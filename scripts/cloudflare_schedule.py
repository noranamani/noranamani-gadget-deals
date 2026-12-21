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


def decide(root, checkout, env, repo, branch, clock, live):
    if (env.get("GITHUB_EVENT_NAME") != "schedule"
            or env.get("GITHUB_REF") != "refs/heads/main"
            or env.get("GITHUB_REPOSITORY") != "noranamani/noranamani-gadget-deals"
            or not receipt.official(root)):
        raise PipelineError("CF_SCHEDULE_INVALID")
    if not expired_today(root, clock()):
        # The regular prepare, verify-current and live gates still run independently.
        return "prepare"

    before = pinned_refs(repo, branch)
    # Requires the same product generation, unchanged inputs, the original manifest
    # and a byte-for-byte match on the deployed origin. No daily success inference.
    receipt.audit_existing(root, checkout, repo, live())
    if before != pinned_refs(repo, branch) or not expired_today(root, clock()):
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
        text = ("CF_SCHEDULE_AUDIT_ONLY: PRODUCTS_STALE_OR_FUTURE blocked new publication. "
                "Existing same-day files verified. No deploy, new receipt or daily completion.")
        print(text)
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as summary:
            print(text, file=summary)
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
        print("mode=" + mode, file=output)


if __name__ == "__main__":
    main()
