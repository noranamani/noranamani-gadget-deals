"""Delayed same-day schedule: inspection alone must never mint a receipt."""
import os
import unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import Mock, patch

import cloudflare_schedule as guard
import test_windows_pipeline as fixtures
from pipeline_common import PipelineError, digest, write_json

MAIN, RELEASE = "a" * 40, "b" * 40
ENV = {"GITHUB_EVENT_NAME": "schedule", "GITHUB_REF": "refs/heads/main",
       "GITHUB_REPOSITORY": "noranamani/noranamani-gadget-deals"}
LATE = fixtures.SUNDAY.replace(hour=11, minute=0)
WORKFLOW = ".github/workflows/cloudflare-preview-release.yml"


class ScheduleTests(unittest.TestCase):
    def setUp(self):
        f = self.fixture = fixtures.PublicationTests("test_matching_generation_ready")
        f.setUp()
        self.addCleanup(f.tearDown)
        self.root, self.checkout = f.root, f.base / "release"
        write_json(f.root / "config/cloudflare-publication.json",
                   dict(enabled=True, affiliateSiteRegistered=True,
                        mode="production", siteUrl=guard.receipt.cf.SITE))
        self.repo, self.branch, self.live = Mock(), Mock(), Mock()
        self.repo.remote_tip.return_value = MAIN
        self.repo.run.side_effect = lambda cmd, *a: {
            "rev-parse": MAIN.encode(), "status": b"",
            "ls-remote": (RELEASE + " " + guard.receipt.RELEASE_REF).encode()}[cmd]
        self.branch.run.side_effect = lambda cmd, *a: RELEASE.encode() if cmd == "rev-parse" else b""
        audit = patch.object(guard.receipt, "audit_existing")
        self.audit = audit.start()
        self.addCleanup(audit.stop)

    def choose(self, now=LATE, env=ENV, clock=None):
        return guard.decide(self.root, self.checkout, env, self.repo, self.branch,
                            clock or (lambda: now), self.live)

    def test_fresh_including_three_hours_keeps_all_existing_gates(self):
        for now in (fixtures.SUNDAY, LATE.replace(hour=9, minute=10)):
            self.assertEqual(self.choose(now), "prepare")
        self.repo.run.assert_not_called()
        self.audit.assert_not_called()
        self.live.assert_not_called()

    def published_marker(self, changes=b"scripts/run_windows_daily.py\0", **overrides):
        current = guard.load_json(self.root / "data/collection-status.json")
        value = dict(mode="production", schemaVersion=1, sourceCommit="c"*40,
                     collectedAt=current["collectedAt"], productsSha256=current["productsSha256"])
        value.update(overrides)
        write_json(self.checkout / "site/release-status.json", value)
        self.paths = changes
        def run(cmd, *args):
            if cmd == "diff":
                self.assertEqual(args, ("--no-renames", "--name-only", "-z", value["sourceCommit"], MAIN, "--"))
                return self.paths
            return {"rev-parse": MAIN.encode(), "status": b"",
                    "ls-remote": (RELEASE + " " + guard.receipt.RELEASE_REF).encode()}[cmd]
        self.repo.run.side_effect = run

    def test_fresh_same_generation_after_recovery_fix_only_audits_original(self):
        self.published_marker(b"\0".join(sorted(guard.RECOVERY_ONLY))+b"\0")
        self.assertEqual(self.choose(fixtures.SUNDAY), "audit_only")
        self.audit.assert_called_once_with(self.root, self.checkout, self.repo, self.live.return_value)
        self.assertEqual(self.repo.remote_tip.call_count, 2)

    def test_other_changes_and_new_generations_keep_normal_gates(self):
        for path in (b"data/history.json", b"config/site.json", b"scripts/build_site.py",
                     b"scripts/cloudflare_receipt.py", b"scripts/run_windows_update.py.bak",
                     b".github/workflows/cloudflare-preview-release.yml"):
            self.published_marker(b"scripts/cloudflare_schedule.py\0"+path+b"\0")
            self.assertEqual(self.choose(fixtures.SUNDAY), "prepare")
        for values in (dict(sourceCommit=MAIN), dict(collectedAt=LATE.isoformat()),
                       dict(mode="preview"), dict(sourceCommit="bad"), dict(productsSha256="f"*64)):
            self.published_marker(**values)
            self.assertEqual(self.choose(fixtures.SUNDAY), "prepare")
        self.audit.assert_not_called()

    def test_fresh_maintenance_never_masks_a_bad_receipt_or_live_copy(self):
        self.published_marker()
        for issue in ("CF_SOURCE_MISMATCH", "CF_LIVE_BYTES_MISMATCH", "CF_RELEASE_PROVENANCE_INVALID"):
            self.audit.side_effect = PipelineError(issue)
            with self.assertRaisesRegex(PipelineError, issue):
                self.choose(fixtures.SUNDAY)

    def test_fresh_audit_rechecks_heads_and_inputs(self):
        self.published_marker()
        self.repo.remote_tip.side_effect = [MAIN, "d"*40]
        with self.assertRaisesRegex(PipelineError, "SOURCE_CHANGED"):
            self.choose(fixtures.SUNDAY)
        self.repo.remote_tip.side_effect = None
        self.audit.side_effect = lambda *args: setattr(self, "paths", b"data/products.json\0")
        with self.assertRaisesRegex(PipelineError, "SOURCE_CHANGED"):
            self.choose(fixtures.SUNDAY)

    def test_late_boundary_and_both_observed_delays_only_inspect(self):
        before = {p: digest(p) for p in (self.root/"data").glob("*.json")}
        for now in (LATE.replace(hour=9, minute=10, second=1), LATE.replace(hour=10, minute=24), LATE):
            self.assertEqual(self.choose(now), "audit_only")
        self.assertEqual(self.audit.call_count, 3)
        self.audit.assert_called_with(self.root, self.checkout, self.repo, self.live.return_value)
        self.assertEqual(before, {p: digest(p) for p in before})

    def test_different_event_and_preview_cannot_enter(self):
        for change in (dict(GITHUB_EVENT_NAME="workflow_dispatch"), dict(GITHUB_EVENT_NAME="push"),
                       dict(GITHUB_REF="refs/heads/test"), dict(GITHUB_REPOSITORY="other/repo")):
            with self.assertRaises(PipelineError):
                self.choose(env={**ENV, **change})
        with patch.object(guard.receipt, "official", return_value=False), self.assertRaises(PipelineError):
            self.choose()
        self.live.assert_not_called()

    def test_previous_day_future_or_early_collection_stops(self):
        for now in (LATE + timedelta(days=1), LATE.replace(hour=6, minute=9)):
            with self.assertRaisesRegex(PipelineError, "PRODUCTS_STALE_OR_FUTURE"):
                self.choose(now)
        early = LATE.replace(hour=6, minute=9).isoformat()
        self.fixture.edit("products.json", updatedAt=early)
        self.fixture.edit("collection-status.json", collectedAt=early,
                          productsSha256=digest(self.root/"data/products.json"))
        with self.assertRaisesRegex(PipelineError, "PRODUCTS_STALE_OR_FUTURE"):
            self.choose()
        self.live.assert_not_called()

    def test_ended_approval_and_bad_price_evidence_fail_closed(self):
        self.fixture.edit("collection-status.json", affiliateVerificationExpiresAt=LATE.isoformat())
        with self.assertRaisesRegex(PipelineError, "AFFILIATE_CONFIRMATION_REQUIRED"):
            self.choose()
        self.fixture.edit("collection-status.json", historySha256="0" * 64)
        with self.assertRaisesRegex(PipelineError, "COLLECTION_GENERATION_MISMATCH"):
            self.choose()
        self.live.assert_not_called()

    def test_changed_heads_or_dirty_tree_not_accepted(self):
        self.repo.remote_tip.side_effect = [MAIN, "d" * 40]
        with self.assertRaisesRegex(PipelineError, "SOURCE_CHANGED"):
            self.choose()
        self.repo.remote_tip.side_effect = None
        self.branch.run.side_effect = lambda cmd, *a: b"c" * 40 if cmd == "rev-parse" else b""
        with self.assertRaisesRegex(PipelineError, "SOURCE_CHANGED"):
            self.choose()
        self.branch.run.side_effect = lambda cmd, *a: RELEASE.encode() if cmd == "rev-parse" else b"M site/index.html"
        with self.assertRaisesRegex(PipelineError, "SOURCE_CHANGED"):
            self.choose()
        self.assertEqual(self.audit.call_count, 1)

    def test_missing_receipt_http_errors_clock_change_and_rollover(self):
        for error in ("CF_GENERATION_UNCONFIRMED", "CF_RELEASE_PROVENANCE_INVALID",
                      "CF_LIVE_BYTES_MISMATCH", "CF_SITE_CHECK_FAILED", "CF_LIVE_UNAVAILABLE"):
            self.audit.side_effect = PipelineError(error)
            with self.assertRaisesRegex(PipelineError, error):
                self.choose()
        self.audit.side_effect = None
        for end in (LATE + timedelta(days=1), fixtures.SUNDAY):
            with self.assertRaises(PipelineError):
                self.choose(clock=Mock(side_effect=[LATE, end]))

    def test_workflow_separates_writes_and_windows_proof(self):
        wf = (Path(__file__).resolve().parents[1] / WORKFLOW).read_text(encoding="utf-8")
        audit, rest = wf.split("id: scheduled", 1)[1].split("      - name: Apply approved non-price", 1)
        self.assertIn("github.event_name == 'schedule'", audit)
        self.assertIn("steps.config.outputs.target == 'cloudflare'", audit)
        self.assertIn("scripts/cloudflare_schedule.py", audit)
        for text in ("git push", "Cloudflare bundle", "Cloudflare live", "provenance", "verify-current"):
            self.assertNotIn(text, audit)
        release = rest.split("      - name: Prepare and publish", 1)[1]
        self.assertIn("github.event_name != 'schedule' || steps.config.outputs.target != 'cloudflare' || "
                      "steps.scheduled.outputs.mode == 'prepare'", release.split("id: release", 1)[0])
        self.assertIn("steps.release.outputs.sealed != ''", release)
        self.assertIn("steps.release.outcome == 'success'", release)
        self.assertIn("steps.fingerprint.outcome == 'success'", release)
        api = Mock()
        run = dict(id=21, created_at=LATE.isoformat(), head_branch="main", event="schedule", path=WORKFLOW)
        steps = [dict(name="Check delayed production schedule", conclusion="success"),
                 dict(name="Cloudflare bundle ", conclusion="skipped"),
                 dict(name="Cloudflare live ", conclusion="skipped")]
        api.get.side_effect = [dict(workflow_runs=[run]), dict(total_count=1, jobs=[dict(name="release", steps=steps)])]
        self.assertIsNone(guard.receipt.verified_run(api, LATE, "0" * 64, 21))

    def test_output_only_after_successful_inspection(self):
        output, summary = self.fixture.base / "output", self.fixture.base / "summary"
        with patch.dict(os.environ, {**ENV, "GITHUB_OUTPUT": str(output), "GITHUB_STEP_SUMMARY": str(summary)}), \
             patch("sys.argv", ["guard", "--directory", str(self.checkout)]), \
             patch.object(guard, "decide", side_effect=[PipelineError("BAD"), "audit_only"]):
            with self.assertRaises(PipelineError):
                guard.main()
            self.assertFalse(output.exists() or summary.exists())
            guard.main()
        self.assertEqual(output.read_text(encoding="utf-8"), "mode=audit_only\n")
        self.assertIn("No deploy", summary.read_text(encoding="utf-8"))
