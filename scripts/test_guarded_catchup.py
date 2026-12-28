import tempfile
import unittest
from pathlib import Path
from datetime import datetime, timedelta

from pipeline_common import JST, PipelineError, digest, write_json
from unittest.mock import Mock, patch
import os
import json
from recovery_state import RecoveryState
from run_windows_update import MissedCollection, require_start_window


class MissedTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.now = datetime(2026, 12, 28, 8, 56, tzinfo=JST)
        self.state = RecoveryState(self.root, '2026-12-28', lambda: self.now)
        (self.root/'data').mkdir()
        stamp = '2026-12-26T21:10:00+00:00'
        write_json(self.root/'data/collection-status.json', {'collectedAt': stamp})
        write_json(self.root/'data/products.json', {'updatedAt': stamp})
        write_json(self.root/'data/history.json', {'A': [{'date': '2026-12-26'}]})
        self.seal(stamp)

    def seal(self, stamp):
        write_json(self.root/'data/collection-status.json', {'collectedAt': stamp,
            'productsSha256': digest(self.root/'data/products.json'),
            'historySha256': digest(self.root/'data/history.json')})

    def permit(self):
        return MissedCollection(self.now, self.state, 'a'*40, self.root)

    def test_cold_start_and_failure_before_first_attempt(self):
        self.permit()
        self.state.failure('collection', PipelineError('MISSED_COLLECTION_WINDOW'))
        self.permit().check(self.now + timedelta(seconds=40), pushing=True)
        with self.assertRaises(PipelineError):
            require_start_window(self.now)

    def test_cutoffs(self):
        for h, m, s in [(6,25,0),(8,59,31),(9,0,0),(20,45,0)]:
            self.now = self.now.replace(hour=h,minute=m,second=s)
            with self.assertRaises(PipelineError):
                self.permit()

    def test_deadlines(self):
        permit = self.permit()
        for seconds, kw in [(-1,{}),(301,{}),(211,{'pushing':True}),(211,{'starting':True})]:
            with self.assertRaises(PipelineError):
                permit.check(self.now + timedelta(seconds=seconds), **kw)

    def test_already_started(self):
        self.state.begin('collection',{},limit=1)
        with self.assertRaises(PipelineError):
            self.permit()

    def test_ambiguous(self):
        self.state.checkpoint('collection',write_intent=True)
        with self.assertRaises(PipelineError):
            self.permit()

    def test_day_consumed(self):
        write_json(self.root/'data/history.json', {'A':[{'date':'2026-12-27'}]})
        self.seal('2026-12-26T21:10:00+00:00')
        with self.assertRaises(PipelineError):
            self.permit()

    def repo(self, day='26', tip='c', head='a'):
        r = Mock()
        r.run.side_effect = [b'', b'c'*40, json.dumps({
            'collectedAt': f'2026-12-{day}T21:10:00+00:00'}).encode(),
            (tip*40 + ' refs/heads/cloudflare-release').encode()]
        r.remote_tip.return_value = head*40
        return r

    def test_remote_guard(self):
        self.permit().verify_unreleased(self.repo(), self.root)
        for repo in (self.repo('27'), self.repo('28'), self.repo(tip='d'), self.repo(head='b')):
            with self.assertRaises(PipelineError):
                self.permit().verify_unreleased(repo, self.root)

    def test_missing_ledger_with_run_directory(self):
        run = self.root/'runs'/'incomplete'
        run.mkdir(parents=True)
        os.utime(run, (self.now.timestamp(), self.now.timestamp()))
        with self.assertRaisesRegex(PipelineError, 'STAGE_RESULT_UNCONFIRMED'):
            self.permit().verify_unreleased(self.repo(), self.root)

    def test_history_byte_change_rejected(self):
        write_json(self.root/'data/history.json', {})
        with self.assertRaisesRegex(PipelineError, 'COLLECTION_GENERATION_MISMATCH'):
            self.permit()

    def test_preserve_previous_failure(self):
        self.state.failure('collection', PipelineError('GIT_TLS_INVALID'))
        with self.assertRaises(PipelineError):
            self.permit()

    def test_logon_outside_slot_no_ledger_or_io(self):
        import run_windows_daily as daily
        with patch.object(daily, 'datetime') as dt, patch.object(daily, 'RunLog') as log, \
             patch.object(daily, 'orchestrate') as run, patch.object(daily, 'load_config') as cfg, \
             patch('sys.argv', ['daily', '--config', 'dummy', '--resume', '--apply', '--catch-up']):
            cfg.return_value = {'enabled':True, 'runtime_dir':self.root}
            dt.now.return_value = self.now.replace(hour=18)
            self.assertEqual(daily.main(), 0)
            log.assert_not_called()
            run.assert_not_called()

    def test_dispatch_blocks(self):
        (self.root/'dispatch').mkdir()
        (self.root/'dispatch'/'2026-12-28.json').touch()
        with self.assertRaises(PipelineError):
            self.permit()
