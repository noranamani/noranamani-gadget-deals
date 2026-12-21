"""Offline regressions for the owner-approved static-only maintenance."""
import hashlib
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import guide_maintenance_20261221 as m
from pipeline_common import JST, PipelineError


class StaticMaintenanceTests(unittest.TestCase):
    def test_strict_parent_dispatch_attempt_and_day(self):
        env = dict(GITHUB_EVENT_NAME='workflow_dispatch', GITHUB_RUN_ATTEMPT='1',
                   GITHUB_REF='refs/heads/main', GITHUB_REPOSITORY='noranamani/noranamani-gadget-deals')
        day = datetime(2026, 12, 21, 12, tzinfo=JST)
        m.check_scope(env, day, m.RELEASE)
        for key, val in [('GITHUB_EVENT_NAME', 'schedule'), ('GITHUB_RUN_ATTEMPT', '2'),
                         ('GITHUB_REF', 'refs/heads/test'), ('GITHUB_REPOSITORY', 'someone/another')]:
            with self.assertRaises(PipelineError):
                m.check_scope({**env, key: val}, day, m.RELEASE)
        for current, parent in [(day + timedelta(days=1), m.RELEASE), (day, '0' * 40)]:
            with self.assertRaises(PipelineError):
                m.check_scope(env, current, parent)

    def test_scope_is_manual_and_separate(self):
        workflow = (Path(__file__).resolve().parents[1] / '.github/workflows/cloudflare-preview-release.yml')
        text = workflow.read_text(encoding='utf-8')
        mode = text.split('name: Apply approved non-price')[1].split('name: Prepare and publish')[0]
        self.assertIn("github.event_name == 'workflow_dispatch' && inputs.reviewed_guides_67 == true", mode)
        self.assertIn('inputs.verify_only == false', mode)
        self.assertIn('inputs.reviewed_guides_67 != true', text)
        self.assertIn('audit-existing', mode)
        for bad in ('--force', 'Cloudflare bundle', 'Cloudflare live', 'publication_pipeline.py'):
            self.assertNotIn(bad, mode)

    def test_only_exact_additions_and_no_writes_on_mismatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            site, docs = (Path(tmp) / name for name in ('site', 'docs'))
            site.mkdir()
            docs.mkdir()
            expected = {}
            for name in m.ALLOWED:
                if name == 'sitemap.xml':
                    (site / name).write_bytes(b'<urlset></urlset>')
                    more = ''.join(f'<url><loc>{m.cf.canonical_url(g.filename)}</loc></url>'
                                   for g in m.guides.GUIDES)
                    expected[name] = f'<urlset>{more}</urlset>'.encode()
                elif name.startswith('guide-'):
                    (docs / name).write_bytes(b'<h1>reviewed</h1>\r\n')
                    expected[name] = b'<h1>reviewed</h1>\n'
                else:
                    (site / name).write_bytes(b'unchanged</main>')
                    (docs / name).write_bytes(b'different price</main>')
                    expected[name] = b'unchanged' + m.guides.related(name).encode() + b'</main>'
            with patch.object(m, 'ALLOWED', {k: hashlib.sha256(v).hexdigest() for k, v in expected.items()}):
                self.assertEqual(m.approved_files(site, docs), expected)
                for bad in (b'modified', b'.afl.rakuten.co.jp/'):
                    (docs / 'guide-hub-display.html').write_bytes(bad)
                    with self.assertRaises(PipelineError):
                        m.approved_files(site, docs)
                (docs / 'guide-hub-display.html').write_bytes(expected['guide-hub-display.html'])
                (site / 'index.html').write_bytes(b'unexpected</main>')
                with self.assertRaises(PipelineError):
                    m.approved_files(site, docs)
                self.assertFalse((site / 'guide-hub-display.html').exists())
                (site / 'guide-family-data.html').write_bytes(expected['guide-family-data.html'])
                with self.assertRaises(PipelineError):
                    m.approved_files(site, docs)
