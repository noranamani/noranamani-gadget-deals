"""One-time migration of an already-published immutable site, not a daily update."""
from __future__ import annotations

import argparse
import shutil
from datetime import datetime, timezone
from pathlib import Path

import cloudflare_preview as cf
from affiliate_continuity import DECEMBER_MODE
from pipeline_common import PipelineError, load_json, timestamp
from publication_pipeline import verify_bundle

SOURCE = "f3077bdeb762d10718f8f5478e24706611e704e7"
RUN_ID = 47210880874

def migrate(root, historical, bundle, output, previous, now):
    # Only the originally published artifact and source are eligible. Historical
    # validation uses its actual preparedAt, never a fabricated current timestamp.
    if previous != {"schemaVersion": 1, "mode": "setup"}:
        raise PipelineError("MIGRATION_ALREADY_HAS_DATA")
    manifest = load_json(bundle / "publication-manifest.json")
    prepared = timestamp(manifest["preparedAt"])
    if prepared > now:
        raise PipelineError("MIGRATION_FUTURE_ARTIFACT")
    checked = verify_bundle(bundle, prepared)
    if checked["sourceCommit"] != SOURCE or checked.get("purpose") != "site":
        raise PipelineError("MIGRATION_ARTIFACT_WRONG_SOURCE")
    status = load_json(historical / "data/collection-status.json")
    # This fixed, pre-notice source can never contain a December 15 consent.
    if status.get('affiliateVerificationMode') == DECEMBER_MODE:
        raise PipelineError('MIGRATION_NEWER_CONSENT_FORBIDDEN')
    if timestamp(status["affiliateVerificationExpiresAt"]) <= now:
        raise PipelineError("AFFILIATE_CONFIRMATION_REQUIRED")
    cfg = cf.config(root)
    if not cfg["enabled"] or cfg["mode"] != "preview":
        raise PipelineError("MIGRATION_PREVIEW_REQUIRED")
    # Only copy migration settings into the isolated original checkout.
    for name in ("cloudflare-publication.json", "rakuten-campaign-banners.json"):
        shutil.copyfile(root / "config" / name, historical / "config" / name)
    if not cf.prepare(historical, bundle, output, previous, SOURCE, prepared):
        raise PipelineError("MIGRATION_NOT_PREPARED")
    print("MIGRATION_SNAPSHOT_READY: original collectedAt preserved; no daily receipt")

def main():
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("root", "historical", "bundle", "output", "previous"):
        p.add_argument("--" + name, type=Path, required=True)
    a = p.parse_args()
    migrate(a.root.resolve(), a.historical.resolve(), a.bundle.resolve(), a.output.resolve(),
            load_json(a.previous), datetime.now(timezone.utc))

if __name__ == "__main__":
    main()
