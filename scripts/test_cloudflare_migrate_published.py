from datetime import datetime, timedelta, timezone
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import cloudflare_migrate_published as m
from pipeline_common import PipelineError, write_json

class PublishedMigrationTests(unittest.TestCase):
    def test_already_released_refuses_before_io(self):
        with self.assertRaisesRegex(PipelineError, "MIGRATION_ALREADY_HAS_DATA"):
            m.migrate(None, None, None, None, {"mode": "preview"}, datetime.now(timezone.utc))

    def test_immutable_old_artifact_preserves_original_time_and_current_expiry(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            root, old, bundle, output = (base / n for n in ("root", "old", "bundle", "out"))
            now = datetime(2026, 12, 4, 5, tzinfo=timezone.utc)
            prepared = now - timedelta(hours=7)
            manifest = {"preparedAt": prepared.isoformat(), "sourceCommit": m.SOURCE, "purpose": "site"}
            write_json(bundle / "publication-manifest.json", manifest)
            write_json(old / "data/collection-status.json", {"affiliateVerificationExpiresAt": (now+timedelta(days=1)).isoformat()})
            for name in ("cloudflare-publication.json", "rakuten-campaign-banners.json"):
                write_json(root / "config" / name, {})
                write_json(old / "config" / name, {})
            previous = {"schemaVersion": 1, "mode": "setup"}
            with patch.object(m, "verify_bundle", return_value=manifest) as verify, patch.object(m.cf, "config", return_value={"enabled": True, "mode": "preview"}), patch.object(m.cf, "prepare", return_value=True) as prepare:
                m.migrate(root, old, bundle, output, previous, now)
                verify.assert_called_once_with(bundle, prepared)
                prepare.assert_called_once_with(old, bundle, output, previous, m.SOURCE, prepared)
                write_json(old / "data/collection-status.json", {
                    "affiliateVerificationMode": m.DECEMBER_MODE,
                    "affiliateVerificationExpiresAt": "2027-01-06T15:00:00+00:00"})
                with self.assertRaisesRegex(PipelineError, "MIGRATION_NEWER_CONSENT_FORBIDDEN"):
                    m.migrate(root, old, bundle, output, previous, now)
                self.assertEqual(prepare.call_count, 1)
                write_json(old / "data/collection-status.json", {"affiliateVerificationExpiresAt": now.isoformat()})
                with self.assertRaisesRegex(PipelineError, "AFFILIATE_CONFIRMATION_REQUIRED"):
                    m.migrate(root, old, bundle, output, previous, now)
