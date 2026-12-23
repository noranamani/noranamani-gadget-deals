"""Offline destination, artifact and release observation regressions."""
import shutil
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock, patch

import cloudflare_preview as preview
import cloudflare_receipt as receipt
import test_live_tools as live_fixtures
from check_live_tools import FILES, SITE_URL, public_url
from pipeline_common import PipelineError, digest, write_json

BASE = "a" * 40
GEN = "b" * 64
STAMP = "2026-12-04T06:10:00+09:00"
NOW = datetime.fromisoformat("2026-12-04T07:01:00+09:00")
WORKFLOW = ".github/workflows/cloudflare-preview-release.yml"


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.checkout = self.root / "checkout"
        self.site = self.checkout / "site"
        self.bundle = self.root / "bundle"
        generation = {"collectedAt": STAMP, "productsSha256": GEN}
        self.status = {"schemaVersion": 1, "mode": "production", "sourceCommit": BASE, **generation}
        write_json(self.root / "data/collection-status.json", generation)
        write_json(self.root / "config/analytics.json", {"ga4_measurement_id": live_fixtures.ID})
        rows = live_fixtures.LiveReadinessTests.fresh_source(STAMP)
        self.mime = {}
        for name in preview.REQUIRED | {"comparison-example.html"}:
            page = self.site / name
            page.parent.mkdir(parents=True, exist_ok=True)
            if name in rows:
                data = rows[name].body.replace(SITE_URL, preview.SITE)
                for tool in FILES[:3]:
                    data = data.replace(preview.SITE + "/" + tool, public_url(preview.SITE, tool))
                self.mime[name] = rows[name].mime
            elif name.endswith(".html"):
                data = '<link rel="canonical" href="' + public_url(preview.SITE, name) + '">'
            else:
                data = "fixture"
            page.write_text(data, encoding="utf-8")
        shutil.copytree(self.site, self.bundle / "docs")
        (self.site / "_headers").write_bytes(b"/release-status.json\n  X-Robots-Tag: noindex\n")
        write_json(self.site / "release-status.json", self.status)
        self.proof = self.checkout / receipt.PROVENANCE
        receipt.write_provenance(self.site, BASE, "71", self.proof)
        self.repo = Mock()
        self.repo.fetch_main.return_value = BASE

    def fetch(self, name):
        return (self.site / name).read_bytes(), "", self.mime.get(name, "text/html")

    def validate(self):
        return receipt.validate_release(self.root, self.bundle, self.checkout, BASE, self.repo)

    def test_modes_and_rollback(self):
        path = self.root / "config/cloudflare-publication.json"
        for enabled in (False, True):
            write_json(path, {"mode": "preview", "enabled": enabled, "siteUrl": preview.SITE,
                              "affiliateSiteRegistered": enabled})
            self.assertFalse(receipt.official(self.root))
        with patch.object(preview, "config", return_value={"mode": "production", "enabled": True}):
            self.assertTrue(receipt.official(self.root))
        with patch.object(preview, "config", return_value={"mode": "production", "enabled": False}):
            with self.assertRaises(PipelineError):
                receipt.official(self.root)

    def test_release_file_set_and_manifest_match(self):
        self.assertEqual(self.validate(), digest(self.proof))
        (self.site / "comparison-example.html").write_bytes(b"changed")
        with self.assertRaisesRegex(PipelineError, "PROVENANCE"):
            self.validate()

    def test_setup_preview_stale_and_wrong_products_are_never_receipts(self):
        for bad in ({"mode": "setup"}, {"mode": "preview"}, {"collectedAt": "2026-12-03T06:10:00+09:00"},
                    {"productsSha256": "f" * 64}):
            with self.subTest(bad=list(bad)):
                write_json(self.site / "release-status.json", {**self.status, **bad})
                with self.assertRaisesRegex(PipelineError, "GENERATION"):
                    self.validate()

    def test_missing_page_is_sealed_and_checked_but_not_a_search_page(self):
        from missing_page import CONTENT
        (self.bundle / "docs/404.html").write_bytes(CONTENT)
        with self.assertRaisesRegex(PipelineError, "PROVENANCE"):
            self.validate()
        (self.site / "404.html").write_bytes(CONTENT)
        receipt.write_provenance(self.site, BASE, "71", self.proof)
        self.assertEqual(self.validate(), digest(self.proof))
        self.live(self.fetch)
        with self.assertRaisesRegex(PipelineError, "CF_LIVE_BYTES_MISMATCH"):
            self.live(lambda n: self.fetch("index.html" if n == "404.html" else n))
        (self.site / "404.html").write_bytes(b"changed")
        with self.assertRaisesRegex(PipelineError, "PROVENANCE"):
            self.validate()

    def test_missing_page_requires_direct_404_other_routes_still_require_200(self):
        from email.message import Message
        from io import BytesIO
        from urllib.error import HTTPError
        from missing_page import CONTENT, PROBE
        target = preview.SITE + PROBE
        def error(status=404, url=target, mime="text/html"):
            headers = Message()
            headers["Content-Type"] = mime
            return HTTPError(url, status, "status", headers, BytesIO(CONTENT))
        opener = Mock()
        with patch.object(receipt.urllib.request, "build_opener", return_value=opener):
            fetch = receipt.live_fetcher()
            opener.open.side_effect = error()
            self.assertEqual(fetch("404.html"), (CONTENT, "", "text/html"))
            self.assertEqual(opener.open.call_args.args[0].full_url, target)
            for name, response in [("index.html", error()), ("404.html", error(403)),
                                   ("404.html", error(url=target + "/")),
                                   ("404.html", error(mime="text/plain"))]:
                with self.subTest(name=name), self.assertRaises(PipelineError):
                    opener.open.side_effect = response
                    fetch(name)
                response.close()
            opener.open.side_effect = None
            opener.open.return_value = error(200)
            with self.assertRaisesRegex(PipelineError, "CF_LIVE_BYTES_MISMATCH"):
                fetch("404.html")
        self.assertIn(b'content="noindex,follow"', CONTENT)
        self.assertNotRegex(CONTENT, b"<script|canonical|googletagmanager|rakuten|http-equiv")

    def test_note_only_ancestor_allowed_site_change_refused(self):
        other = "c" * 40
        self.repo.run.side_effect = [BASE.encode(), b"", BASE.encode(), b"scripts/build_site.py", b"d" * 40]
        receipt.require_same_site(self.repo, BASE, other)
        with self.assertRaisesRegex(PipelineError, "SOURCE"):
            receipt.require_same_site(self.repo, BASE, other)
        with self.assertRaisesRegex(PipelineError, "SOURCE"):
            receipt.require_same_site(self.repo, BASE, other)

    def live(self, fetch):
        with patch.object(receipt, "validate_site_publication"), patch.object(receipt, "verify_bundle",
                return_value={"purpose": "site", "sourceCommit": BASE}):
            receipt.verify_live(self.root, self.bundle, self.checkout, BASE, self.repo, fetch, lambda: NOW)

    def test_full_production_http_or_stop_before_production_seo_support(self):
        if hasattr(preview, "PRODUCTION_HEADERS"):
            self.live(self.fetch)
            def damaged(name):
                return (b"old", "", "text/html") if name == "comparison-example.html" else self.fetch(name)
            with self.assertRaisesRegex(PipelineError, "LIVE_BYTES"):
                self.live(damaged)
            def indexed(name):
                raw, _, mime = self.fetch(name)
                return raw, "noindex", mime
            with self.assertRaisesRegex(PipelineError, "NOINDEX"):
                self.live(indexed)
        else:
            with self.assertRaisesRegex(PipelineError, "HEADERS"):
                self.live(self.fetch)

    def after_push(self, fetch, sleep, now, guard=None):
        with patch.object(receipt, "validate_site_publication", side_effect=guard), \
                patch.object(receipt, "verify_bundle", return_value={"purpose": "site", "sourceCommit": BASE}), \
                patch.object(receipt, "live_fetcher", return_value=fetch) as factory, \
                patch.object(receipt.time, "monotonic", side_effect=now), \
                patch.object(receipt.time, "sleep", side_effect=sleep), patch("builtins.print"):
            receipt.verify_after_push(self.root, self.bundle, self.checkout, BASE, self.repo, lambda: NOW)
            factory.assert_called_once_with(180)

    def test_delayed_marker_reads_no_assets_until_current_and_rechecks_every_file(self):
        seen, waits = [], []
        def lag(name):
            seen.append(name)
            if sum(waits) < 45:
                return b"previous", "", "application/json"
            return self.fetch(name)
        self.after_push(lag, waits.append, lambda: sum(waits))
        self.assertEqual(waits, [5, 10, 15, 20])
        self.assertEqual(seen[:5], ["release-status.json"] * 5)
        self.assertEqual(set(seen[5:]), preview.paths_in(self.site) - {"_headers"})
        self.assertEqual(seen.count("release-status.json"), 7)

    def test_edge_mix_restarts_validation_and_never_accepts_partial_or_permanent_mismatch(self):
        seen, waits = [], []
        def mixed(name):
            seen.append(name)
            if name == "comparison-example.html" and not waits:
                return b"earlier", "", "text/html"
            return self.fetch(name)
        self.after_push(mixed, waits.append, lambda: sum(waits))
        self.assertEqual(waits, [5])
        self.assertEqual(seen.count("comparison-example.html"), 2)
        waits.clear()
        with self.assertRaisesRegex(PipelineError, "CF_LIVE_BYTES_MISMATCH"):
            self.after_push(lambda n: (b"old", "", ""), waits.append, lambda: sum(waits))
        self.assertEqual((len(waits), sum(waits)), (7, 135))

    def test_shared_deadline_and_non_transient_errors_stop(self):
        waits = []
        with self.assertRaisesRegex(PipelineError, "CF_LIVE_TIMEOUT"):
            self.after_push(self.fetch, waits.append, iter([0, 0, 181]).__next__)
        for code in ("CF_PRODUCTION_NOINDEX_PRESENT", "CF_SOURCE_MISMATCH", "CF_LIVE_RESPONSE_INVALID",
                     "CF_GENERATION_UNCONFIRMED", "CF_LIVE_TIMEOUT", "PRODUCTS_STALE_OR_FUTURE"):
            with self.subTest(code=code), self.assertRaisesRegex(PipelineError, code):
                self.after_push(Mock(side_effect=PipelineError(code)), waits.append, lambda: 0)
        self.assertEqual(waits, [])

    def test_no_reuse_after_outage_or_lapsed_approval(self):
        waits = []
        def interrupted(name):
            if not waits:
                raise PipelineError("CF_LIVE_UNAVAILABLE")
            return self.fetch(name)
        self.after_push(interrupted, waits.append, lambda: sum(waits))
        self.assertEqual(waits, [5])
        waits.clear()
        with self.assertRaisesRegex(PipelineError, "PRODUCTS_STALE_OR_FUTURE"):
            self.after_push(interrupted, waits.append, lambda: sum(waits),
                            [None, PipelineError("PRODUCTS_STALE_OR_FUTURE")])
        self.assertEqual(waits, [5])

    def advertise_planner(self, include=True):
        import build_site
        import charger_planner as planner
        home = self.site / "index.html"
        home.write_text(home.read_text(encoding="utf-8") + '<a href="charger-planner.html">W</a>', encoding="utf-8")
        xml = self.site / "sitemap.xml"
        xml.write_text(xml.read_text(encoding="utf-8").replace("</urlset>", "<url><loc>" +
                       preview.canonical_url(planner.FILENAME) + "</loc></url></urlset>"), encoding="utf-8")
        if include:
            with patch.object(build_site, "load", side_effect=[[], {"ga4_measurement_id": live_fixtures.ID}]):
                html = build_site.layout({"site_url": preview.SITE}, planner.TITLE,
                    planner.planner_page(set(), set()), planner.DESCRIPTION,
                    active_page="charger-planner", canonical_file=planner.FILENAME)
            (self.site / planner.FILENAME).write_text(html.replace(preview.SITE + "/" + planner.FILENAME,
                preview.canonical_url(planner.FILENAME)), encoding="utf-8")
            self.mime[planner.FILENAME] = "text/html"
        for page in self.site.iterdir():
            if page.suffix in (".html", ".xml"):
                shutil.copyfile(page, self.bundle / "docs" / page.name)
        receipt.write_provenance(self.site, BASE, "71", self.proof)

    def test_legacy_then_advertised_tool_one_fetch_each(self):
        self.live(self.fetch)
        self.advertise_planner()
        fetch = Mock(side_effect=self.fetch)
        self.live(fetch)
        self.assertEqual(sum(c.args == ("charger-planner.html",) for c in fetch.call_args_list), 1)

    def test_advertised_but_incomplete_is_a_controlled_failure(self):
        self.advertise_planner(False)
        with self.assertRaisesRegex(PipelineError, "CF_SITE_CHECK_FAILED"):
            self.live(self.fetch)

    def test_future_lookup_without_verified_response_is_a_controlled_failure(self):
        def inspect(get, *args, **kwargs):
            get("future-tool.html")
        with self.assertRaisesRegex(PipelineError, "CF_SITE_RESPONSE_MISSING"):
            with patch.object(receipt, "inspect_site", side_effect=inspect):
                self.live(self.fetch)

    def test_failed_fetch_is_not_replaced_with_local_file(self):
        self.advertise_planner()
        def fail(name):
            if name == "charger-planner.html":
                raise PipelineError("CF_LIVE_UNAVAILABLE")
            return self.fetch(name)
        with self.assertRaisesRegex(PipelineError, "CF_LIVE_UNAVAILABLE"):
            self.live(fail)

    def test_audit_requires_same_generation_and_hashes(self):
        self.repo.run.side_effect = [BASE.encode(), b"", BASE.encode(), b"data/products.json"]
        with patch.object(receipt, "digest", side_effect=lambda p: GEN if p.name == "products.json" else digest(p)):
            with patch("builtins.print") as report:
                receipt.audit_existing(self.root, self.checkout, self.repo, self.fetch)
                self.assertIn("CF_AUDIT_ONLY", report.call_args.args[0])
            with self.assertRaisesRegex(PipelineError, "SOURCE_MISMATCH"):
                receipt.audit_existing(self.root, self.checkout, self.repo, self.fetch)

    def test_receipt_requires_scheduled_writer_seal_and_latest_live_step(self):
        api = Mock()
        fp = self.validate()
        run = {"id": 71, "path": WORKFLOW, "event": "schedule", "head_branch": "main", "created_at": NOW.isoformat()}
        steps = [{"name": "Cloudflare bundle " + fp, "conclusion": "success"},
                 {"name": "Cloudflare live " + fp, "conclusion": "success", "started_at": NOW.isoformat(), "completed_at": NOW.isoformat()}]
        def get(path):
            if "/jobs?" not in path:
                return {"workflow_runs": [run]}
            return {"total_count": 1, "jobs": [{"name": "release", "steps": steps}]}
        api.get.side_effect = get
        self.assertEqual(receipt.verified_run(api, NOW, fp, 71), 71)
        self.assertIsNone(receipt.verified_run(api, NOW, fp, 72))
        self.assertIsNone(receipt.verified_run(api, NOW, "f" * 64, 71))
        for conclusion in ("failure", "skipped", None):
            steps[-1]["conclusion"] = conclusion
            self.assertIsNone(receipt.verified_run(api, NOW, fp, 71))
        steps[-1]["conclusion"] = "success"
        run["event"] = "push"
        self.assertIsNone(receipt.verified_run(api, NOW, fp, 71))
        api.dispatch.assert_not_called()

    def test_formal_editorial_wakeup_routes_only_to_cloudflare_publisher(self):
        import editorial_push_wakeup as wake
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "outputs"
            with patch("sys.argv", ["wakeup", "plan"]), patch.object(wake, "require_push_event", return_value=NOW), \
                    patch.object(wake, "official", return_value=True), patch.object(wake, "github_reader", return_value=Mock()), \
                    patch.object(wake, "run_plan", return_value=True) as plan, \
                    patch.dict(wake.os.environ, {"GITHUB_OUTPUT": str(output)}):
                self.assertEqual(wake.main(), 0)
                self.assertTrue(plan.call_args.kwargs["cloudflare"])
                self.assertEqual(output.read_text(encoding="utf-8"), "workflow=cloudflare-preview-release.yml\n")
                self.assertNotIn("windows-daily-publish.yml", output.read_text(encoding="utf-8"))

    def test_stale_release_polls_only_reads_and_stops(self):
        self.repo.run.side_effect = lambda cmd, *args: (BASE.encode() if cmd == "rev-parse"
                else b'{"mode":"setup"}' if cmd == "show" else b"")
        pause = Mock()
        api = Mock()
        with self.assertRaisesRegex(PipelineError, "GENERATION"):
            receipt.observe(self.root, self.bundle, self.checkout, BASE, self.repo, api, lambda: NOW, pause)
        self.assertLessEqual(pause.call_count, 12)
        self.repo.archive.assert_not_called()
        api.dispatch.assert_not_called()
