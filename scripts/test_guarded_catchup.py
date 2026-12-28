import tempfile
import unittest
from pathlib import Path
from datetime import datetime, timedelta

from pipeline_common import JST, PipelineError, write_json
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
        with self.assertRaises(PipelineError):
            self.permit()

    def test_dispatch_blocks(self):
        (self.root/'dispatch').mkdir()
        (self.root/'dispatch'/'2026-12-28.json').touch()
        with self.assertRaises(PipelineError):
            self.permit()
